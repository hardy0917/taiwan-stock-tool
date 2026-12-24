"""族群強度排行：用證交所產業別，把同族群股票的漲幅、廣度、資金流向、融資合在一起排名，並回測強勢族群之後還強不強。

用法：python -m radar.sectors   → 產生 report/sectors.html
"""
import datetime as dt
import json

import numpy as np
import pandas as pd

from .common import REPORT_DIR, ROOT, db
from .stock import clean

MIN_AMT = 2e7       # 只算 20 日均成交額 2,000 萬以上的股票
MIN_N = 3           # 族群至少要 3 檔才排名
HEAT_DAYS = 20      # 熱力圖顯示最近幾天
HORIZONS = (1, 5, 20)
# 強度分數 = 以下各項在所有族群裡的百分位，平均起來（0–100）
SCORE_PARTS = [("r5", "5 日漲幅"), ("r20", "20 日漲幅"), ("above20", "站上月線比例"),
               ("newhigh", "創 20 日新高比例"), ("flow", "資金流入")]


def load():
    con = db()
    q = pd.read_sql("SELECT date, code, close, prev_close, amount, is_limit_up FROM quotes", con)
    ind = pd.read_sql("SELECT code, name, industry FROM industry", con).set_index("code")
    m = pd.read_sql("SELECT date, code, fin_bal FROM margin", con)
    tx = pd.read_sql("SELECT date, close FROM taiex ORDER BY date", con).set_index("date").close
    con.close()
    W = lambda df, col: df.pivot(index="date", columns="code", values=col).sort_index()
    c = W(q, "close")
    cols = [x for x in c.columns if x in ind.index]
    c = c[cols]
    pc, amt, lu = W(q, "prev_close")[cols], W(q, "amount")[cols], W(q, "is_limit_up")[cols]
    fin = W(m, "fin_bal").reindex(index=c.index, columns=cols) if not m.empty else None
    return c, pc, amt, lu, fin, ind.loc[cols], tx.reindex(c.index)


def stock_metrics(c, pc, amt, lu, fin):
    cum = np.log(c / pc).fillna(0).cumsum()
    ret = lambda n: (np.exp(cum - cum.shift(n)) - 1).where(c.notna() & c.shift(n).notna())
    M = dict(r1=ret(1), r5=ret(5), r20=ret(20), r60=ret(60),
             above20=(c > c.rolling(20, min_periods=20).mean()).astype(float).where(c.notna()),
             above60=(c > c.rolling(60, min_periods=60).mean()).astype(float).where(c.notna()),
             newhigh=(c >= c.shift(1).rolling(20, min_periods=20).max()).astype(float).where(c.notna()),
             up=(c > pc).astype(float).where(c.notna()), limitup=lu.astype(float),
             amt=amt, volr=amt / amt.shift(1).rolling(20, min_periods=15).mean())
    for h in HORIZONS:  # 之後 h 天的報酬（回測用）
        M[f"f{h}"] = (np.exp(cum.shift(-h) - cum) - 1).where(c.shift(-h).notna())
    if fin is not None:
        M["fin5"] = fin / fin.shift(5) - 1
        M["fin"] = fin
    liquid = amt.rolling(20, min_periods=15).mean() >= MIN_AMT
    return M, liquid


def sector_frames(M, liquid, ind):
    """每天每個族群的指標（只用流動性夠的股票，等權平均）。"""
    lab = ind.industry
    gmean = lambda f: f.where(liquid).T.groupby(lab).mean().T
    S = {k: gmean(M[k]) for k in ("r1", "r5", "r20", "r60", "above20", "above60", "newhigh", "up") + tuple(f"f{h}" for h in HORIZONS)}
    S["n"] = liquid.astype(float).T.groupby(lab).sum().T
    S["limitup"] = M["limitup"].where(liquid).T.groupby(lab).sum().T
    a = M["amt"].where(liquid)
    share = a.T.groupby(lab).sum().T.div(a.sum(axis=1), axis=0)
    S["share"] = share
    S["flow"] = share / share.shift(1).rolling(20, min_periods=15).mean() - 1   # 今天成交占比 vs 過去 20 天
    if "fin" in M:
        f = M["fin"].where(liquid)
        fs = f.T.groupby(lab).sum(min_count=1).T
        f5 = f.shift(5).where(f.notna()).T.groupby(lab).sum(min_count=1).T
        S["fin5"] = fs / f5 - 1
    ok = S["n"] >= MIN_N
    for k in S:
        S[k] = S[k].where(ok)
    pr = [S[k].rank(axis=1, pct=True) for k, _ in SCORE_PARTS]
    S["score"] = sum(pr) / len(pr) * 100
    S["rank"] = S["score"].rank(axis=1, ascending=False, method="min")
    return S


