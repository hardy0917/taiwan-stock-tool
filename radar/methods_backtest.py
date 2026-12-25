"""選股三方法的回測 → radar/methods_stats.json（頁面上的勝率從這裡來）。只有重做回測時才需要跑。

用法：python -m radar.methods_backtest <研究資料夾>
資料夾裡要有：panel.pkl（Yahoo 10 年日K，還原權息）、research.db（處置股名單）、rev.json（月營收）、fut/（外資台指期未平倉）

規則只用 2022～2025/6 的資料找，2018～2021 和 2025/7～2026/12 拿來驗證，三段分開列。
"""
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from . import methods as M
from .common import DB_PATH
from .strategy_backtest import NEW_RULE, nw_t

PERIODS = [("research", "2022～2025/6", "2022", "2025-07"), ("old", "2018～2021", "2018", "2022"), ("new", "2025/7～2026/12", "2025-07", "2027")]


def load(folder):
    P, tw = pd.read_pickle(folder / "panel.pkl")
    c, k = P["c"], P["a"] / P["c"]
    con = sqlite3.connect(f"{(folder / 'research.db').resolve().as_uri()}?mode=ro", uri=True)
    disposal = pd.read_sql("SELECT code, start, end FROM disposal", con)
    con.close()
    con = sqlite3.connect(f"{DB_PATH.as_uri()}?mode=ro", uri=True)
    industry = pd.read_sql("SELECT code, industry FROM industry", con).set_index("code").industry
    con.close()
    f = pd.DataFrame(json.loads((folder / "fut" / "TaiwanFuturesInstitutionalInvestors_TX.json").read_text()))
    f = f[f.institutional_investors == "外資"].set_index("date")
    fut = (f.long_open_interest_balance_volume - f.short_open_interest_balance_volume).astype(float).sort_index()
    r = json.loads((folder / "rev.json").read_text())
    revenue = pd.DataFrame([(x[5:], x[:4], v[0], v[1]) for x, v in r.items()], columns=["ym", "code", "rev", "last_year"])
    return M.context(P["o"] * k, P["h"] * k, P["l"] * k, P["a"], c, P["v"], c * P["v"], disposal, tw, industry, fut, revenue)


def outcome(X, b, last, J, tp, sl=None):
    """同一天買很多檔、用同一套出場規則的淨報酬（對照組用，跟 run_trade 同樣算法）。"""
    en = X.o[b, J]
    out, live = np.full(len(J), np.nan), ~np.isnan(en) & ~(en >= X.pc[b, J] * M.LIMIT)
    for t in range(b, min(X.T, last + 6)):
        o, h, l, a = X.o[t, J], X.h[t, J], X.l[t, J], X.a[t, J]
        ok = live & ~np.isnan(a) & ~((h == l) & (a < X.pc[t, J] * 0.92))
        for hit, px in (((l <= en * (1 - sl)) if sl else None, np.minimum(o, en * (1 - (sl or 0)))), ((h >= en * (1 + tp)) if tp else None, np.maximum(o, en * (1 + (tp or 0))))):
            if hit is not None and t <= last:
                m = ok & hit
                out[m], live[m], ok[m] = (px / en - 1)[m], False, False
        if t >= last:
            out[ok], live[ok] = (a / en - 1)[ok], False
        if not live.any():
            break
    return out - M.COST


def controls(X, rows, last_of, tp, sl=None, similar=True, k=5):
    """對照組，進出場規則完全一樣：base = 同一天隨便買一檔；sim = 沒在處置、近 20 天漲幅和波動最接近的 5 檔。"""
    vol = pd.DataFrame(X.lr).rolling(20, min_periods=20).std()
    vol = np.log(vol.where(vol > 0)).to_numpy()
    eve = np.zeros_like(X.uni)
    for code, s in X.disposal[["code", "start"]].itertuples(index=False):
        p = X.days.searchsorted(s)
        if code in X.ci and 1 <= p <= X.T:
            eve[p - 1, X.ci[code]] = True
    cache = {}
    for r in rows:
        b, last = r["b"], last_of(r)
        if (b, last) not in cache:
            J = np.nonzero(X.uni[b - 1])[0]
            cache[b, last] = J, outcome(X, b, last, J, tp, sl)
        J, g = cache[b, last]
        r["base"], r["base_win"] = np.nanmean(g), (g[~np.isnan(g)] > 0).mean()
        if not similar:
            continue
        v, m = vol[b - 1, J], X.r20[b - 1, J]
        ok = ~X.during[b - 1, J] & ~eve[b - 1, J] & ~X.during[min(b, X.T - 1), J] & np.isfinite(v) & np.isfinite(m)
        v0, m0 = vol[b - 1, r["j"]], X.r20[b - 1, r["j"]]
        d = ((v[ok] - v0) / v[ok].std()) ** 2 + ((m[ok] - m0) / m[ok].std()) ** 2
        s = g[ok][np.argsort(d, kind="stable")[:k]]
        s = s[~np.isnan(s)]
        r["sim"], r["sim_win"] = (s.mean(), (s > 0).mean()) if len(s) else (np.nan, np.nan)
    return rows


