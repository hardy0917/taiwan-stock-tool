"""
個股策略回測引擎：六種常見技術面策略（均線交叉、布林回歸、唐奇安突破、MACD、KD、RSI）
的訊號產生、進出場模擬、即時訊號判斷、多策略比較、觀察清單掃描。

所有訊號都用「當根K棒收盤後算出的訊號，隔一根K棒開盤才進場/出場」的方式模擬，
避免用到當下還沒發生的價格（look-ahead bias）。這是歷史資料的回溯統計，不代表未來報酬，
也沒有考慮滑價、無法成交（跌停鎖死等）等實務限制。
"""
import math
import statistics
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from app_core import safe_float, cached_call
from market_data import (
    fetch_stock_daily_rows_for_chart,
    fetch_stock_daily_rows,
    fetch_stock_intraday_rows_for_backtest,
    fetch_intraday,
)

BACKTEST_BUY_FEE_PCT = 0.1425     # 買進手續費（券商折扣前，僅供估算）
BACKTEST_SELL_FEE_PCT = 0.1425 + 0.3  # 賣出手續費 + 證交稅

# Sharpe／Sortino 年化用：對應每種K線週期一年大約有幾根K棒。台股盤中交易時間
# 09:00-13:30，一天約4.5小時；60分K、5分K依此換算，日K則用一年約252個交易日。
BARS_PER_YEAR = {"daily": 252, "60m": round(252 * 4.5), "5m": round(252 * 4.5 * 12)}

BACKTEST_STRATEGIES = {
    "ma_cross": "均線黃金/死亡交叉",
    "bollinger": "布林通道回歸（John Bollinger）",
    "breakout": "唐奇安通道突破（海龜交易法則）",
    "macd": "MACD 指標交叉（Gerald Appel）",
    "kd": "KD 隨機指標（George Lane）",
    "rsi": "RSI 相對強弱指標（J. Welles Wilder）",
    "ma_trend_boll": "月線多頭 + 布林通道進出場",
}


def _parse_ohlcv_rows(rows):
    dates, opens, highs, lows, closes, volumes = [], [], [], [], [], []
    for r in rows:
        o, h, l, c = safe_float(r[3]), safe_float(r[4]), safe_float(r[5]), safe_float(r[6])
        v = safe_float(r[1])
        if None in (o, h, l, c):
            continue
        dates.append(r[0])
        opens.append(o)
        highs.append(h)
        lows.append(l)
        closes.append(c)
        volumes.append(v or 0)
    return dates, opens, highs, lows, closes, volumes


def _ma_series(values, period):
    out = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    running = sum(values[:period])
    out[period - 1] = running / period
    for i in range(period, len(values)):
        running += values[i] - values[i - period]
        out[i] = running / period
    return out


def _backtest_signals_ma_cross(closes, params):
    short_p = max(1, int(params.get("short_period", 5)))
    long_p = max(short_p + 1, int(params.get("long_period", 20)))
    ma_short = _ma_series(closes, short_p)
    ma_long = _ma_series(closes, long_p)
    signals = [None] * len(closes)
    for i in range(1, len(closes)):
        if None in (ma_short[i - 1], ma_long[i - 1], ma_short[i], ma_long[i]):
            continue
        if ma_short[i - 1] <= ma_long[i - 1] and ma_short[i] > ma_long[i]:
            signals[i] = "buy"
        elif ma_short[i - 1] >= ma_long[i - 1] and ma_short[i] < ma_long[i]:
            signals[i] = "sell"
    return signals, {"short_period": short_p, "long_period": long_p}


def _backtest_signals_bollinger(closes, params):
    period = max(2, int(params.get("boll_period", 20)))
    k = float(params.get("boll_k", 2))
    signals = [None] * len(closes)
    if len(closes) < period:
        return signals, {"boll_period": period, "boll_k": k}
    for i in range(period - 1, len(closes)):
        window = closes[i - period + 1:i + 1]
        mean = sum(window) / period
        sd = (sum((c - mean) ** 2 for c in window) / period) ** 0.5
        upper, lower = mean + k * sd, mean - k * sd
        if i == period - 1:
            continue
        prev_close = closes[i - 1]
        if closes[i] < lower and prev_close >= lower:
            signals[i] = "buy"
        elif closes[i] > mean and prev_close <= mean:
            signals[i] = "sell"
    return signals, {"boll_period": period, "boll_k": k}


