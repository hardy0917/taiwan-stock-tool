"""
選股篩選器：
- run_screener：做多低接篩選（布林下軌拉回，月線走平或上揚／處置回檔低接）
- run_institutional_screener：法人／投信連續買超 + 本益比不高
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from app_core import safe_float, cached_call
from indicators import compute_ma20_series, compute_bollinger_now, compute_volume_bias
from market_data import fetch_market_snapshot, fetch_stock_daily_rows
from fundamentals import fetch_monthly_revenue, fetch_eps, fetch_valuation
from disposition import fetch_disposition, fetch_attention
from holders import get_holder_data
from chips import fetch_institutional_streaks

# ---------- 選股篩選：拉回低接 + 財務體質 ----------

_screener_cache = {}
_screener_lock = threading.Lock()

MAX_TREND_CANDIDATES = 300
MIN_RELIABLE_HOLDERS = 5  # 大戶人數低於此門檻時，樣本太小、變化%沒有統計意義，不列入評分


def compute_long_term_bull_pct(code, years=2):
    """近 N 年裡，收盤價站上 20 日均線（月線）的交易日比例——
    用來大致衡量這檔股票長期是否傾向多頭（比單純看近 10 天更能反映長期走法）"""
    rows = fetch_stock_daily_rows(code, months=years * 12 + 1)
    closes = [safe_float(r[6]) for r in rows if safe_float(r[6]) is not None]
    ma20 = compute_ma20_series(rows)
    if not ma20:
        return None
    aligned_closes = closes[len(closes) - len(ma20):]
    if not aligned_closes:
        return None
    above = sum(1 for c, m in zip(aligned_closes, ma20) if c > m)
    return round(above / len(ma20) * 100, 1)


BOLL_PULLBACK_FLAT_SLOPE_PCT = -1.0  # 月線斜率 >= 這個值才算「走平或上揚」，不是明顯下彎
BOLL_PULLBACK_STRONG_SLOPE_PCT = 1.0  # 月線斜率 >= 這個值才算「走強」的多頭，回檔位階條件可以放寬
BOLL_NEAR_LOWER_BAND_LEVEL = 1.0      # 位階 <= 這個值視為「碰到布林下軌」
BOLL_NEAR_MONTH_LINE_TOLERANCE = 1.0  # 位階跟中軌（5.5，數值上等於月線）差距 <= 這個值視為「月線附近」


def _boll_pullback_level_ok(level, slope_pct, strong_slope_level_max):
    """布林位階是否符合「拉回低接」，門檻依月線走勢強弱動態調整：
    月線斜率 >= 1%（走勢較強）時，拉回不用拉得太深也算數，位階在 0～strong_slope_level_max
    （預設0～5，貼下軌到中軌之間）都接受；月線斜率在 1% 以下（含走平、甚至小幅下彎到
    -1%的下限內）時，趨勢本身不夠有說服力，門檻收緊，只接受「確實碰到布林下軌」
    （位階 <= 1）或「剛好拉回測到月線附近」（位階跟中軌5.5相差 <= 1）這兩個比較明確的
    位置，位階卡在下軌跟月線中間、月線走勢又不夠強的「不上不下」位置不算數。"""
    if slope_pct >= BOLL_PULLBACK_STRONG_SLOPE_PCT:
        return level <= strong_slope_level_max
    return level <= BOLL_NEAR_LOWER_BAND_LEVEL or abs(level - 5.5) <= BOLL_NEAR_MONTH_LINE_TOLERANCE


def run_screener(boll_level_threshold=5.0, trend_days=10, long_term=False, min_trade_value=0,
                  institutional_lookback_days=20):
    """做多低接篩選：找兩種拉回低接的股票——
    (A) 股價已經回檔到布林通道下軌附近，但月線本身還是走平或上揚，不是趨勢已經轉空的下殺，
        是「健康上升／盤整趨勢中的正常拉回」；接受的回檔深度依月線走勢強弱動態調整
        （見 `_boll_pullback_level_ok`）：月線斜率 >= 1% 時位階門檻放寬到 0～boll_level_threshold
        （預設0～5）；月線斜率在1%以下時門檻收緊，只接受「碰到布林下軌」或「拉回測到月線附近」；
    (B) 已經被公告處置的股票，股價回檔到布林通道下軌附近——處置生效後流動性變差、
        籌碼容易洗出浮額，位階夠低時也是常見的短線低接切入參考。
    兩種都還要再加一個條件：近 N 個交易日（預設20天）三大法人合計買賣超加總要是正值
    （主力近期是買超），不是只看技術面——做多的選股策略找「籌碼也站在同一邊」的股票，
    籌碼是賣超的話，就算技術面型態再漂亮，也可能是主力趁拉回在出貨，不列入結果。
    這整套還是規則過濾出的觀察名單，不是預測、不是買進訊號。"""
    cache_key = (round(boll_level_threshold, 2), trend_days, bool(long_term), int(min_trade_value),
                 int(institutional_lookback_days))
    return cached_call(
        _screener_cache, _screener_lock, cache_key, 1800,
        lambda: _run_screener_impl(boll_level_threshold, trend_days, long_term, min_trade_value,
                                    institutional_lookback_days),
    )


def _run_screener_impl(boll_level_threshold, trend_days, long_term, min_trade_value,
                        institutional_lookback_days):
    snapshot = fetch_market_snapshot()
    disposition_map = fetch_disposition()

    # 第一階段粗篩（只針對條件A）：布林下軌通常落在月線下方，這裡用寬鬆範圍先抓可能
    # 候選，真正精準的布林位階一律在第二階段用每檔個股的實際日收盤價重新計算。
    # 條件B（處置股）不受此粗篩限制，直接對處置公告清單逐檔精算。
    candidates = []
    for code, v in snapshot.items():
        rough_proximity = (v["close"] - v["monthly_avg"]) / v["monthly_avg"] * 100
        if -35 <= rough_proximity <= 5:
            candidates.append((code, v))
    candidates = candidates[:MAX_TREND_CANDIDATES]

    # 抓夠長的歷史，確保 20 日均線序列長度足以比對 trend_days 天前的月線
    history_months = max(3, -(-(20 + trend_days) // 20) + 1)

    def check_pullback(item):
        code, v = item
        rows = fetch_stock_daily_rows(code, months=history_months)
        closes = [safe_float(r[6]) for r in rows if safe_float(r[6]) is not None]
        ma20 = compute_ma20_series(rows)
        if len(ma20) <= trend_days or not closes:
            return None

        # 流動性過濾：近20個交易日平均成交金額，太小的股票即使技術面符合條件，
        # 實際上也難以用像樣的部位進出而不大幅影響股價，所以先濾掉
        recent_values = [safe_float(r[2]) for r in rows[-20:] if safe_float(r[2]) is not None]
        avg_trade_value = sum(recent_values) / len(recent_values) if recent_values else 0
        if min_trade_value > 0 and avg_trade_value < min_trade_value:
            return None

        slope_pct = (ma20[-1] - ma20[-1 - trend_days]) / ma20[-1 - trend_days] * 100
        if slope_pct < BOLL_PULLBACK_FLAT_SLOPE_PCT:
            return None  # 月線仍在明顯下彎，不算「走平或上揚」中的拉回

        boll = compute_bollinger_now(rows)
        if not boll or not _boll_pullback_level_ok(boll["level"], slope_pct, boll_level_threshold):
            return None  # 還沒回檔到位：月線走勢強弱不同，接受的布林位階條件也不一樣

        return {
            "code": code, "name": v["name"], "close": boll["close"],
            "monthly_avg": round(ma20[-1], 2),
            "boll_upper": boll["upper"], "boll_middle": boll["middle"], "boll_lower": boll["lower"],
            "boll_level": boll["level"],
            "ma20_slope_pct": round(slope_pct, 2),
            "chip_bias_5": compute_volume_bias(rows, 5),
            "chip_bias_20": compute_volume_bias(rows, 20),
            "avg_trade_value_wan": round(avg_trade_value / 10000),
            "entry_type": ["boll_pullback"],
        }

    results_by_code = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(check_pullback, item) for item in candidates]
        for fut in as_completed(futures):
            try:
                r = fut.result()
            except Exception:
                r = None
            if r:
                results_by_code[r["code"]] = r

    def check_disposition_pullback(code, info):
        rows = fetch_stock_daily_rows(code, months=history_months)
        closes = [safe_float(r[6]) for r in rows if safe_float(r[6]) is not None]
        if not closes:
            return None
        ma20 = compute_ma20_series(rows)

        recent_values = [safe_float(r[2]) for r in rows[-20:] if safe_float(r[2]) is not None]
        avg_trade_value = sum(recent_values) / len(recent_values) if recent_values else 0
        if min_trade_value > 0 and avg_trade_value < min_trade_value:
            return None

        boll = compute_bollinger_now(rows)
        if not boll or boll["level"] > boll_level_threshold:
            return None

        slope_pct = None
        if len(ma20) > trend_days:
            slope_pct = round((ma20[-1] - ma20[-1 - trend_days]) / ma20[-1 - trend_days] * 100, 2)

        return {
            "code": code, "name": info.get("name", ""), "close": boll["close"],
            "monthly_avg": round(ma20[-1], 2) if ma20 else None,
            "boll_upper": boll["upper"], "boll_middle": boll["middle"], "boll_lower": boll["lower"],
            "boll_level": boll["level"],
            "ma20_slope_pct": slope_pct,
            "chip_bias_5": compute_volume_bias(rows, 5),
            "chip_bias_20": compute_volume_bias(rows, 20),
            "avg_trade_value_wan": round(avg_trade_value / 10000),
            "entry_type": ["disposition_pullback"],
        }

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(check_disposition_pullback, code, info) for code, info in disposition_map.items()]
        for fut in as_completed(futures):
            try:
                r = fut.result()
            except Exception:
                r = None
            if not r:
                continue
            if r["code"] in results_by_code:
                results_by_code[r["code"]]["entry_type"].append("disposition_pullback")
            else:
                results_by_code[r["code"]] = r

    results = list(results_by_code.values())

    # 做多選股再加一道籌碼關卡：近期（預設5個交易日）三大法人合計買賣超加總要是正值，
    # 技術面型態符合、但主力同期間在賣的股票不列入——這是市場全體一次查詢的資料
    # （已有30分鐘快取），不會因為候選股數量變多而變慢。
    streaks = fetch_institutional_streaks(lookback_days=institutional_lookback_days)
    filtered = []
    for r in results:
        chip = streaks.get(r["code"])
        recent_net_lots = chip["recent_net_lots"] if chip else None
        if recent_net_lots is None or recent_net_lots <= 0:
            continue
        r["institutional_recent_net_lots"] = recent_net_lots
        filtered.append(r)
    results = filtered

    revenue_map = fetch_monthly_revenue()
    eps_map = fetch_eps()
    valuation_map = fetch_valuation()
    attention_set = fetch_attention()
    try:
        holder_map = get_holder_data()
    except Exception:
        holder_map = {}

    for r in results:
        code = r["code"]
        rev = revenue_map.get(code, {})
        r["industry"] = rev.get("industry", "未分類")
        r["revenue_mom_pct"] = rev.get("revenue_mom_pct")
        r["revenue_yoy_pct"] = rev.get("revenue_yoy_pct")
        r["revenue_cum_yoy_pct"] = rev.get("revenue_cum_yoy_pct")
        eps = eps_map.get(code)
        r["eps"] = eps["eps"] if eps else None
        r["eps_period"] = f"{eps['eps_year']}年Q{eps['eps_quarter']}" if eps else None
        disp = disposition_map.get(code)
        r["is_disposition"] = disp is not None
        r["disposition_reason"] = disp["reason"] if disp else None
        r["is_attention"] = code in attention_set

        val = valuation_map.get(code, {})
        r["pe_ratio"] = val.get("pe_ratio")
        r["dividend_yield"] = val.get("dividend_yield")
        r["pb_ratio"] = val.get("pb_ratio")

        holder = holder_map.get(code, {})
        r["holders_1000"] = holder.get("holders_1000")
        r["holders_1000_change"] = holder.get("holders_1000_change")
        r["holders_report_date"] = holder.get("report_date")
        # 大戶人數太少時（基數小），人數增減 1、2 人就是幾十%的變化，統計上沒有意義，
        # 這種情況不列入評分依據，並在結果裡標記出來讓你自己判斷要不要參考這個數字
        r["holders_reliable"] = r["holders_1000"] is not None and r["holders_1000"] >= MIN_RELIABLE_HOLDERS

        # 籌碼與營收背離警示：近20日籌碼明顯偏多、但營收年增卻明顯衰退，
        # 代表買盤可能是消息面／題材面推動、不是基本面支撐，這種背離本身是警訊而非加分
        r["chip_revenue_divergence"] = bool(
            r["chip_bias_20"] is not None and r["chip_bias_20"] > 20
            and r["revenue_yoy_pct"] is not None and r["revenue_yoy_pct"] < -10
        )

        # 綜合評分：純粹統計「符合你設定的低接＋體質＋籌碼條件」的程度，不是預測、不是買進訊號
        score = 0
        if r["revenue_mom_pct"] is not None and r["revenue_mom_pct"] > 0:
            score += 1
        if r["revenue_yoy_pct"] is not None and r["revenue_yoy_pct"] > 0:
            score += 1
        if r["revenue_cum_yoy_pct"] is not None and r["revenue_cum_yoy_pct"] > 0:
            score += 1
        if r["eps"] is not None and r["eps"] > 0:
            score += 1
        if r["ma20_slope_pct"] is not None and r["ma20_slope_pct"] > 3:
            score += 1
        # 本益比：沒有「絕對合理值」，這裡只用寬鬆的門檻標示相對便宜／偏貴，
        # 缺值（近四季虧損等）不加分也不扣分，避免誤把轉機股當成地雷股
        r["pe_high"] = r["pe_ratio"] is not None and r["pe_ratio"] > 40
        if r["pe_ratio"] is not None and 0 < r["pe_ratio"] <= 20:
            score += 1
        elif r["pe_high"]:
            score -= 1
        if r["chip_revenue_divergence"]:
            score -= 2  # 籌碼買超但營收衰退：視為警訊，不給籌碼加分，額外倒扣
        elif r["chip_bias_20"] is not None and r["chip_bias_20"] > 0:
            score += 1
        if r["holders_reliable"] and r["holders_1000_change"] is not None and r["holders_1000_change"] > 0:
            score += 1
        # 處置公告：如果本來就是靠「處置回檔低接」這個理由才入選，處置本身就是進場論點
        # 的一部分，不倒扣；如果是條件A（一般拉回）卻意外中處置，才視為額外風險倒扣
        if "disposition_pullback" not in r["entry_type"] and r["is_disposition"]:
            score -= 3
        if r["is_attention"]:
            score -= 1
        # 「出貨」風險粗略警示：近20日籌碼明顯偏空且大戶人數減少 → 拉回可能不是健康換手
        r["distribution_risk"] = bool(
            r["chip_bias_20"] is not None and r["chip_bias_20"] < -10
            and r["holders_reliable"] and r["holders_1000_change"] is not None and r["holders_1000_change"] < 0
        )
        if r["distribution_risk"]:
            score -= 2
        r["fit_score"] = score
        # 進場參考價＝布林下軌（拉回低接的技術參考價，不是預測明天價格）
        r["entry_ref_price"] = r["boll_lower"]

    if long_term:
        with ThreadPoolExecutor(max_workers=6) as pool:
            future_map = {pool.submit(compute_long_term_bull_pct, r["code"]): r for r in results}
            for fut in as_completed(future_map):
                try:
                    future_map[fut]["long_term_bull_pct"] = fut.result()
                except Exception:
                    future_map[fut]["long_term_bull_pct"] = None
    else:
        for r in results:
            r["long_term_bull_pct"] = None

    results.sort(key=lambda r: (-r["fit_score"], r["boll_level"], r["code"]))

    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "boll_level_threshold": boll_level_threshold,
        "trend_days": trend_days,
        "min_trade_value": min_trade_value,
        "long_term": bool(long_term),
        "institutional_lookback_days": institutional_lookback_days,
        "candidates_scanned": len(candidates) + len(disposition_map),
        "results": results,
    }
    return payload


# ---------- 選股篩選：三大法人/投信連續買超 + 本益比不高 ----------

_institutional_screener_cache = {}
_institutional_screener_lock = threading.Lock()


def run_institutional_screener(min_streak_days=3, max_pe=20, min_trade_value=0):
    """找「三大法人」或「投信」連續買超、且本益比不算高的股票：從最近一個交易日
    往回算，三大法人合計買賣超（或投信買賣超）連續是正值（買超）的天數，只要其中
    一種連續天數達到門檻就算數；本益比門檻是用來過濾「籌碼在買、但估值已經偏貴」
    的股票，缺值（近四季虧損等，無法計算本益比）不列入這個篩選，不是不合格，只是
    這項條件對它沒有意義。這是對已發生籌碼與財報資料的客觀統計，不是預測，也不是
    投資建議——連續買超不保證明天還會繼續買，估值不高也不代表股價不會再跌。"""
    cache_key = (int(min_streak_days), round(max_pe, 1) if max_pe else 0, int(min_trade_value))
    return cached_call(
        _institutional_screener_cache, _institutional_screener_lock, cache_key, 1800,
        lambda: _run_institutional_screener_impl(min_streak_days, max_pe, min_trade_value),
    )


def _run_institutional_screener_impl(min_streak_days, max_pe, min_trade_value):
    streaks = fetch_institutional_streaks(lookback_days=max(10, min_streak_days + 3))
    snapshot = fetch_market_snapshot()
    valuation_map = fetch_valuation()
    revenue_map = fetch_monthly_revenue()
    eps_map = fetch_eps()

    # streaks 的 key 除了一般股票，還包含權證等其他有價證券（T86／上櫃法人買賣超報表
    # 涵蓋當天所有有交易的證券，不只股票），用股票代碼目錄（snapshot）過濾掉，才是
    # 「真正掃描到的股票」數量，不然候選檔數會虛高到好幾萬檔。
    scanned_codes = [code for code in streaks if code in snapshot]

    candidates = []
    for code in scanned_codes:
        s = streaks[code]
        if s["inst_streak_days"] < min_streak_days and s["trust_streak_days"] < min_streak_days:
            continue
        val = valuation_map.get(code, {})
        pe_ratio = val.get("pe_ratio")
        if max_pe and max_pe > 0 and (pe_ratio is None or pe_ratio <= 0 or pe_ratio > max_pe):
            continue
        candidates.append((code, snapshot[code], s, pe_ratio, val))

    def build_row(item):
        code, v, s, pe_ratio, val = item
        rows = fetch_stock_daily_rows(code, months=2)
        recent_values = [safe_float(r[2]) for r in rows[-20:] if safe_float(r[2]) is not None]
        avg_trade_value = sum(recent_values) / len(recent_values) if recent_values else 0
        if min_trade_value > 0 and avg_trade_value < min_trade_value:
            return None
        rev = revenue_map.get(code, {})
        eps = eps_map.get(code)
        entry_type = []
        if s["inst_streak_days"] >= min_streak_days:
            entry_type.append("institutional")
        if s["trust_streak_days"] >= min_streak_days:
            entry_type.append("trust")
        return {
            "code": code, "name": v["name"], "close": v["close"],
            "industry": rev.get("industry", "未分類"),
            "inst_streak_days": s["inst_streak_days"],
            "inst_streak_net_lots": s["inst_streak_net_lots"],
            "trust_streak_days": s["trust_streak_days"],
            "trust_streak_net_lots": s["trust_streak_net_lots"],
            "entry_type": entry_type,
            "pe_ratio": pe_ratio,
            "dividend_yield": val.get("dividend_yield"),
            "pb_ratio": val.get("pb_ratio"),
            "revenue_mom_pct": rev.get("revenue_mom_pct"),
            "revenue_yoy_pct": rev.get("revenue_yoy_pct"),
            "eps": eps["eps"] if eps else None,
            "eps_period": f"{eps['eps_year']}年Q{eps['eps_quarter']}" if eps else None,
            "avg_trade_value_wan": round(avg_trade_value / 10000),
        }

    results = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(build_row, item) for item in candidates]
        for fut in as_completed(futures):
            try:
                r = fut.result()
            except Exception:
                r = None
            if r:
                results.append(r)

    results.sort(key=lambda r: (-max(r["inst_streak_days"], r["trust_streak_days"]), r["code"]))
    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "min_streak_days": min_streak_days,
        "max_pe": max_pe,
        "min_trade_value": min_trade_value,
        "candidates_scanned": len(scanned_codes),
        "results": results,
    }
