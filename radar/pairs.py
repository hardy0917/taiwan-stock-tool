"""同族群配對（一多一空）：同產業股票的相似度、共整合、價差 z 分數，以及 walk-forward 回測。

用法：python -m radar.pairs   → 產生 report/pairs.html
"""
import datetime as dt
import json
import math

import numpy as np
import pandas as pd

from .common import DATA_DIR, REPORT_DIR, ROOT, db
from .ratio import ratio_backtest
from .stock import clean

LOOKBACK = 120          # 用最近 120 個交易日估計關係
MIN_AMT = 5e7           # 兩邊都要 20 日均成交額 5,000 萬以上（放空、成交才順）
TOP_N = 10              # 每檔列出最像的 10 檔
# 「可以交易的配對」條件
MIN_CORR = 0.7
ADF_CRIT = -3.34        # Engle-Granger 兩變數 5% 臨界值（約略）
HL_RANGE = (2, 30)      # 價差回到一半所需天數
BETA_RANGE = (0.3, 3.0)
Z_ENTRY, Z_EXIT, Z_STOP = 2.0, 0.0, 4.0
REBAL = 20              # 回測：每 20 天重新選配對、之後 20 天交易
PAIR_COST = 0.01        # 一組配對進出一次的成本，以單邊本金計：兩邊手續費 + 兩次證交稅 0.3% + 融券費用（約略）
# 報酬以「兩邊總投入」計：多 1 元、空 1 元 → 總投入 2 元


# ---------------------------------------------------------------- 資料

def load():
    con = db()
    q = pd.read_sql("SELECT date, code, close, prev_close, amount FROM quotes", con)
    ind = pd.read_sql("SELECT code, name, market, industry FROM industry", con).set_index("code")
    con.close()
    close = q.pivot(index="date", columns="code", values="close").sort_index()
    pc = q.pivot(index="date", columns="code", values="prev_close").sort_index()
    amt = q.pivot(index="date", columns="code", values="amount").sort_index()
    ret = np.log(close / pc)                       # 用官方昨收，除權息不會變成跳空
    lp = ret.fillna(0).cumsum().where(close.notna())  # 還原權息的 log 股價
    amt20 = amt.rolling(20, min_periods=15).mean()
    return close, ret, lp, amt20, ind


# ---------------------------------------------------------------- 配對統計

def ols(y, x):
    X = np.c_[np.ones(len(x)), x]
    coef, *_ = np.linalg.lstsq(X, y, rcond=None)
    return coef[0], coef[1], y - X @ coef


def adf_t(e):
    """Δe_t = c + γ e_{t-1} + u：回傳 γ 的 t 值和 γ。"""
    de, lag = np.diff(e), e[:-1]
    X = np.c_[np.ones(len(lag)), lag]
    coef, *_ = np.linalg.lstsq(X, de, rcond=None)
    resid = de - X @ coef
    s2 = resid @ resid / (len(de) - 2)
    var = s2 * np.linalg.inv(X.T @ X)[1, 1]
    return coef[1] / math.sqrt(var) if var > 0 else 0.0, coef[1]


def pair_stats(lpA, lpB):
    a, b, e = ols(lpA, lpB)
    t, g = adf_t(e)
    hl = -math.log(2) / math.log(1 + g) if -1 < g < 0 else float("inf")
    sd = e.std()
    return dict(alpha=a, beta=b, adf=t, hl=hl, sd=sd, z=e[-1] / sd if sd > 0 else 0.0)


def tradable(p):
    return (p["corr"] >= MIN_CORR and p["adf"] <= ADF_CRIT and HL_RANGE[0] <= p["hl"] <= HL_RANGE[1]
            and BETA_RANGE[0] <= p["beta"] <= BETA_RANGE[1])