def _backtest_signals_breakout(highs, lows, closes, params):
    period = max(2, int(params.get("breakout_period", 20)))
    signals = [None] * len(closes)
    for i in range(period, len(closes)):
        prior_high = max(highs[i - period:i])
        prior_low = min(lows[i - period:i])
        if closes[i] > prior_high:
            signals[i] = "buy"
        elif closes[i] < prior_low:
            signals[i] = "sell"
    return signals, {"breakout_period": period}


def _ema_series(values, period):
    if not values:
        return []
    k = 2 / (period + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def _backtest_signals_macd(closes, params):
    fast = max(1, int(params.get("macd_fast", 12)))
    slow = max(fast + 1, int(params.get("macd_slow", 26)))
    sig = max(1, int(params.get("macd_signal", 9)))
    ema_fast = _ema_series(closes, fast)
    ema_slow = _ema_series(closes, slow)
    macd_line = [a - b for a, b in zip(ema_fast, ema_slow)]
    signal_line = _ema_series(macd_line, sig)
    signals = [None] * len(closes)
    warmup = slow + sig
    for i in range(max(1, warmup), len(closes)):
        prev_diff = macd_line[i - 1] - signal_line[i - 1]
        diff = macd_line[i] - signal_line[i]
        if prev_diff <= 0 and diff > 0:
            signals[i] = "buy"
        elif prev_diff >= 0 and diff < 0:
            signals[i] = "sell"
    return signals, {"macd_fast": fast, "macd_slow": slow, "macd_signal": sig}


def _backtest_signals_kd(highs, lows, closes, params):
    period = max(2, int(params.get("kd_period", 9)))
    oversold = float(params.get("kd_oversold", 20))
    overbought = float(params.get("kd_overbought", 80))
    n = len(closes)
    signals = [None] * n
    k_series, d_series = [None] * n, [None] * n
    k_val, d_val = 50.0, 50.0
    for i in range(period - 1, n):
        window_h = highs[i - period + 1:i + 1]
        window_l = lows[i - period + 1:i + 1]
        hh, ll = max(window_h), min(window_l)
        rsv = 50.0 if hh == ll else (closes[i] - ll) / (hh - ll) * 100
        k_val = k_val * (2 / 3) + rsv * (1 / 3)
        d_val = d_val * (2 / 3) + k_val * (1 / 3)
        k_series[i], d_series[i] = k_val, d_val
    for i in range(period, n):
        if None in (k_series[i - 1], d_series[i - 1], k_series[i], d_series[i]):
            continue
        # 低檔黃金交叉：K向上穿越D，且交叉當下K還在超賣區 -> 買進
        if k_series[i - 1] <= d_series[i - 1] and k_series[i] > d_series[i] and k_series[i] < oversold:
            signals[i] = "buy"
        # 高檔死亡交叉：K向下穿越D，且交叉當下K還在超買區 -> 賣出
        elif k_series[i - 1] >= d_series[i - 1] and k_series[i] < d_series[i] and k_series[i] > overbought:
            signals[i] = "sell"
    return signals, {"kd_period": period, "kd_oversold": oversold, "kd_overbought": overbought}


def _backtest_signals_rsi(closes, params):
    period = max(2, int(params.get("rsi_period", 14)))
    buy_th = float(params.get("rsi_buy", 30))
    sell_th = float(params.get("rsi_sell", 70))
    n = len(closes)
    signals = [None] * n
    if n < period + 2:
        return signals, {"rsi_period": period, "rsi_buy": buy_th, "rsi_sell": sell_th}

    gains = [0.0] * n
    losses = [0.0] * n
    for i in range(1, n):
        chg = closes[i] - closes[i - 1]
        gains[i] = max(chg, 0.0)
        losses[i] = max(-chg, 0.0)

    avg_gain = sum(gains[1:period + 1]) / period
    avg_loss = sum(losses[1:period + 1]) / period
    rsi = [None] * n

    def calc_rsi(ag, al):
        if al == 0:
            return 100.0
        return 100 - 100 / (1 + ag / al)

    rsi[period] = calc_rsi(avg_gain, avg_loss)
    for i in range(period + 1, n):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        rsi[i] = calc_rsi(avg_gain, avg_loss)

    for i in range(period + 1, n):
        if rsi[i - 1] is None or rsi[i] is None:
            continue
        # RSI從超賣區向上穿越 -> 止跌訊號，買進
        if rsi[i - 1] <= buy_th < rsi[i]:
            signals[i] = "buy"
        # RSI從超買區向下穿越 -> 過熱回落訊號，賣出
        elif rsi[i - 1] >= sell_th > rsi[i]:
            signals[i] = "sell"
    return signals, {"rsi_period": period, "rsi_buy": buy_th, "rsi_sell": sell_th}


def _backtest_signals_ma_trend_boll(closes, params):
    """跟 screeners.py「拉回低接」篩選器同一套邏輯，改寫成連續訊號版本：
    月線（20日均線）先確認走平或上揚（不是明顯下彎的趨勢），才允許在布林下軌
    或月線（中軌）附近承接進場；碰到布林上軌就出場，不額外判斷月線是否轉弱——
    純粹是「多頭格局中低接、噴出上緣停利」的規則，跟其他策略一樣是對歷史K棒
    型態的客觀統計，不是預測。"""
    ma_period = max(2, int(params.get("boll_period", 20)))
    k = float(params.get("boll_k", 2))
    trend_days = max(1, int(params.get("trend_days", 10)))
    flat_slope_pct = float(params.get("flat_slope_pct", -1.0))  # 月線斜率 >= 這個值才算走平或上揚

    n = len(closes)
    signals = [None] * n
    ma = _ma_series(closes, ma_period)
    used_params = {
        "boll_period": ma_period, "boll_k": k,
        "trend_days": trend_days, "flat_slope_pct": flat_slope_pct,
    }
    start = ma_period - 1 + trend_days
    if n <= start:
        return signals, used_params

    for i in range(start, n):
        if ma[i] is None or ma[i - trend_days] is None or ma[i - trend_days] == 0:
            continue
        slope_pct = (ma[i] - ma[i - trend_days]) / ma[i - trend_days] * 100
        if slope_pct < flat_slope_pct:
            continue  # 月線仍在明顯下彎，不進場

        window = closes[i - ma_period + 1:i + 1]
        mean = sum(window) / ma_period
        sd = (sum((c - mean) ** 2 for c in window) / ma_period) ** 0.5
        upper, lower = mean + k * sd, mean - k * sd
        close = closes[i]

        if close <= lower or close <= mean:
            signals[i] = "buy"
        elif close >= upper:
            signals[i] = "sell"
    return signals, used_params


def _fetch_backtest_series(code, timeframe, months, days):
    if timeframe == "daily":
        rows = fetch_stock_daily_rows_for_chart(code, months=months)
    else:
        rows = fetch_stock_intraday_rows_for_backtest(code, interval=timeframe, days=days)
    return _parse_ohlcv_rows(rows)


def _min_bars_required(strategy, params):
    min_bars_map = {
        "ma_cross": params.get("long_period", 20),
        "bollinger": params.get("boll_period", 20),
        "breakout": params.get("breakout_period", 20),
        "macd": params.get("macd_slow", 26) + params.get("macd_signal", 9),
        "kd": params.get("kd_period", 9),
        "rsi": params.get("rsi_period", 14),
        "ma_trend_boll": params.get("boll_period", 20) + params.get("trend_days", 10),
    }
    return min_bars_map[strategy] + 10


def _compute_backtest_signals(strategy, params, highs, lows, closes):
    if strategy == "ma_cross":
        return _backtest_signals_ma_cross(closes, params)
    if strategy == "bollinger":
        return _backtest_signals_bollinger(closes, params)
    if strategy == "breakout":
        return _backtest_signals_breakout(highs, lows, closes, params)
    if strategy == "macd":
        return _backtest_signals_macd(closes, params)
    if strategy == "kd":
        return _backtest_signals_kd(highs, lows, closes, params)
    if strategy == "ma_trend_boll":
        return _backtest_signals_ma_trend_boll(closes, params)
    return _backtest_signals_rsi(closes, params)


def _simulate_backtest(dates, opens, closes, signals, initial_capital, include_fee):
    """把訊號序列模擬成實際進出場：訊號在當根K棒收盤後才算數，實際進出場動作
    放在下一根K棒的開盤價成交，避免用到還沒發生的價格。回傳的 pending_signal／
    holding 是「跑完整段序列後，還沒被下一根執行到」的最新訊號與目前部位狀態，
    給即時判斷功能用。"""
    buy_fee = BACKTEST_BUY_FEE_PCT / 100 if include_fee else 0.0
    sell_fee = BACKTEST_SELL_FEE_PCT / 100 if include_fee else 0.0

    cash = float(initial_capital)
    shares = 0.0
    entry = None  # {"date","price"}
    pending_signal = None
    trades = []
    equity_curve = []

    n = len(closes)
    for i in range(n):
        if pending_signal == "buy" and shares == 0:
            price = opens[i]
            cash_after_fee = cash * (1 - buy_fee)
            shares = cash_after_fee / price
            cash = 0.0
            entry = {"date": dates[i], "price": price, "cost": cash_after_fee}
        elif pending_signal == "sell" and shares > 0:
            price = opens[i]
            proceeds = shares * price * (1 - sell_fee)
            cost = entry["cost"] if entry else proceeds
            ret_pct = (proceeds / cost - 1) * 100 if cost else 0.0
            trades.append({
                "buy_date": entry["date"], "buy_price": round(entry["price"], 2),
                "sell_date": dates[i], "sell_price": round(price, 2),
                "return_pct": round(ret_pct, 2),
                "profit": round(proceeds - cost, 2),
            })
            cash = proceeds
            shares = 0.0
            entry = None

        equity = cash if shares == 0 else shares * closes[i]
        equity_curve.append({"date": dates[i], "equity": round(equity, 2)})
        pending_signal = signals[i]

    open_position = None
    if shares > 0 and entry:
        unrealized_pct = (closes[-1] / entry["price"] - 1) * 100
        open_position = {"buy_date": entry["date"], "buy_price": round(entry["price"], 2),
                          "unrealized_return_pct": round(unrealized_pct, 2)}

    return {
        "trades": trades, "equity_curve": equity_curve, "open_position": open_position,
        "pending_signal": pending_signal, "holding": shares > 0,
    }


def _compute_summary_stats(equity_curve, trades, initial_capital, timeframe):
    """從權益曲線／交易紀錄算出一組回測摘要統計：總報酬率、最大回撤、勝率、
    平均單筆報酬、獲利因子（總獲利÷總虧損，越大代表賺的比賠的多很多）、
    Sharpe／Sortino ratio（年化風險調整後報酬，同樣的報酬率但波動越小越好）。
    Sharpe／Sortino 假設無風險利率＝0——台股沒有現成、穩定可查的無風險利率公開資料，
    這是常見的簡化假設，對短線交易策略的排名影響通常很小。Sortino 只用下跌期間的
    波動度當分母（不像 Sharpe 連上漲的波動都算進去），對報酬分布不對稱的交易策略
    通常更能反映「真正該在意的風險」。"""
    final_equity = equity_curve[-1]["equity"] if equity_curve else initial_capital
    total_return_pct = (final_equity / initial_capital - 1) * 100 if initial_capital else 0.0

    peak = -float("inf")
    max_dd = 0.0
    for pt in equity_curve:
        peak = max(peak, pt["equity"])
        if peak > 0:
            max_dd = min(max_dd, (pt["equity"] - peak) / peak * 100)

    win_trades = [t for t in trades if t["return_pct"] > 0]
    win_rate = (len(win_trades) / len(trades) * 100) if trades else None
    avg_return_pct = (sum(t["return_pct"] for t in trades) / len(trades)) if trades else None

    gross_profit = sum(t["profit"] for t in trades if t["profit"] > 0)
    gross_loss = -sum(t["profit"] for t in trades if t["profit"] < 0)
    profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else None

    # 逐K棒報酬率序列（含空手期間的0報酬——空手期間本身就是低波動、低報酬的一部分，
    # 是策略真實風險特性的一環，不該從統計裡拿掉），拿來算 Sharpe/Sortino。
    period_returns = []
    for i in range(1, len(equity_curve)):
        prev = equity_curve[i - 1]["equity"]
        if prev > 0:
            period_returns.append(equity_curve[i]["equity"] / prev - 1)

    sharpe_ratio = None
    sortino_ratio = None
    if len(period_returns) >= 2:
        bars_per_year = BARS_PER_YEAR.get(timeframe, 252)
        mean_r = statistics.mean(period_returns)
        std_r = statistics.stdev(period_returns)
        if std_r > 0:
            sharpe_ratio = round(mean_r / std_r * math.sqrt(bars_per_year), 2)
        downside = [r for r in period_returns if r < 0]
        if len(downside) >= 2:
            downside_std = statistics.stdev(downside)
            if downside_std > 0:
                sortino_ratio = round(mean_r / downside_std * math.sqrt(bars_per_year), 2)

    return {
        "final_equity": round(final_equity, 2),
        "total_return_pct": round(total_return_pct, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "trade_count": len(trades),
        "win_rate_pct": round(win_rate, 1) if win_rate is not None else None,
        "avg_return_pct": round(avg_return_pct, 2) if avg_return_pct is not None else None,
        "profit_factor": profit_factor,
        "sharpe_ratio": sharpe_ratio,
        "sortino_ratio": sortino_ratio,
    }


def _backtest_params_from_qs(qs):
    return {
        "short_period": int(qs.get("short_period", ["5"])[0]),
        "long_period": int(qs.get("long_period", ["20"])[0]),
        "boll_period": int(qs.get("boll_period", ["20"])[0]),
        "boll_k": float(qs.get("boll_k", ["2"])[0]),
        "breakout_period": int(qs.get("breakout_period", ["20"])[0]),
        "macd_fast": int(qs.get("macd_fast", ["12"])[0]),
        "macd_slow": int(qs.get("macd_slow", ["26"])[0]),
        "macd_signal": int(qs.get("macd_signal", ["9"])[0]),
        "kd_period": int(qs.get("kd_period", ["9"])[0]),
        "kd_oversold": float(qs.get("kd_oversold", ["20"])[0]),
        "kd_overbought": float(qs.get("kd_overbought", ["80"])[0]),
        "rsi_period": int(qs.get("rsi_period", ["14"])[0]),
        "rsi_buy": float(qs.get("rsi_buy", ["30"])[0]),
        "rsi_sell": float(qs.get("rsi_sell", ["70"])[0]),
        "trend_days": int(qs.get("trend_days", ["10"])[0]),
        "flat_slope_pct": float(qs.get("flat_slope_pct", ["-1"])[0]),
    }


def _bollinger_band_series(closes, period=20, k=2):
    """回傳每一根K棒對應的布林通道 (upper, mid, lower)，資料不足時該筆為 (None,None,None)。
    給K線圖疊加布林通道背景帶用。"""
    n = len(closes)
    out = [(None, None, None)] * n
    for i in range(period - 1, n):
        window = closes[i - period + 1:i + 1]
        mean = sum(window) / period
        sd = (sum((c - mean) ** 2 for c in window) / period) ** 0.5
        out[i] = (round(mean + k * sd, 2), round(mean, 2), round(mean - k * sd, 2))
    return out


def run_backtest(code, timeframe="daily", months=24, days=30, strategy="ma_cross", params=None,
                  initial_capital=100000.0, include_fee=True):
    params = params or {}
    if strategy not in BACKTEST_STRATEGIES:
        return {"error": f"unknown strategy: {strategy}"}
    if timeframe not in ("daily", "60m", "5m"):
        return {"error": f"unknown timeframe: {timeframe}"}

    dates, opens, highs, lows, closes, volumes = _fetch_backtest_series(code, timeframe, months, days)

    min_bars = _min_bars_required(strategy, params)
    if len(closes) < min_bars:
        return {"error": f"歷史資料不足（僅 {len(closes)} 根K棒），請拉長回測期間或放寬參數"}

    signals, used_params = _compute_backtest_signals(strategy, params, highs, lows, closes)
    sim = _simulate_backtest(dates, opens, closes, signals, initial_capital, include_fee)
    trades, equity_curve, open_position = sim["trades"], sim["equity_curve"], sim["open_position"]

    n = len(closes)
    buy_hold_return_pct = (closes[-1] / opens[0] - 1) * 100 if opens else 0.0
    # 給前端畫「策略 vs 買進持有」比較線用：同一段期間，如果一開始就整筆買進、抱到最後
    # 不動作，資產會怎麼變化——跟策略的權益曲線同一組日期、同一個起始資金，才能疊在同一張圖比。
    buy_hold_equity_curve = [
        {"date": dates[i], "equity": round(initial_capital * closes[i] / opens[0], 2)}
        for i in range(n)
    ] if opens else []
    stats = _compute_summary_stats(equity_curve, trades, initial_capital, timeframe)

    boll_bands = _bollinger_band_series(closes)
    candles = [{
        "date": dates[i], "open": round(opens[i], 2), "high": round(highs[i], 2),
        "low": round(lows[i], 2), "close": round(closes[i], 2),
        "boll_upper": boll_bands[i][0], "boll_mid": boll_bands[i][1], "boll_lower": boll_bands[i][2],
    } for i in range(n)]

    return {
        "code": code,
        "timeframe": timeframe,
        "strategy": strategy,
        "strategy_name": BACKTEST_STRATEGIES[strategy],
        "params": used_params,
        "include_fee": include_fee,
        "period": {"from": dates[0], "to": dates[-1], "days": n},
        "initial_capital": round(initial_capital, 2),
        "buy_hold_return_pct": round(buy_hold_return_pct, 2),
        **stats,
        "open_position": open_position,
        "trades": trades,
        "equity_curve": equity_curve,
        "buy_hold_equity_curve": buy_hold_equity_curve,
        "candles": candles,
    }


def compare_backtest_strategies(code, timeframe="daily", months=24, days=30,
                                 initial_capital=100000.0, include_fee=True):
    """用同一段歷史資料，把六種策略（全部用預設參數）都跑一次回測，依總報酬率排序，
    方便使用者比較「這檔股票在這段期間、這個K線週期下，哪種策略打敗買進持有／
    哪種最差」——單純是歷史資料的排名比較，不是「哪種策略比較好」的通用結論，
    換一檔股票或換一段期間排名可能完全不同。"""
    if timeframe not in ("daily", "60m", "5m"):
        return {"error": f"unknown timeframe: {timeframe}"}

    dates, opens, highs, lows, closes, volumes = _fetch_backtest_series(code, timeframe, months, days)
    if not closes:
        return {"error": "查無歷史資料"}

    results = []
    for strategy in BACKTEST_STRATEGIES:
        params = {}
        min_bars = _min_bars_required(strategy, params)
        if len(closes) < min_bars:
            results.append({"strategy": strategy, "strategy_name": BACKTEST_STRATEGIES[strategy],
                             "error": "歷史資料不足"})
            continue
        signals, used_params = _compute_backtest_signals(strategy, params, highs, lows, closes)
        sim = _simulate_backtest(dates, opens, closes, signals, initial_capital, include_fee)
        trades, equity_curve = sim["trades"], sim["equity_curve"]
        stats = _compute_summary_stats(equity_curve, trades, initial_capital, timeframe)

        results.append({
            "strategy": strategy, "strategy_name": BACKTEST_STRATEGIES[strategy], "params": used_params,
            **stats,
        })

    buy_hold_return_pct = (closes[-1] / opens[0] - 1) * 100 if opens else 0.0
    results.sort(key=lambda r: r.get("total_return_pct", -1e18), reverse=True)

    return {
        "code": code, "timeframe": timeframe,
        "period": {"from": dates[0], "to": dates[-1], "days": len(closes)},
        "initial_capital": round(initial_capital, 2),
        "include_fee": include_fee,
        "buy_hold_return_pct": round(buy_hold_return_pct, 2),
        "results": results,
    }


def _param_grid(strategy, base_params):
    """每種策略的參數搜尋網格——以現有預設值為中心，抓幾個有意義的候選值，
    組合數刻意壓在幾十組以內（純 Python 迴圈逐組模擬，不用數值運算套件，
    組合太多會跑很久）。"""
    if strategy == "ma_cross":
        return [{**base_params, "short_period": s, "long_period": l}
                for s in (5, 10, 15) for l in (20, 30, 60) if s < l]
    if strategy == "bollinger":
        return [{**base_params, "boll_period": p, "boll_k": k}
                for p in (10, 20, 30) for k in (1.5, 2, 2.5)]
    if strategy == "breakout":
        return [{**base_params, "breakout_period": p} for p in (10, 20, 40, 60)]
    if strategy == "macd":
        return [{**base_params, "macd_fast": f, "macd_slow": s, "macd_signal": 9}
                for f in (8, 12) for s in (20, 26, 35) if f < s]
    if strategy == "kd":
        return [{**base_params, "kd_period": p, "kd_oversold": lo, "kd_overbought": hi}
                for p in (9, 14) for lo in (20, 25) for hi in (75, 80)]
    if strategy == "rsi":
        return [{**base_params, "rsi_period": p, "rsi_buy": buy, "rsi_sell": sell}
                for p in (9, 14, 21) for buy in (25, 30, 35) for sell in (65, 70, 75)]
    if strategy == "ma_trend_boll":
        return [{**base_params, "boll_k": k, "trend_days": td, "flat_slope_pct": fs}
                for k in (1.5, 2, 2.5) for td in (5, 10, 20) for fs in (-2, -1, 0)]
    return [base_params]


def optimize_strategy(code, strategy, timeframe="daily", months=24, days=30,
                       initial_capital=100000.0, include_fee=True, train_ratio=0.7):
    """參數優化：樣本內（訓練期）挑參數、樣本外（測試期）驗證，不是直接挑「整段歷史
    報酬率最高」的參數——那樣只是找到一組剛好「回頭看」對到這段歷史走勢的參數，
    放到沒看過的資料（或真正的未來）大概率會失效，這是量化回測最常見的誤區
    （curve fitting／參數過度配適）。做法：把歷史資料依時間切成前段訓練期（預設
    70%）、後段測試期；在訓練期的資料上跑過一組參數網格，挑出訓練期報酬率最高的
    組合；然後只在測試期（訓練時完全沒看過的資料）上，比較「這組訓練期挑出的最佳
    參數」跟「原本的預設參數」誰的表現比較好——這才是比較誠實的驗證方式。
    即使測試期也贏了預設參數，也只代表「這組參數在這段歷史的測試期比較有效」，
    不保證真正的未來還會繼續有效，不是預測，更不是投資建議。"""
    if strategy not in BACKTEST_STRATEGIES:
        return {"error": f"unknown strategy: {strategy}"}
    if timeframe not in ("daily", "60m", "5m"):
        return {"error": f"unknown timeframe: {timeframe}"}

    dates, opens, highs, lows, closes, volumes = _fetch_backtest_series(code, timeframe, months, days)
    n = len(closes)
    base_params = _backtest_params_from_qs({})
    min_bars = _min_bars_required(strategy, base_params)
    # 訓練期、測試期都要有足夠資料才跑得動這個策略，且樣本太小的話一兩筆交易就能
    # 把報酬率沖到很誇張的數字，驗證沒有參考價值
    if n < min_bars * 2:
        return {"error": f"歷史資料不足（僅 {n} 根K棒），參數優化至少需要 {min_bars * 2} 根（訓練+測試各半），請拉長回測期間"}

    split_idx = int(n * train_ratio)
    split_idx = max(min_bars, min(split_idx, n - min_bars))

    def run_slice(params, start, end):
        signals, used_params = _compute_backtest_signals(strategy, params, highs, lows, closes)
        sim = _simulate_backtest(
            dates[start:end], opens[start:end], closes[start:end],
            signals[start:end], initial_capital, include_fee,
        )
        stats = _compute_summary_stats(sim["equity_curve"], sim["trades"], initial_capital, timeframe)
        return used_params, stats

    grid = _param_grid(strategy, base_params)
    in_sample_results = []
    best = None
    for params in grid:
        try:
            used_params, stats = run_slice(params, 0, split_idx)
        except Exception:
            continue
        row = {"params": used_params, **stats}
        in_sample_results.append(row)
        if best is None or stats["total_return_pct"] > best["total_return_pct"]:
            best = row

    if best is None:
        return {"error": "參數網格搜尋失敗，可能是資料量不足"}

    _, optimized_oos_stats = run_slice(best["params"], split_idx, n)
    default_params, default_oos_stats = run_slice(base_params, split_idx, n)

    in_sample_results.sort(key=lambda r: r["total_return_pct"], reverse=True)

    return {
        "code": code, "strategy": strategy, "strategy_name": BACKTEST_STRATEGIES[strategy],
        "timeframe": timeframe,
        "train_period": {"from": dates[0], "to": dates[split_idx - 1], "days": split_idx},
        "test_period": {"from": dates[split_idx], "to": dates[-1], "days": n - split_idx},
        "grid_size": len(grid),
        "best_params": best["params"],
        "default_params": default_params,
        "in_sample_best": {k: v for k, v in best.items() if k != "params"},
        "out_of_sample_optimized": optimized_oos_stats,
        "out_of_sample_default": default_oos_stats,
        "top_in_sample_results": in_sample_results[:5],
    }


def run_live_signal(code, timeframe="daily", strategy="ma_cross", params=None, months=24, days=30):
    """即時判斷：用最新資料（日K會把「今天盤中還沒收盤」的即時報價併成一根臨時K棒）
    算出策略目前的訊號——這是「如果現在這根K棒就這樣收，策略會怎麼判斷」的即時試算，
    正式訊號仍要等這根K棒真的收盤才算數，盤中價格隨時可能再變動。"""
    params = params or {}
    if strategy not in BACKTEST_STRATEGIES:
        return {"error": f"unknown strategy: {strategy}"}
    if timeframe not in ("daily", "60m", "5m"):
        return {"error": f"unknown timeframe: {timeframe}"}

    dates, opens, highs, lows, closes, volumes = _fetch_backtest_series(code, timeframe, months, days)
    if not closes:
        return {"error": "查無歷史資料"}

    is_live_bar_synthetic = False
    if timeframe == "daily":
        live = fetch_intraday(code)
        if live and live.get("points"):
            y, m, d = live["trade_date"].split("-")
            roc_date = f"{int(y) - 1911}/{m}/{d}"
            # 用字串比大小而非只比不等於：避免即時報價解析到的交易日比歷史序列
            # 最後一筆還舊（時區/快取誤差）時，把舊資料接到新資料後面、弄亂日期順序
            if not dates or roc_date > dates[-1]:
                prices = [p["price"] for p in live["points"]]
                today_open = prices[0]
                today_close = prices[-1]
                today_high = live.get("day_high") or max(prices)
                today_low = live.get("day_low") or min(prices)
                dates.append(roc_date)
                opens.append(today_open)
                highs.append(today_high)
                lows.append(today_low)
                closes.append(today_close)
                volumes.append(0)
                is_live_bar_synthetic = True
    # 60分K／5分K：Yahoo 回傳的序列本身已經包含到目前為止還在走的最後一根K，不用額外處理

    min_bars = _min_bars_required(strategy, params)
    if len(closes) < min_bars:
        return {"error": f"歷史資料不足（僅 {len(closes)} 根K棒），請拉長回測期間或放寬參數"}

    signals, used_params = _compute_backtest_signals(strategy, params, highs, lows, closes)
    sim = _simulate_backtest(dates, opens, closes, signals, initial_capital=100000.0, include_fee=True)
    pending_signal = sim["pending_signal"]
    holding = sim["holding"]
    will_execute = (pending_signal == "buy" and not holding) or (pending_signal == "sell" and holding)

    return {
        "code": code, "timeframe": timeframe, "strategy": strategy,
        "strategy_name": BACKTEST_STRATEGIES[strategy], "params": used_params,
        "as_of_date": dates[-1], "as_of_price": round(closes[-1], 2),
        "is_live_bar_synthetic": is_live_bar_synthetic,
        "pending_signal": pending_signal,
        "currently_holding": holding,
        "will_execute": will_execute,
    }


_scan_cache = {}
_scan_lock = threading.Lock()
SCAN_CACHE_TTL = 90  # 短TTL：這是「即時」訊號掃描，但公開給很多人用時同一批代碼
                      # 短時間內被很多人重複掃描的機率很高，加短快取＋single-flight
                      # 避免同一批代碼被同時掃好幾次（codes 是使用者輸入、沒有上限，
                      # 是目前風險最高的一個端點，見 /api/backtest_scan 的數量上限）


def scan_backtest_buy_signals(codes, timeframe="daily", strategy="ma_cross", params=None,
                               months=24, days=30, min_volume_lots=1000):
    """量化做多掃描：對一組股票（通常是使用者的觀察清單）各自跑一次即時訊號判斷，
    並用近5個交易日平均成交量（張）做流動性門檻，避免挑到量小、進出場會打到自己
    價格的股票。回傳全部結果（含未通過的），由前端決定要不要只顯示『可進場』的。"""
    params = params or {}
    cache_key = (
        tuple(sorted(codes)), timeframe, strategy,
        tuple(sorted(params.items())), months, days, min_volume_lots,
    )
    return cached_call(
        _scan_cache, _scan_lock, cache_key, SCAN_CACHE_TTL,
        lambda: _scan_backtest_buy_signals_impl(codes, timeframe, strategy, params, months, days, min_volume_lots),
    )


def _scan_backtest_buy_signals_impl(codes, timeframe, strategy, params, months, days, min_volume_lots):
    def check_one(code):
        sig = run_live_signal(code, timeframe=timeframe, strategy=strategy, params=params,
                               months=months, days=days)
        if "error" in sig:
            return {"code": code, "error": sig["error"]}
        daily_rows = fetch_stock_daily_rows(code, months=1)
        vols = [safe_float(r[1]) for r in daily_rows[-5:] if safe_float(r[1]) is not None]
        avg_volume_lots = round(sum(vols) / len(vols) / 1000) if vols else 0
        sig["avg_volume_lots"] = avg_volume_lots
        sig["liquidity_ok"] = avg_volume_lots >= min_volume_lots
        sig["actionable_buy"] = bool(
            sig.get("pending_signal") == "buy" and sig.get("will_execute") and sig["liquidity_ok"]
        )
        return sig

    results = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(check_one, code): code for code in codes}
        for fut in as_completed(futures):
            code = futures[fut]
            try:
                r = fut.result()
            except Exception as e:
                r = {"code": code, "error": str(e)}
            results.append(r)
    results.sort(key=lambda r: (not r.get("actionable_buy", False), r.get("code", "")))
    return results
