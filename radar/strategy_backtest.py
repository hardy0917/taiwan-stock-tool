"""策略選股的回測：讀 data/history.db，寫出 radar/strategy_stats.json（頁面上的勝率從這裡來）。

用法：python -m radar.history 2022-01-03   （先回補歷史，約 3 小時，可中斷續抓）
      python -m radar.strategy_backtest

規則只用 2025-03-31 以後的資料找（研究期），定案後才拿之前的資料驗收一次（驗收期）。兩段分開列。
"""
import datetime as dt
import json
import sqlite3
import sys

import numpy as np
import pandas as pd

from . import strategy as Z
from .common import DATA_DIR, DB_PATH

SPLIT = "2025-03-31"
NEW_RULE = "2026-08-10"  # 處置新制：多數從 10 個交易日、5～20 分鐘撮合，改成 5 個交易日、2 分鐘撮合
VARIANTS = {  # 換出場方式的對照
    "trust": [("賺 5%／賠 10%／20 天（採用）", None), ("賺 8%／賠 10%／20 天", dict(tp=0.08, sl=0.10, hold=20)), ("不停利停損，抱 20 天", dict(tp=None, sl=None, hold=20))],
    "disposal": [("賺 10%／不停損／40 天（採用）", None), ("賺 10%／賠 20%／20 天", dict(tp=0.10, sl=0.20, hold=20)), ("不停利停損，抱 20 天", dict(tp=None, sl=None, hold=20))],
}