def summary(X, rows, lag=5):
    if not rows:
        return dict(n=0)
    t = pd.DataFrame(rows)
    r, win, loss = t.ret, t.ret[t.ret > 0], t.ret[t.ret <= 0]
    out = dict(n=int(len(t)), win=(r > 0).mean(), avg=r.mean(), median=r.median(), avg_win=win.mean(), avg_loss=loss.mean(), worst=r.min(), big_loss=(r < -0.2).mean(), held=(t["at"] - t["b"] + 1).mean())
    for key in ("base", "sim"):
        if key in t:
            out.update({f"{key}_win": t[f"{key}_win"].mean(), f"{key}_avg": t[key].mean(), f"{key}_t": nw_t((t.ret - t[key]).groupby(t.b).mean().dropna(), lag)})
    if "long" in t:
        out.update(long_win=(t.long > 0).mean(), long_avg=t.long.mean(), short_avg=t.short_ret.mean(), long_worst=t.long.min(), t=nw_t(t.groupby("b").ret.mean(), lag))
    return {k: (round(float(v), 5) if v is not None and v == v else None) if k != "n" else v for k, v in out.items()}


def periods(X, rows):
    d = lambda r: X.days[r["b"]]
    return {key: summary(X, [r for r in rows if a <= d(r) < z]) for key, _, a, z in PERIODS}


def years(X, rows):
    by = {}
    for r in rows:
        by.setdefault(X.days[r["b"]][:4], []).append(r)
    return [dict(label=y, **summary(X, by[y])) for y in sorted(by) if y >= "2018"]


def main(folder):
    X = load(Path(folder))
    out = dict(range=[X.days[0], X.days[-1]], periods=[dict(key=k, label=n) for k, n, *_ in PERIODS])

    ev = M.disposal_events(X)
    last = lambda r: r["ev"].last
    base = controls(X, M.disposal_trades(X, events=ev), last, M.DISPOSAL["tp"])
    out["disposal"] = dict(periods=periods(X, base), years=years(X, base), new_rule=dict(since=NEW_RULE, **summary(X, [r for r in base if r["ev"].start >= NEW_RULE])), variants=[
        dict(label=n, periods=periods(X, controls(X, M.disposal_trades(X, tp=tp, sl=sl, events=ev), last, tp, sl))) for n, tp, sl in (
            ("賺 5% 就賣", 0.05, None), ("賺 10% 就賣（採用）", 0.10, None), ("賺 15% 就賣", 0.15, None), ("不停利，抱到最後一天", None, None), ("賺 10% 就賣，賠 15% 停損", 0.10, 0.15))])

    hold = lambda h: (lambda r: r["b"] + h - 1)
    setup, gate, R = M.revenue_setup(X, M.year_high(X)), M.market_ok(X), M.REVENUE
    rows = controls(X, M.revenue_trades(X, setup, gate), hold(R["hold"]), R["tp"], R["sl"], similar=False)
    var = []
    for n, g, tp, sl, h in (("大盤條件都符合（採用）", gate, R["tp"], R["sl"], R["hold"]), ("不看大盤", np.ones(X.T, bool), R["tp"], R["sl"], R["hold"]),
                            ("賺 10%／不停損／40 天", gate, 0.10, None, 40), ("賺 20%／賠 10%／60 天", gate, 0.20, 0.10, 60)):
        var.append(dict(label=n, periods=periods(X, controls(X, M.revenue_trades(X, setup, g, tp, sl, h), hold(h), tp, sl, similar=False))))
    out["revenue"] = dict(periods=periods(X, rows), years=years(X, rows), variants=var)

    prs = M.pair_trades(X, M.disposal_trades(X, tp=None, events=ev))
    mk = lambda r: X.tx[r["at"]] / X.tx[r["b"] - 1] - 1
    out["pair"] = dict(periods=periods(X, prs), years=years(X, prs), markets=[dict(label=n, **summary(X, [r for r in prs if a <= mk(r) < z])) for n, a, z in (
        ("大盤跌超過 3%", -9, -0.03), ("大盤跌 0～3%", -0.03, 0), ("大盤上漲", 0, 9))])

    M.STATS.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    for k in ("disposal", "revenue", "pair"):
        print("==", k)
        for p, v in out[k]["periods"].items():
            print("  ", p, {a: b for a, b in v.items() if a in ("n", "win", "avg", "base_win", "base_avg", "sim_win", "sim_avg", "sim_t", "base_t", "long_win", "worst", "t")})
        for v in out[k].get("variants", []) + [dict(label=m["label"], periods=dict(all=m)) for m in out[k].get("markets", [])]:
            print("  ", v["label"], {p: (s.get("n"), s.get("win"), s.get("avg"), s.get("base_win"), s.get("sim_win"), s.get("long_avg")) for p, s in v["periods"].items()})
    return X


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