def backtest(S, h):
    """每天依強度分數把族群分成前 5 名、後 5 名，看之後 h 天的族群平均報酬（分數只用當天以前的資料）。"""
    sc, f5 = S["score"], S[f"f{h}"]
    rows = []
    for d in sc.index[60:]:
        s, f = sc.loc[d].dropna(), f5.loc[d]
        f = f.reindex(s.index).dropna()
        s = s.reindex(f.index)
        if len(s) < 10:
            continue
        order = s.sort_values(ascending=False).index
        rows.append(dict(date=d, top=f[order[:5]].mean(), bottom=f[order[-5:]].mean(), all=f.mean(),
                         ic=s.rank().corr(f.rank())))
    if not rows:
        return None
    t = pd.DataFrame(rows)
    by_month = [dict(month=m, top=float(g.top.mean()), bottom=float(g.bottom.mean()), all=float(g["all"].mean()), n=int(len(g)))
                for m, g in t.groupby(t.date.str[:7])]
    return dict(h=h, n=int(len(t)), from_=t.date.min(), to=t.date.max(),
                top=float(t.top.mean()), bottom=float(t.bottom.mean()), all=float(t["all"].mean()),
                top_beat=float((t.top > t["all"]).mean()), spread_win=float((t.top > t.bottom).mean()),
                ic=float(t.ic.mean()), monthly=by_month)


def main():
    c, pc, amt, lu, fin, ind, tx = load()
    M, liquid = stock_metrics(c, pc, amt, lu, fin)
    S = sector_frames(M, liquid, ind)
    T = c.index[-1]
    bt = [b for b in (backtest(S, h) for h in HORIZONS) if b]
    print(f"族群 {int(S['score'].loc[T].notna().sum())} 個，資料到 {T}")
    for b in bt:
        print(f"  回測 {b['h']} 天：前 5 名 {b['top']*100:+.2f}%、後 5 名 {b['bottom']*100:+.2f}%、全部 {b['all']*100:+.2f}%，排名相關 {b['ic']:.3f}")

    days = list(c.index)
    t5 = days[-6]
    # 融資餘額比行情晚公布（約晚上 9 點），今天還沒有就用最近一天有的
    fin_date = None
    if "fin5" in S and S["fin5"].notna().any().any():
        fin_date = S["fin5"].dropna(how="all").index[-1]
    rows = []
    for g in S["score"].loc[T].dropna().sort_values(ascending=False).index:
        get = lambda k, d=T: S[k].loc[d, g] if k in S and g in S[k].columns else np.nan
        rows.append(dict(industry=g, score=get("score"), rank=get("rank"), rank5=get("rank", t5),
                         parts={k: S[k].rank(axis=1, pct=True).loc[T, g] * 100 for k, _ in SCORE_PARTS},
                         r1=get("r1"), r5=get("r5"), r20=get("r20"), r60=get("r60"), up=get("up"),
                         above20=get("above20"), above60=get("above60"), newhigh=get("newhigh"),
                         limitup=get("limitup"), limitup5=float(S["limitup"][g].iloc[-5:].sum()),
                         flow=get("flow"), share=get("share"), fin5=get("fin5", fin_date) if fin_date else None, n=get("n"),
                         spark=[None if np.isnan(v) else round(float(v), 1) for v in S["score"][g].iloc[-60:].values]))
    heat_days = days[-HEAT_DAYS:]
    heat = {r["industry"]: [None if np.isnan(v) else round(float(v), 1) for v in S["score"].loc[heat_days, r["industry"]].values]
            for r in rows}
    heat_r5 = {r["industry"]: [None if np.isnan(v) else round(float(v), 4) for v in S["r5"].loc[heat_days, r["industry"]].values]
               for r in rows}

    # 每個族群的成分股（今天流動性夠的）
    members = {}
    lq = liquid.loc[T]
    for code in lq[lq].index:
        g = ind.industry.get(code)
        m = lambda k: M[k].loc[T, code] if k in M else np.nan
        members.setdefault(g, []).append(dict(code=code, name=ind.name.get(code, code), close=c.loc[T, code],
                                              r1=m("r1"), r5=m("r5"), r20=m("r20"), r60=m("r60"), volr=m("volr"),
                                              above20=m("above20"), newhigh=m("newhigh"), limitup=m("limitup"),
                                              fin5=M["fin5"].loc[fin_date, code] if fin_date and "fin5" in M else None,
                                              amt=m("amt") / 1e8))
    for g in members:
        members[g].sort(key=lambda x: -(x["r5"] if x["r5"] == x["r5"] else -9))
    txr = lambda n: float(tx.iloc[-1] / tx.iloc[-1 - n] - 1) if tx.notna().sum() > n else None
    data = clean(dict(
        generated_at=dt.datetime.now().strftime("%Y-%m-%d %H:%M"), date=T, fin_date=fin_date, rows=rows, heat_days=heat_days,
        heat=heat, heat_r5=heat_r5, members=members, backtest=bt, taiex=dict(r1=txr(1), r5=txr(5), r20=txr(20)),
        params=dict(min_amt=MIN_AMT, min_n=MIN_N, parts=[dict(key=k, label=l) for k, l in SCORE_PARTS])))
    tpl = (ROOT / "sectors_template.html").read_text(encoding="utf-8")
    blob = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("</", "<\\/")
    out = REPORT_DIR / "sectors.html"
    out.write_text(tpl.replace("/*__DATA__*/null", blob), encoding="utf-8")
    print(f"報表：{out}")


if __name__ == "__main__":
    main()