def nw_t(x, lag):
    """Newey-West t 值：持有期間重疊，相鄰幾天的報酬不獨立，要扣掉。"""
    x = np.asarray(x, float)
    n = len(x)
    if n < 20:
        return None
    u = x - x.mean()
    m = min(lag, n // 4)
    v = (u @ u) / n + 2 * sum((1 - k / (m + 1)) * (u[k:] @ u[:-k]) / n for k in range(1, m + 1))
    return float(x.mean() / np.sqrt(v / n)) if v > 0 else None


def first_only(tr):
    """同一檔連續出訊號只算第一筆，出場後才算下一筆（實際操作比較像這樣）。"""
    keep, busy = [], {}
    for i, r in tr.sort_values("date").iterrows():
        if r.date >= busy.get(r.code, ""):
            keep.append(i)
            busy[r.code] = r.exit_date
    return tr.loc[keep]


def add_similar(P, F, tr, rule, k=5):
    """更嚴格的對照：同一天、沒在處置的股票裡，近 20 天漲幅和波動最接近的 k 檔，用同樣的出場方式。
    強勢股本來就容易碰到停利價，跟全市場隨便買比會高估策略。結果放進 sim、sim_win 兩欄。"""
    idx = P["close"].index
    free = P["uni"].copy()
    for code, s, e in P["disposal"].itertuples(index=False):
        if code in free.columns:
            a = max(idx.searchsorted(s) - 1, 0)  # 從公告那天算起
            free.loc[idx[a]:e, code] = False
    vol = np.log(P["A"]).diff().rolling(20, min_periods=20).std()
    pool = Z.simulate(P, free, rule)
    at = lambda t, f: f.to_numpy()[idx.get_indexer(t.date), f.columns.get_indexer(t.code)]
    for t in (pool, tr):
        t["lvol"], t["gain"] = np.log(at(t, vol)), at(t, F["r20"])
    pool = pool[np.isfinite(pool.lvol) & np.isfinite(pool.gain)]
    groups = {d: g for d, g in pool.groupby("date")}
    sim, win = [], []
    for r in tr.itertuples():
        g = groups.get(r.date)
        if g is not None:
            g = g[g.code != r.code]
        if g is None or len(g) < 50 or not np.isfinite(r.lvol + r.gain):
            sim.append(np.nan); win.append(np.nan)
            continue
        dist = ((g.lvol - r.lvol) / g.lvol.std()) ** 2 + ((g.gain - r.gain) / g.gain.std()) ** 2
        near = g.ret.to_numpy()[np.argsort(dist.to_numpy(), kind="stable")[:k]]
        sim.append(near.mean()); win.append((near > 0).mean())
    tr["sim"], tr["sim_win"] = sim, win
    return tr.drop(columns=["lvol", "gain"])


def summary(tr, base, hold):
    if len(tr) < 5:
        return dict(n=int(len(tr)))
    r = tr.ret
    b = base.reindex(tr.date)
    day = tr.groupby("date").ret.mean()
    ex = (day - base["avg"].reindex(day.index)).dropna()
    win, loss = r[r > 0], r[r <= 0]
    one = first_only(tr).ret
    extra = {}
    if "sim" in tr:
        m = tr.dropna(subset=["sim"])
        extra = dict(sim_n=int(len(m)), sim_win=float(m.sim_win.mean()), sim_avg=float(m.sim.mean()), sim_t=nw_t((m.ret - m.sim).groupby(m.date).mean(), hold))
    return dict(**extra, n=int(len(r)), days=int(tr.date.nunique()), stocks=int(tr.code.nunique()), win=float((r > 0).mean()), avg=float(r.mean()),
                base_win=float(b["win"].mean()), base_avg=float(b["avg"].mean()), avg_win=float(win.mean()) if len(win) else None,
                avg_loss=float(loss.mean()) if len(loss) else None, pf=float(win.sum() / -loss.sum()) if len(loss) and loss.sum() else None,
                worst=float(r.min()), big_loss=float((r < -0.2).mean()), held=float(tr.days.mean()), t=nw_t(ex, hold),
                one_n=int(len(one)), one_win=float((one > 0).mean()), one_avg=float(one.mean()))


def existing(P, F, cut, periods):
    """網站原本的篩選器用同樣標準測一次（只測得到有歷史資料的條件，營收、本益比沒有歷史所以沒放）。"""
    A, c = P["A"], P["close"]
    ma20 = A.rolling(20, min_periods=20).mean()
    slope = ma20 / ma20.shift(10) - 1
    lvl = (((F["z"] + 2) / 4).clip(0, 1) * 10)
    vol5 = P["volume"].rolling(5).mean().shift(1)
    inst5 = P["total"].rolling(5, min_periods=5).sum() > 0
    streak = lambda x: (x > 0) & (x.shift(1) > 0) & (x.shift(2) > 0)
    pull = P["uni"] & (slope >= -0.01) & np.where(slope >= 0.01, lvl <= 5, (lvl <= 1) | ((lvl - 5.5).abs() <= 1)) & inst5
    black = (P["uni"] & (c < P["open"]) & (P["high"] - P["open"] >= P["open"] - c) & (P["volume"] > vol5)
             & (P["high"] >= P["high"].rolling(20, min_periods=20).max().shift(1) * 0.97))
    long_rule, short_rule = Z.RULES["trust"], dict(tp=None, sl=None, hold=10)
    rows = [("選股篩選（拉回低接＋法人 5 日買超）", pull, False), ("法人買超（法人或投信連買 3 天）", P["uni"] & (streak(P["total"]) | streak(P["trust"])), False),
            ("放空篩選（處置前噴出上軌，放空）", P["uni"] & F["eve"] & (F["z"] > 2), True), ("高點反轉黑K（爆量，放空）", black, True)]
    base = {False: Z.random_base(P, long_rule), True: None}
    b = Z.simulate(P, P["uni"], short_rule)
    b["ret"] = -(b.ret + Z.COST) - Z.COST
    g = b.groupby("date").ret
    base[True] = pd.DataFrame(dict(avg=g.mean(), win=g.apply(lambda x: (x > 0).mean())))
    out = []
    for label, sig, short in rows:
        t = Z.simulate(P, sig.astype(bool), short_rule if short else long_rule)
        if short:
            t["ret"] = -(t.ret + Z.COST) - Z.COST  # 放空：股價跌才賺，成本一樣扣
        out.append(dict(label=label, short=short, **{k: summary(cut(t, k), base[short], 20) for k in periods}))
    return out


def run(con, start="0000"):
    P = Z.load(con, start)
    S, F = Z.signals(P)
    days = P["close"].index
    periods = {"holdout": ("0000", SPLIT), "research": (SPLIT, "9999")}
    cut = lambda tr, k: tr[(tr.date >= periods[k][0]) & (tr.date < periods[k][1])]
    out = dict(generated_at=dt.datetime.now().strftime("%Y-%m-%d"), cost=Z.COST, split=SPLIT, range=[days[0], days[-1]], rules={})
    for key, rule in Z.RULES.items():
        base = Z.random_base(P, rule)
        tr = add_similar(P, F, Z.simulate(P, S[key], rule), rule)
        R = {k: summary(cut(tr, k), base, rule["hold"]) for k in periods}
        for k in periods:
            c = cut(tr, k)
            R[k]["range"] = [c.date.min(), c.date.max()] if len(c) else None
        half = tr.date.str[:4] + np.where(tr.date.str[5:7].astype(int) <= 6, " 上", " 下")
        R["halves"] = [dict(label=h, **summary(g, base, rule["hold"])) for h, g in tr.groupby(half)]
        R["years"] = [dict(label=y, **summary(g, base, rule["hold"])) for y, g in tr.groupby(tr.date.str[:4])]
        if key == "disposal":
            R["new_rule"] = dict(since=NEW_RULE, **summary(tr[tr.entry_date >= NEW_RULE], base, rule["hold"]))
        R["variants"] = []
        for label, alt in VARIANTS[key]:
            b2, t2 = (base, tr) if alt is None else (Z.random_base(P, alt), Z.simulate(P, S[key], alt))
            R["variants"].append(dict(label=label, **{k: summary(cut(t2, k), b2, (alt or rule)["hold"]) for k in periods}))
        if key == "trust":
            tiers = Z.simulate(P, F["core"], rule)
            score = F["score"].stack()
            tiers["score"] = [score[(d, c)] for d, c in zip(tiers.date, tiers.code)]
            off = Z.simulate(P, F["ready"] & ~S["trust"], rule)
            R["market_off"] = {k: summary(cut(off, k), base, rule["hold"]) for k in periods}
            R["tiers"] = [dict(score=s, **{k: summary(cut(tiers[tiers.score == s], k), base, rule["hold"]) for k in periods}) for s in range(6)]
        out["rules"][key] = R
    out["existing"] = existing(P, F, cut, periods)
    return out


def main(start="0000", save=True):
    con = sqlite3.connect(f"file:{(DATA_DIR / 'history.db').as_posix()}?mode=ro", uri=True)
    con.execute("ATTACH DATABASE ? AS cache", (f"file:{DB_PATH.as_posix()}?mode=ro",))  # 加權指數在 cache.db
    out = Z.clean(run(con, start))
    con.close()
    pc = lambda x: "—" if x is None else f"{x * 100:.1f}%"
    for key, R in out["rules"].items():
        print("==", Z.RULES[key]["name"])
        for k in ("research", "holdout"):
            r = R[k]
            if r.get("win") is not None:
                print(f"  {k} {r['range']} n={r['n']} 勝率 {pc(r['win'])}（隨便買 {pc(r['base_win'])}）平均 {pc(r['avg'])}（{pc(r['base_avg'])}）"
                      f" 賺賠比 {r['pf']} t={r['t']} 最慘 {pc(r['worst'])}；同檔不重複 n={r['one_n']} {pc(r['one_win'])} {pc(r['one_avg'])}")
    if save:
        Z.STATS.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print("寫入", Z.STATS)
    return out


if __name__ == "__main__":
    main(*(sys.argv[1:2] or ["0000"]))
