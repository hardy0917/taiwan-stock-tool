"""個股量化評估：每檔股票在全市場的排名、風險數字、未來波動區間，附上每一項的歷史驗證。

用法：python -m radar.quant   → 產生 data/quant.json（全市場一次算好，網頁查哪一檔都是直接讀）

原則：先回測再呈現。
- 四個面向（動能、趨勢位置、資金關注、籌碼穩定）用的是常見因子和教科書方向，但挑選時已經看過這段資料的
  單因子結果，所以回測數字偏樂觀；資料也只有一年多，20 天的持有期間不重疊的最多十幾段（融資資料更短，綜合分數只有 7 段左右）
- 每一項都附上「過去排在同一組的股票，之後 20 天的實際表現」和 t 值，沒有顯著性就直接標出來
- 波動有延續性，所以「未來區間」是這一頁最可靠的部分；區間用前半段資料校準、後半段檢查覆蓋率
- 費波納契位也測過：碰到 0.382/0.5/0.618 之後的表現跟旁邊的普通價位比，看有沒有特別
"""
import datetime as dt
import json

import numpy as np
import pandas as pd

from app_core import atomic_write_json

from .common import DATA_DIR, db
from .stock import clean, wide

OUT = DATA_DIR / "quant.json"
MIN_AMT = 2e7        # 20 日均成交額 2,000 萬以上才進統計母體
H = 20               # 驗證用的持有天數
SWING = 60           # 費波納契的波段天數
COVER_OK = (0.70, 0.90)  # 八成區間在後半段實際涵蓋的比例，超出這個範圍就不顯示（資料太短時會差很多）
SIG_T = 2.0          # |t| ≥ 2 才算統計上顯著
FIB = (0.236, 0.382, 0.5, 0.618, 0.786)
PLAIN = (0.18, 0.28, 0.33, 0.44, 0.56, 0.68, 0.73)  # 對照組：離每個費波納契位都有一段距離的普通價位

DIMS = {  # 面向：(說明, [(因子, 方向)])
    "動能": ("20 日、60 日漲幅", [("mom20", 1), ("mom60", 1)]),
    "趨勢位置": ("離 60 日高點多近、比月線高多少", [("high60", 1), ("ma20gap", 1)]),
    "資金關注": ("成交額大小、近 5 日量比 60 日均量", [("amt", 1), ("volr", 1)]),
    "籌碼穩定": ("融資使用率，越低分數越高", [("finuse", -1)]),
}


def load_panel(con):
    q = pd.read_sql("SELECT date, code, open, high, low, close, prev_close, volume, amount FROM quotes", con)
    W = wide(q)
    c = W["close"]
    lg = np.log((c / W["prev_close"]).where(lambda x: x > 0))
    A = np.exp(lg.fillna(0).cumsum()).where(c.notna())  # 還原權息的價格指數
    k = A / c
    P = dict(close=c, lg=lg, A=A, open=W["open"] * k, high=W["high"] * k, low=W["low"] * k, amount=W["amount"], vol=W["volume"] / 1000)
    m = pd.read_sql("SELECT date, code, fin_bal, fin_limit FROM margin", con)
    for col in ("fin_bal", "fin_limit"):
        P[col] = m.pivot(index="date", columns="code", values=col).reindex(index=c.index, columns=c.columns)
    P["uni"] = (P["amount"].rolling(20, min_periods=20).mean() >= MIN_AMT) & A.shift(60).notna() & c.notna()
    return P


def factors(P):
    A, v = P["A"], P["vol"]
    fin = (P["fin_bal"] / P["fin_limit"].replace(0, np.nan)).ffill(limit=2)  # 融資晚上 9 點才公布，沒公布先用前一天
    return dict(
        mom20=A / A.shift(20) - 1, mom60=A / A.shift(60) - 1,
        high60=A / P["high"].rolling(60, min_periods=60).max() - 1, ma20gap=A / A.rolling(20, min_periods=20).mean() - 1,
        amt=P["amount"].rolling(20, min_periods=20).mean(), volr=v.rolling(5, min_periods=5).mean() / v.rolling(60, min_periods=60).mean(),
        finuse=fin, vol20=P["lg"].rolling(20, min_periods=15).std())  # 上櫃除權息日沒有昨收，缺幾天仍可以算


def _rank(f, uni):
    return f.where(uni).replace([np.inf, -np.inf], np.nan).rank(axis=1, pct=True)


def dim_ranks(F, uni):
    """每個面向的百分位（0–1，越高越符合教科書的「好」），和四項平均後再排名的總分。
    四項都有才算總分：融資資料比行情短很多，缺一項也算的話，驗證到的就不是畫面上那個分數。"""
    R = {}
    for name, (_, fs) in DIMS.items():
        parts = [_rank(F[k] * sign, uni) for k, sign in fs]
        R[name] = _rank(sum(parts) / len(parts), uni)
    R["綜合"] = _rank(sum(R.values()) / len(R), uni)  # 缺任何一項就是 NaN
    return R