def analyze_window(ret, lp, amt20, ind, end, L, min_corr_keep):
    """在 end（含）往前 L 天的視窗裡，算同產業每一組的相似度。"""
    win = slice(end - L + 1, end + 1)
    R = ret.iloc[win]
    P = lp.iloc[win]
    ok = (amt20.iloc[end] >= MIN_AMT) & R.notna().sum().ge(L - 2) & P.notna().all()
    codes = [c for c in R.columns[ok.values] if c in ind.index]
    out = []
    for industry, grp in pd.Series(codes).groupby(pd.Series(codes).map(ind.industry)):
        cs = list(grp)
        if len(cs) < 2:
            continue
        C = np.corrcoef(R[cs].fillna(0).values.T)
        Pv = P[cs].values
        for i in range(len(cs)):
            for j in range(i + 1, len(cs)):
                if C[i, j] < min_corr_keep:
                    continue
                st = pair_stats(Pv[:, i], Pv[:, j])
                st.update(a=cs[i], b=cs[j], corr=float(C[i, j]), industry=industry)
                out.append(st)
    return out


# ---------------------------------------------------------------- 回測

def backtest(ret, lp, amt20, ind, L):
    D = len(ret)
    trades = []
    windows = []
    for r in range(L - 1, D - 2, REBAL):
        cands = [p for p in analyze_window(ret, lp, amt20, ind, r, L, MIN_CORR) if tradable(p)]
        windows.append(dict(date=ret.index[r], n_pairs=len(cands)))
        end = min(r + REBAL, D - 1)
        for p in cands:
            a, b = p["a"], p["b"]
            e = (lp[a].iloc[r + 1:end + 1] - p["alpha"] - p["beta"] * lp[b].iloc[r + 1:end + 1]).values
            z = e / p["sd"]
            ra, rb = ret[a].iloc[r + 1:end + 1].fillna(0).values, ret[b].iloc[r + 1:end + 1].fillna(0).values
            n = len(z)
            pos, entry_i, pnl = 0, None, 0.0
            pend_open, pend_close = 0, None

            def record(i, reason):
                g = pnl / (1 + beta)   # 金額比例 A:B = 1:β，報酬以兩邊總投入計
                trades.append(dict(a=a, b=b, industry=p["industry"], side="空A多B" if pos == -1 else "多A空B",
                                   open=ret.index[r + 1 + entry_i], close=ret.index[r + 1 + i], days=i - entry_i,
                                   gross=g, net=g - PAIR_COST / 2, reason=reason))

            # 訊號都是「今天收盤看到 → 明天收盤才成交」，進出場都晚一天（保守）
            beta = p["beta"]
            for i in range(n):
                if pos != 0:
                    pnl += pos * (ra[i] - beta * rb[i])   # pos=-1：空 A 1 元、多 B β 元
                if pend_close:
                    record(i, pend_close)
                    pos, pnl, pend_close = 0, 0.0, None
                    continue
                if pend_open:
                    pos, entry_i, pnl, pend_open = pend_open, i, 0.0, 0
                    continue
                if pos == 0:
                    if abs(z[i]) >= Z_ENTRY and i < n - 3:
                        pend_open = -1 if z[i] > 0 else 1   # z>0：A 相對 B 偏貴 → 空 A 多 B
                    continue
                reason = None
                if (pos == -1 and z[i] <= Z_EXIT) or (pos == 1 and z[i] >= -Z_EXIT):
                    reason = "回歸"
                elif abs(z[i]) >= Z_STOP:
                    reason = "停損"
                if i == n - 1:
                    record(i, reason or "到期")
                    pos, pnl = 0, 0.0
                elif reason:
                    pend_close = reason
    return trades, windows


