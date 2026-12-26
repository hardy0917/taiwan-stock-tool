"""族群強度：只列現在最強的 5 個族群、每個族群的帶頭股，以及最近幾週前 5 名怎麼換。

用法：python -m radar.sectors   → 產生 report/sectors.html

「強」用 60 日漲幅排：2018～2026 試過 13 種排法（5／10／20／60／120 日漲幅、站上月線、創新高、量增、
排名上升…），沒有一種能準確預測下一個強勢族群，60 日漲幅是三段期間都贏過平均的其中一種，也最好懂。
"""
import datetime as dt
import json

import numpy as np
import pandas as pd

from .common import REPORT_DIR, ROOT, db
from .stock import clean

MIN_AMT = 5e7       # 只算 20 日均成交額 5,000 萬以上的股票
MIN_N = 5           # 族群至少要 5 檔，不然一檔大漲就衝上第一名
SKIP = {"其他業"}   # 什麼都有，不算一個族群
TOP, LEADERS = 5, 3
WEEKS = 6           # 輪動表看最近幾週（一格 5 個交易日）
# 同一套排法在 2018～2026 的結果：前 5 名隔天收盤買、抱 20 個交易日的平均，跟全部族群比（還沒扣交易成本）
HISTORY = [dict(label="2018～2021", top=.0140, all=.0118, beat=.51), dict(label="2022～2025/6", top=.0103, all=.0057, beat=.55),
           dict(label="2025/7～2026/12", top=.0206, all=.0130, beat=.54)]
STAY = {"5": .78, "20": .56}   # 前 5 名過 5／20 個交易日後還在前 5 的比例


def load():
    con = db()
    q = pd.read_sql("SELECT date, code, close, prev_close, amount FROM quotes", con)
    ind = pd.read_sql("SELECT code, name, industry FROM industry", con).set_index("code")
    con.close()
    ind = ind[~ind.industry.isin(SKIP)]
    q = q[q.code.isin(ind.index)]
    W = lambda col: q.pivot(index="date", columns="code", values=col).sort_index()
    c = W("close")
    return c, W("prev_close"), W("amount"), ind.loc[c.columns]


def rank_frames(c, pc, amt, ind):
    """每天每個族群 5／20／60 日的平均漲幅（等權）和名次。用官方昨收累乘，除權息不會算成下跌。"""
    cum = np.log(c / pc).fillna(0).cumsum()
    R = {n: (np.exp(cum - cum.shift(n)) - 1).where(c.notna()) for n in (1, 5, 20, 60)}
    liquid = amt.rolling(20, min_periods=15).mean() >= MIN_AMT
    count = liquid.astype(float).T.groupby(ind.industry).sum().T
    S = {n: r.where(liquid).T.groupby(ind.industry).mean().T.where(count >= MIN_N) for n, r in R.items()}
    return R, liquid, S, S[60].rank(axis=1, ascending=False, method="first")


def main():
    c, pc, amt, ind = load()
    R, liquid, S, rank = rank_frames(c, pc, amt, ind)
    days, T = list(c.index), c.index[-1]
    if rank.loc[T].notna().sum() < TOP:
        raise SystemExit("行情不到 60 天，還排不出族群強度")
    order = rank.loc[T].dropna().sort_values().index
    marks = [d for d in days[::-1][::5][:WEEKS][::-1] if rank.loc[d].notna().any()]
    weeks = [dict(date=d, top=list(rank.loc[d].dropna().sort_values().index[:TOP])) for d in marks]
    prev = weeks[-2]["top"] if len(weeks) > 1 else []

    rows = []
    for g in order[:TOP]:
        codes = [x for x in liquid.columns[liquid.loc[T]] if ind.industry[x] == g]
        stocks = [dict(code=x, name=ind.name[x], close=c.loc[T, x], amt=amt.loc[T, x] / 1e8, **{f"r{n}": R[n].loc[T, x] for n in R}) for x in codes]
        stocks.sort(key=lambda s: -(s["r60"] if s["r60"] == s["r60"] else -9))
        run = 0   # 已經連續幾天在前 5
        for d in days[::-1]:
            if not rank.loc[d].get(g, 99) <= TOP:
                break
            run += 1
        rows.append(dict(industry=g, n=len(codes), run=run, new=bool(prev) and g not in prev, up=float(np.mean([s["r60"] > 0 for s in stocks])),
                         stocks=stocks, **{f"r{n}": S[n].loc[T, g] for n in S}))
    data = clean(dict(
        generated_at=dt.datetime.now().strftime("%Y-%m-%d %H:%M"), date=T, rows=rows, weeks=weeks, leaders=LEADERS,
        gone=[g for g in prev if g not in weeks[-1]["top"]], total=len(order), avg={f"r{n}": S[n].loc[T].mean() for n in S},
        next=[dict(industry=g, r60=S[60].loc[T, g], r5=S[5].loc[T, g]) for g in order[TOP:TOP + 3]],
        history=HISTORY, stay=STAY, params=dict(min_amt=MIN_AMT, min_n=MIN_N)))
    tpl = (ROOT / "sectors_template.html").read_text(encoding="utf-8")
    blob = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("</", "<\\/")
    out = REPORT_DIR / "sectors.html"
    out.write_text(tpl.replace("/*__DATA__*/null", blob), encoding="utf-8")
    print(f"族群強度 {T}：" + "、".join(f"{r['industry']} {r['r60']*100:+.0f}%" for r in rows) + f" → {out}")


if __name__ == "__main__":
    main()