def forward(P, h):
    """隔天開盤買進、持有到第 h 天收盤，減掉同一天母體平均的超額報酬。"""
    fwd = (P["A"].shift(-h) / P["open"].shift(-1) - 1).where(P["uni"])
    return fwd.sub(fwd.mean(axis=1), axis=0)


def validate(r, ex, h):
    """五等分組的歷史表現，和第 5 組減第 1 組的 t 值（重疊持有期間已調整）。
    算顯著的條件：|t| ≥ 2，而且前半段、後半段方向一致。"""
    groups = []
    for i in range(5):
        x = ex.values[((r > i / 5) & (r <= (i + 1) / 5)).values]
        x = x[~np.isnan(x)]
        groups.append(dict(n=int(len(x)), ex=float(x.mean()) if len(x) else None, win=float((x > 0).mean()) if len(x) else None))
    spread = (ex.where(r > 0.8).mean(axis=1) - ex.where(r <= 0.2).mean(axis=1)).dropna()
    if len(spread) <= 4 * h:
        return dict(groups=groups, spread=None, t=None, periods=len(spread) // h, halves=None, sig=False)
    t = float(spread.mean() / (spread.std() / np.sqrt(len(spread) / h)))
    m = len(spread) // 2
    halves = [float(spread.iloc[:m].mean()), float(spread.iloc[m:].mean())]
    return dict(groups=groups, spread=float(spread.mean()), t=t, periods=len(spread) // h, halves=halves,
                sig=bool(abs(t) >= SIG_T and halves[0] * halves[1] > 0))


def range_model(P, F):
    """未來 h 天報酬 ÷（20 日波動 × √h）的歷史分位數 → 80% 區間。前半段校準、後半段檢查。"""
    out = {}
    for h in (5, 20):
        z = ((P["A"].shift(-h) / P["A"] - 1) / (F["vol20"] * np.sqrt(h))).where(P["uni"]).replace([np.inf, -np.inf], np.nan)
        z = z.dropna(how="all")
        half = len(z) // 2
        a, b = z.iloc[:half - h].values.ravel(), z.iloc[half:].values.ravel()  # 中間空 h 天，前半段的報酬不會碰到後半段
        a, b = a[~np.isnan(a)], b[~np.isnan(b)]
        if not len(a) or not len(b):
            out[str(h)] = dict(coverage=None, ok=False, n=0, lo=None, hi=None)
            continue
        lo, hi = np.quantile(a, [0.1, 0.9])
        full = np.concatenate([a, b])
        lo2, hi2 = np.quantile(full, [0.1, 0.9])
        cover = float(((b >= lo) & (b <= hi)).mean())
        out[str(h)] = dict(coverage=cover, ok=COVER_OK[0] <= cover <= COVER_OK[1], n=int(len(b)), lo=float(lo2), hi=float(hi2))
    v = F["vol20"].where(P["uni"])
    a, b = v.rank(axis=1), v.shift(-20).where(P["uni"]).rank(axis=1)
    out["vol_persist"] = float(a.corrwith(b, axis=1).mean())  # 今天的波動排名，和 20 天後的波動排名
    return out


def fib_test(P):
    """上漲波段回檔、碰到某個比例（前一天還沒到）的隔天買進，5 天超額報酬：費波納契位 vs 普通價位。"""
    rh, rl = P["high"].rolling(SWING, min_periods=SWING), P["low"].rolling(SWING, min_periods=SWING)
    hi, lo, hp, lp = rh.max(), rl.min(), rh.apply(np.argmax, raw=True), rl.apply(np.argmin, raw=True)
    ok = P["uni"] & (hi / lo - 1 >= 0.15) & (hp > lp)
    r = (hi - P["low"]) / (hi - lo)
    pr = r.shift(1)
    ex = forward(P, 5)

    def level(L):
        x = ex.values[(ok & (r >= L - 0.015) & (r <= L + 0.015) & (pr < L - 0.015)).values]
        x = x[~np.isnan(x)]
        return dict(level=L, n=int(len(x)), ex=float(x.mean()) if len(x) else 0.0, win=float((x > 0).mean()) if len(x) else 0.0)

    def pool(rows):
        n = sum(x["n"] for x in rows)
        if not n:
            return dict(n=0, ex=None, win=None)
        return dict(n=n, ex=sum(x["ex"] * x["n"] for x in rows) / n, win=sum(x["win"] * x["n"] for x in rows) / n)

    fib, plain = [level(L) for L in FIB], [level(L) for L in PLAIN]
    return dict(levels=fib, plain_levels=plain, fib=pool(fib), plain=pool(plain))


def risk_table(P, F):
    """每檔的風險數字（最近 120 天，至少要有 60 天資料）。"""
    lg = P["lg"].iloc[-120:]
    r = np.exp(lg) - 1
    mkt = r.where(P["uni"].iloc[-120:]).mean(axis=1)  # 母體等權平均當大盤
    A = P["A"].iloc[-120:]
    enough = r.notna().sum() >= 60
    tr = np.maximum(P["high"], P["A"].shift(1)) - np.minimum(P["low"], P["A"].shift(1))
    return pd.DataFrame(dict(
        vol=F["vol20"].iloc[-1] * np.sqrt(244), vol_d=F["vol20"].iloc[-1],
        beta=r.apply(lambda s: s.cov(mkt) / mkt[s.notna()].var()).where(enough), mdd=(A / A.cummax() - 1).min().where(enough),
        var95=r.quantile(0.05).where(enough), atr=(tr / P["A"]).rolling(14).mean().iloc[-1]))


def build(con):
    P = load_panel(con)
    F = factors(P)
    uni = P["uni"]
    R = dim_ranks(F, uni)
    ex = forward(P, H)
    valid = {k: validate(r, ex, H) for k, r in R.items()}
    rng = range_model(P, F)
    fib = fib_test(P)
    risk = risk_table(P, F)
    volrank = _rank(F["vol20"], uni).iloc[-1]
    dates = P["close"].index
    names = dict(con.execute("SELECT code, name FROM quotes WHERE date=?", (dates[-1],)).fetchall())
    stocks = {}
    for code in P["close"].columns[P["close"].iloc[-1].notna()]:
        x = risk.loc[code]
        s = dict(name=names.get(code, code), close=P["close"].iloc[-1][code], uni=bool(uni.iloc[-1][code]),
                 rank={d: r.iloc[-1][code] for d, r in R.items()},
                 raw={f: F[f].iloc[-1][code] for f in ("mom20", "mom60", "high60", "ma20gap", "amt", "volr", "finuse")},
                 risk=dict(x.to_dict(), vol_rank=volrank[code]))
        stocks[code] = s
    return dict(date=dates[-1], generated_at=dt.datetime.now().strftime("%Y-%m-%d %H:%M"), hold=H, universe=int(uni.iloc[-1].sum()),
                period=[str(dates[uni.any(axis=1)][0]), str(dates[-1])], dims={k: v[0] for k, v in DIMS.items()},
                base_win=float((ex.values[~np.isnan(ex.values)] > 0).mean()),  # 隨便挑一檔贏過平均的機率（報酬右偏，通常不到 5 成）
                valid=valid, range=rng, fib=fib, stocks=stocks)


_cache = dict(mtime=None, data=None)


def load():
    mt = OUT.stat().st_mtime
    if _cache["mtime"] != mt:
        _cache.update(data=json.loads(OUT.read_text(encoding="utf-8")), mtime=mt)
    return _cache["data"]


def _pct_of(values, x):
    """x 在 values 裡的百分位（0–1）。"""
    v = np.array([a for a in values if a is not None], dtype=float)
    return None if x is None or not len(v) else float((v < x).mean() + (v == x).mean() / 2)


def stock_view(code, valuation, revenue):
    """單一檔的評估：全市場算好的結果，加上主站的估值、月營收（只給排名，沒有歷史可以回測，不計分）。"""
    q = load()
    s = q["stocks"].get(code)
    if not s:
        return None
    out = dict({k: v for k, v in q.items() if k != "stocks"}, code=code, **s)
    pos = lambda x: x if x is not None and x > 0 else None
    val, rev = valuation.get(code) or {}, revenue.get(code) or {}
    out["value"] = [
        dict(key="本益比", value=pos(val.get("pe_ratio")), pct=_pct_of([pos(v.get("pe_ratio")) for v in valuation.values()], pos(val.get("pe_ratio")))),
        dict(key="股價淨值比", value=pos(val.get("pb_ratio")), pct=_pct_of([pos(v.get("pb_ratio")) for v in valuation.values()], pos(val.get("pb_ratio")))),
        dict(key="殖利率", value=val.get("dividend_yield"), pct=_pct_of([v.get("dividend_yield") for v in valuation.values()], val.get("dividend_yield"))),
        dict(key="月營收年增率", value=rev.get("revenue_yoy_pct"), pct=_pct_of([v.get("revenue_yoy_pct") for v in revenue.values()], rev.get("revenue_yoy_pct"))),
    ]
    return out


def main():
    con = db()
    try:
        out = clean(build(con))
    finally:
        con.close()
    atomic_write_json(OUT, out)  # 網頁可能正在讀，先寫暫存檔再換上去
    v = out["valid"]["綜合"]
    test = ("資料天數不夠，還不能驗證分數" if v["t"] is None else
            f"綜合分數第 5 組減第 1 組 {v['spread']*100:+.2f}%（t={v['t']:.2f}，{v['periods']} 段，前後半段 {v['halves'][0]*100:+.1f}% / {v['halves'][1]*100:+.1f}%）")
    print(f"量化評估：{len(out['stocks'])} 檔，統計母體 {out['universe']} 檔；{test}")


if __name__ == "__main__":
    main()