def summarize(trades):
    if not trades:
        return dict(n=0)
    t = pd.DataFrame(trades)
    by_reason = {k: dict(n=int(len(g)), net=float(g.net.mean())) for k, g in t.groupby("reason")}
    monthly = [dict(month=m, n=int(len(g)), net=float(g.net.mean()), win=float((g.net > 0).mean()))
               for m, g in t.groupby(t.close.str[:7])]
    return dict(n=int(len(t)), net=float(t.net.mean()), gross=float(t.gross.mean()), med=float(t.net.median()),
                win=float((t.net > 0).mean()), days=float(t.days.mean()), p5=float(t.net.quantile(0.05)),
                worst=float(t.net.min()), by_reason=by_reason, monthly=monthly,
                from_=str(t.open.min()), to=str(t.close.max()))


# ---------------------------------------------------------------- 主流程

def main():
    close, ret, lp, amt20, ind = load()
    D = len(ret)
    L = LOOKBACK if D >= LOOKBACK + 60 else 60
    print(f"價格資料 {D} 天（{ret.index[0]} ~ {ret.index[-1]}），估計視窗 {L} 天")

    pairs = analyze_window(ret, lp, amt20, ind, D - 1, L, 0.3)
    for p in pairs:
        p["ok"] = tradable(p)
    print(f"同產業配對 {len(pairs)} 組，符合交易條件 {sum(p['ok'] for p in pairs)} 組")

    by_stock = {}
    for p in pairs:
        by_stock.setdefault(p["a"], []).append(p)
        by_stock.setdefault(p["b"], []).append(p)
    matches = {}
    for c, lst in by_stock.items():
        lst = sorted(lst, key=lambda p: -p["corr"])[:TOP_N]
        matches[c] = [dict(o=p["b"] if p["a"] == c else p["a"], corr=p["corr"], beta=p["beta"], alpha=p["alpha"],
                           adf=p["adf"], hl=p["hl"], sd=p["sd"], z=p["z"], ok=p["ok"], a=p["a"], b=p["b"]) for p in lst]
    signals = sorted([p for p in pairs if p["ok"] and abs(p["z"]) >= Z_ENTRY], key=lambda p: -abs(p["z"]))

    trades, windows = backtest(ret, lp, amt20, ind, L)
    bt = summarize(trades)
    rbt = ratio_backtest(ret, lp, amt20, MIN_AMT)   # 「股價比值偏離就回來」的做法
    print(f"回測：{bt.get('n', 0)} 筆，扣成本平均 {bt.get('net')}，勝率 {bt.get('win')}")

    used = set(matches) | {m["o"] for v in matches.values() for m in v}
    chart_days = ret.index[-L:]
    series = {c: [None if np.isnan(v) else round(float(v), 5) for v in lp[c].loc[chart_days].values] for c in used}
    prices = {c: [None if np.isnan(v) else round(float(v), 2) for v in close[c].loc[chart_days].values] for c in used}
    last_close = close.iloc[-1]
    stocks = {c: dict(name=ind.name.get(c, c), industry=ind.industry.get(c, ""), close=float(last_close.get(c, np.nan)),
                      amt20=float(amt20[c].iloc[-1])) for c in used}
    data = clean(dict(
        generated_at=dt.datetime.now().strftime("%Y-%m-%d %H:%M"), date=ret.index[-1], dates=list(chart_days),
        stocks=stocks, series=series, prices=prices, matches=matches, signals=signals[:80], backtest=bt, ratio_bt=rbt,
        recent_trades=sorted(trades, key=lambda t: t["close"], reverse=True)[:40],
        windows=windows,
        params=dict(lookback=L, min_amt=MIN_AMT, min_corr=MIN_CORR, adf=ADF_CRIT, hl=HL_RANGE, beta=BETA_RANGE,
                    z_entry=Z_ENTRY, z_exit=Z_EXIT, z_stop=Z_STOP, rebal=REBAL, cost=PAIR_COST)))
    tpl = (ROOT / "pairs_template.html").read_text(encoding="utf-8")
    blob = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("</", "<\\/")
    out = REPORT_DIR / "pairs.html"
    out.write_text(tpl.replace("/*__DATA__*/null", blob), encoding="utf-8")
    print(f"報表：{out}")


if __name__ == "__main__":
    main()
