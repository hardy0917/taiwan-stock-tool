"""分析：隔日沖/波段分點分類 → 漲停股特徵 → 隔天紅K/綠K機率（walk-forward 回測）→ 產生報表。"""
import datetime as dt
import json
import math

import numpy as np
import pandas as pd

from .common import DATA_DIR, REPORT_DIR, ROOT, db, limit_up_price
from .fetch_data import BIG_BUY_NTD, FLIP_RATIO

WINDOW = 60            # 近 60 個交易日
MIN_EVENTS = 20        # 至少大買 20 次
MIN_FLIP_RATE = 0.7    # 七成以上隔天賣掉 7 成以上
LEAN_MIN_EVENTS = 8    # 「偏隔日沖」「波段」的最少次數
LEAN_FLIP_RATE = 0.6
SWING_MAX_RATE = 0.3   # 隔天賣掉 7 成的比例 ≤ 3 成 → 波段
MIN_WINDOW_DAYS = 30   # 資料不滿 60 天時，至少 30 天才開始分類（門檻按比例縮小）
MIN_TRAIN = 200
L2 = 300               # 正規化強度：訊號很弱，係數要壓小才不會過度擬合（回測比較 2/50/300 後選 300）
TAX = 0.003
REPORT_DAYS = 20

FEATURES = [
    ("dt_ratio", "隔日沖分點買超占成交"),
    ("pressure", "預估隔天賣壓占成交"),
    ("sw_ratio", "波段分點買超占成交"),
    ("lock", "收盤漲停委買量/成交量"),
    ("one_bar", "開盤就漲停"),
    ("consec", "連續漲停"),
    ("gap_open", "當天開盤漲幅"),
    ("log_amt", "成交金額(log)"),
    ("taiex_pct", "當天大盤漲跌"),
]


# ---------------------------------------------------------------- 讀資料

def load():
    con = db()
    first = con.execute("SELECT MIN(date) FROM zco_fetched").fetchone()[0]
    days = [r[0] for r in con.execute(
        "SELECT date FROM days WHERE is_trading=1 AND date>=? ORDER BY date", (first,))]
    q = pd.read_sql("SELECT * FROM quotes WHERE date>=?", con, params=(first,))
    z = pd.read_sql("SELECT * FROM zco", con)
    fetched = set(map(tuple, con.execute("SELECT date, code FROM zco_fetched").fetchall()))
    # 補查過、但隔天沒有任何進出的 → 淨賣 0
    z0 = {(r[0], r[1], r[2]): 0 for r in con.execute("SELECT code, branch_id, end FROM zco0_fetched")}
    z0.update({(r[0], r[1], r[2]): r[3] for r in con.execute("SELECT code, branch_id, date, net FROM zco0")})
    dinfo = dict(con.execute("SELECT date, taiex_pct FROM days WHERE is_trading=1").fetchall())
    global DISPOSAL
    DISPOSAL = {}
    for code, s, e in con.execute("SELECT code, start, end FROM disposal"):
        DISPOSAL.setdefault(code, []).append((s, e))
    con.close()
    return days, q, z, fetched, z0, dinfo


DISPOSAL = {}
DT_COST = 0.003        # 當沖來回成本估計：當沖證交稅 0.15% + 手續費（依折扣不同）
DT_MAIN = 0.08         # 觀察名單：隔日沖買超占成交 8% 以上（這個門檻是看過資料後挑的）
DT_WATCH = 0.03
DT_MIN_AMT = 1e7       # 隔日沖買超至少 1,000 萬（排除成交極小、比例沒意義的）


def in_disposal(code, d):
    return any(s <= d <= e for s, e in DISPOSAL.get(code, ()))


def next_weekday(d):
    x = dt.date.fromisoformat(d) + dt.timedelta(days=1)
    while x.weekday() >= 5:
        x += dt.timedelta(days=1)
    return x.isoformat()


# ---------------------------------------------------------------- 大買事件 & 隔天結果

def build_events(days, q, z, fetched, z0):
    didx = {d: i for i, d in enumerate(days)}
    qk = q.set_index(["date", "code"])
    lu = q[q.is_limit_up == 1][["date", "code", "close"]]
    zb = z[z.side == "B"].merge(lu, on=["date", "code"])
    zb["amt"] = zb.net * zb.close * 1000
    ev = zb[zb.amt >= BIG_BUY_NTD].copy()
    ev = ev[ev.date.isin(didx)]
    ev["d_idx"] = ev.date.map(didx)

    lists = {}
    for (d, c), g in z.groupby(["date", "code"]):
        sells = g[g.side == "S"]
        lists[(d, c)] = (
            {r.branch_id: (r.side, r.net) for r in g.itertuples()},
            sells.net.min() if len(sells) >= 15 else 0,
        )

    out = []
    for r in ev.itertuples():
        d1 = days[r.d_idx + 1] if r.d_idx + 1 < len(days) else None
        ratio = upper = flip = np.nan
        status = "pending"
        if d1 and (d1, r.code) in fetched:
            status = "known"
            m, s15 = lists.get((d1, r.code), ({}, 0))
            if r.branch_id in m:
                side, n = m[r.branch_id]
                ratio = n / r.net if side == "S" else -n / r.net
            elif (r.code, r.branch_id, d1) in z0:
                ratio = -z0[(r.code, r.branch_id, d1)] / r.net
            else:
                upper = s15 / r.net  # 沒進前 15 大賣超 → 賣出量 < 第 15 名
                if upper >= FLIP_RATIO:
                    status = "unknown"
                elif upper < 0.1:
                    ratio = 0.0  # 頂多賣不到 1 成，視為沒賣
            if not np.isnan(ratio):
                flip = float(ratio >= FLIP_RATIO)
            elif status == "known":
                flip = 0.0
        pnl = np.nan
        if d1 and not np.isnan(ratio) and (d1, r.code) in qk.index:
            nq = qk.loc[(d1, r.code)]
            if nq.volume > 0:
                vwap = nq.amount / nq.volume
                sold = min(max(ratio, 0), 1) * r.net * 1000  # 只算這次買的部位
                pnl = sold * (vwap - r.close) - sold * vwap * TAX
        out.append(dict(date=r.date, d_idx=r.d_idx, d1=d1, code=r.code, branch_id=r.branch_id,
                        broker_id=r.broker_id, branch=r.branch, net=r.net, amt=r.amt,
                        ratio=ratio, upper=upper, flip=flip, status=status, pnl=pnl))
    return pd.DataFrame(out)


# ---------------------------------------------------------------- 分點分類（as-of 某一天，不偷看未來）

def classify_asof(ev, t):
    lo = max(0, t - WINDOW + 1)
    w = t - lo + 1
    if w < MIN_WINDOW_DAYS:
        return None
    scale = w / WINDOW
    min_n = math.ceil(MIN_EVENTS * scale)
    lean_n = max(4, math.ceil(LEAN_MIN_EVENTS * scale))
    win = ev[(ev.d_idx >= lo) & (ev.d_idx <= t)]
    known = win[(win.d_idx < t) & win.flip.notna()]
    g = known.groupby("branch_id")
    st = pd.DataFrame({
        "n_known": g.size(),
        "n_flip": g.flip.sum(),
        "avg_ratio": g.ratio.mean(),
        "pnl": g.pnl.sum(),
        "buy_amt": g.amt.sum(),
    })
    allg = win.groupby("branch_id")
    st = st.reindex(allg.size().index)
    st["n"] = allg.size()
    st["branch"] = allg.branch.last()
    st["broker_id"] = allg.broker_id.last()
    st = st.fillna({"n_known": 0, "n_flip": 0, "pnl": 0, "buy_amt": 0})
    st["rate"] = st.n_flip / st.n_known.replace(0, np.nan)
    st["shrunk"] = (st.n_flip + 0.3 * 5) / (st.n_known + 5)
    cls = np.where((st.n_known >= min_n) & (st.rate >= MIN_FLIP_RATE), "隔日沖",
          np.where((st.n_known >= lean_n) & (st.rate >= LEAN_FLIP_RATE), "偏隔日沖",
          np.where((st.n_known >= lean_n) & (st.rate <= SWING_MAX_RATE), "波段", "")))
    st["cls"] = cls
    st.attrs.update(window=w, min_n=min_n, lean_n=lean_n)
    return st


# ---------------------------------------------------------------- 漲停股特徵 & 隔天結果

def build_samples(days, q, z, ev, dinfo):
    qk = q.set_index(["date", "code"])
    lu_by_day = {d: g for d, g in q[q.is_limit_up == 1].groupby("date")}
    zb = z[(z.side == "B") & (z.net > 0)]
    zb_by = {k: g for k, g in zb.groupby(["date", "code"])}
    rows, asof = [], {}
    for t, d in enumerate(days):
        st = classify_asof(ev, t)
        if st is None:
            continue
        asof[d] = st
        lu = lu_by_day.get(d)
        if lu is None:
            continue
        prev_lu = set(lu_by_day[days[t - 1]].code) if t > 0 and days[t - 1] in lu_by_day else set()
        d1 = days[t + 1] if t + 1 < len(days) else None
        for s in lu.itertuples():
            buyers = zb_by.get((d, s.code))
            if buyers is None or s.amount <= 0:
                continue
            b = buyers.assign(amt=buyers.net * s.close * 1000).join(st[["cls", "shrunk", "n_known", "rate"]], on="branch_id")
            b["cls"] = b.cls.fillna("")
            b["shrunk"] = b.shrunk.fillna(0.3)
            dt_amt = b.loc[b.cls == "隔日沖", "amt"].sum()
            row = dict(
                date=d, t=t, code=s.code, name=s.name, market=s.market, close=s.close,
                pct=s.close / s.prev_close - 1, amount=s.amount,
                dt_amt=dt_amt, dt_ratio=dt_amt / s.amount,
                pressure=(b.amt * b.shrunk).sum() / s.amount,
                sw_ratio=b.loc[b.cls == "波段", "amt"].sum() / s.amount,
                lock=min(s.bid_vol * 1000 / s.volume, 3) if s.volume else 0,
                one_bar=float(s.open == s.limit_price),
                consec=float(s.code in prev_lu),
                gap_open=s.open / s.prev_close - 1 if s.open else 0,
                log_amt=math.log10(s.amount),
                taiex_pct=(dinfo.get(d) or 0) / 100,
                buyers=[dict(branch=r.branch, branch_id=r.branch_id, amt=r.amt, cls=r.cls,
                             rate=None if pd.isna(r.rate) else r.rate,
                             n=0 if pd.isna(r.n_known) else int(r.n_known))
                        for r in b.sort_values("amt", ascending=False).itertuples()
                        if r.cls or r.amt >= BIG_BUY_NTD],
            )
            row["disp1"] = in_disposal(s.code, d1 or next_weekday(d))
            if d1 and (d1, s.code) in qk.index:
                n = qk.loc[(d1, s.code)]
                if n.open and n.close:
                    row.update(open1=n.open, close1=n.close,
                               gap1=n.open / s.close - 1, ret1=n.close / s.close - 1,
                               green=float(n.close < n.open), red=float(n.close > n.open),
                               down=float(n.close < s.close),
                               oc1=n.close / n.open - 1,
                               open_lu1=bool(n.open >= limit_up_price(s.close) - 1e-6))
            rows.append(row)
    return pd.DataFrame(rows), asof


# ---------------------------------------------------------------- 邏輯迴歸（numpy，帶 L2）

def fit_logit(X, y, l2=L2):
    mu, sd = X.mean(0), X.std(0)
    sd[sd == 0] = 1
    Xb = np.c_[np.ones(len(X)), (X - mu) / sd]
    w = np.zeros(Xb.shape[1])
    reg = l2 * np.r_[0, np.ones(Xb.shape[1] - 1)]
    for _ in range(50):
        p = 1 / (1 + np.exp(-Xb @ w))
        g = Xb.T @ (p - y) + reg * w
        H = (Xb * (p * (1 - p))[:, None]).T @ Xb + np.diag(reg)
        step = np.linalg.solve(H, g)
        w -= step
        if np.abs(step).max() < 1e-7:
            break
    return w, mu, sd


def predict(model, X):
    w, mu, sd = model
    return 1 / (1 + np.exp(-(np.c_[np.ones(len(X)), (X - mu) / sd] @ w)))


def auc(y, p):
    y, p = np.asarray(y), np.asarray(p)
    pos, neg = p[y == 1], p[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return float("nan")
    r = pd.Series(np.r_[pos, neg]).rank().values
    return (r[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


def walk_forward(sm):
    feats = [f for f, _ in FEATURES]
    for tgt in ("green", "down"):
        sm[f"p_{tgt}"] = np.nan
        sm[f"base_{tgt}"] = np.nan
    models = {}
    for t in sorted(sm.t.unique()):
        train = sm[(sm.t < t) & sm.green.notna()]
        if len(train) < MIN_TRAIN:
            continue
        idx = sm.t == t
        for tgt in ("green", "down"):
            m = fit_logit(train[feats].values, train[tgt].values)
            sm.loc[idx, f"p_{tgt}"] = predict(m, sm.loc[idx, feats].values)
            sm.loc[idx, f"base_{tgt}"] = train[tgt].mean()
            models[tgt] = m
    return models


def backtest_summary(sm):
    ev = sm[sm.p_green.notna() & sm.green.notna()]
    out = {"n": int(len(ev)), "days": int(ev.date.nunique()),
           "from": ev.date.min() if len(ev) else None, "to": ev.date.max() if len(ev) else None}
    for tgt, label in (("green", "隔天收綠K"), ("down", "隔天收盤下跌")):
        y, p, b = ev[tgt].values, ev[f"p_{tgt}"].values, ev[f"base_{tgt}"].values
        hi = ev[ev[f"p_{tgt}"] >= 0.6]
        lo = ev[ev[f"p_{tgt}"] <= 0.4]
        cal = []
        if len(ev) >= 50:
            bins = pd.qcut(ev[f"p_{tgt}"], 5, duplicates="drop")
            for k, g in ev.groupby(bins, observed=True):
                cal.append(dict(p=float(g[f"p_{tgt}"].mean()), actual=float(g[tgt].mean()), n=int(len(g))))
        out[tgt] = dict(
            label=label, base=float(y.mean()) if len(y) else None,
            auc=float(auc(y, p)) if len(y) else None,
            brier=float(((p - y) ** 2).mean()) if len(y) else None,
            brier_base=float(((b - y) ** 2).mean()) if len(y) else None,
            hi_n=int(len(hi)), hi_rate=float(hi[tgt].mean()) if len(hi) else None,
            lo_n=int(len(lo)), lo_rate=float(lo[tgt].mean()) if len(lo) else None,
            calib=cal)
    return out


def bucket_table(sm):
    s = sm[sm.green.notna()].copy()
    edges = [(-1, 1e-9, "沒有隔日沖分點"), (1e-9, 0.03, "0–3%"), (0.03, 0.08, "3–8%"), (0.08, 9, "8% 以上")]
    out = []
    for lo, hi, label in edges:
        g = s[(s.dt_ratio > lo) & (s.dt_ratio <= hi)] if lo >= 0 else s[s.dt_ratio <= hi]
        if len(g) == 0:
            out.append(dict(label=label, n=0))
            continue
        out.append(dict(label=label, n=int(len(g)), green=float(g.green.mean()), red=float(g.red.mean()),
                        down=float(g.down.mean()), gap1=float(g.gap1.mean()), ret1=float(g.ret1.mean())))
    return out


def daytrade_stats(sm):
    """隔天開盤放空、收盤回補（現股當沖先賣）的回測。開盤就漲停、處置中的不算（實際很難做）。"""
    s = sm[sm.oc1.notna()].copy() if "oc1" in sm else sm.iloc[0:0]
    s["net"] = -s.oc1 - DT_COST
    s["skip"] = np.where(s.open_lu1.fillna(False).astype(bool), "lu", np.where(s.disp1, "disp", ""))
    edges = [(-1, 1e-9, "沒有隔日沖"), (1e-9, 0.03, "0–3%"), (0.03, DT_MAIN, f"3–{DT_MAIN*100:.0f}%"),
             (DT_MAIN, 9, f"{DT_MAIN*100:.0f}% 以上")]
    rows = []
    for lo, hi, label in edges:
        g = s[(s.dt_ratio > lo) & (s.dt_ratio <= hi)] if lo >= 0 else s[s.dt_ratio <= hi]
        t = g[g.skip == ""]
        rows.append(dict(label=label, n=int(len(t)), n_lu=int((g.skip == "lu").sum()), n_disp=int((g.skip == "disp").sum()),
                         gross=fnum(t.net.mean() + DT_COST) if len(t) else None, net=fnum(t.net.mean()),
                         med=fnum(t.net.median()), win=fnum((t.net > 0).mean()) if len(t) else None,
                         p5=fnum(t.net.quantile(0.05)) if len(t) else None, worst=fnum(t.net.min())))
    main = s[(s.dt_ratio >= DT_MAIN) & (s.dt_amt >= DT_MIN_AMT) & (s.skip == "")]
    monthly =[dict(month=m, n=int(len(g)), net=fnum(g.net.mean()), win=fnum((g.net > 0).mean()))
               for m, g in main.groupby(main.date.str[:7])]
    daily = main.groupby("date").net.mean()
    curve = daily.cumsum()
    maxdd = float((curve - curve.cummax()).min()) if len(curve) else None
    return dict(buckets=rows, monthly=monthly, cost=DT_COST, threshold=DT_MAIN, watch=DT_WATCH, min_amt=DT_MIN_AMT,
                main=dict(n=int(len(main)), days=int(len(daily)), net=fnum(main.net.mean()),
                          win=fnum((main.net > 0).mean()) if len(main) else None,
                          day_win=fnum((daily > 0).mean()) if len(daily) else None,
                          worst_day=fnum(daily.min()) if len(daily) else None, maxdd=fnum(maxdd),
                          curve=[dict(date=d, v=fnum(v)) for d, v in curve.items()]))


# ---------------------------------------------------------------- 報表資料

def fnum(x, nd=4):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return None
    return round(float(x), nd)


def clean(o):
    """把 NaN/inf/numpy 型別轉成 JSON 可用的值。"""
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, (np.bool_, bool)):
        return bool(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (float, np.floating)):
        return None if (math.isnan(o) or math.isinf(o)) else float(o)
    return o


def branch_rows(st, cls):
    s = st[st.cls == cls].sort_values(["n_known", "rate"], ascending=False)
    return [dict(branch=r.branch, branch_id=i, n=int(r.n), n_known=int(r.n_known), rate=fnum(r.rate),
                 avg_ratio=fnum(r.avg_ratio), pnl=fnum(r.pnl / 1e4, 0), buy_amt=fnum(r.buy_amt / 1e8, 2))
            for i, r in s.iterrows()]


def build_report(days, q, ev, sm, asof, dinfo, bt, buckets, models, daytrade=None):
    names = dict(zip(q.code, q.name))
    rep_days = [d for d in days if d in asof][-REPORT_DAYS:]
    per = {}
    for d in rep_days:
        t = days.index(d)
        st = asof[d]
        dts = branch_rows(st, "隔日沖")
        dt_ids = {b["branch_id"] for b in dts}
        stocks = []
        for r in sm[sm.date == d].sort_values(["dt_amt", "pressure"], ascending=False).itertuples():
            stocks.append(dict(
                code=r.code, name=r.name, market=r.market, close=r.close, pct=fnum(r.pct),
                amount=fnum(r.amount / 1e8, 2), dt_amt=fnum(r.dt_amt / 1e8, 2), dt_ratio=fnum(r.dt_ratio),
                pressure=fnum(r.pressure), sw_ratio=fnum(r.sw_ratio), lock=fnum(r.lock, 3),
                one_bar=bool(r.one_bar), consec=bool(r.consec),
                p_green=fnum(r.p_green, 3), p_down=fnum(r.p_down, 3),
                gap1=fnum(getattr(r, "gap1", None)), ret1=fnum(getattr(r, "ret1", None)),
                k1=None if pd.isna(getattr(r, "green", np.nan)) else ("G" if r.green else "R" if r.red else "-"),
                buyers=[dict(b, amt=fnum(b["amt"] / 1e8, 2), rate=fnum(b["rate"], 3)) for b in r.buyers],
            ))
        details = []
        prev_d = days[t - 1] if t > 0 else None
        for b in dts:
            bid = b["branch_id"]
            prev = ev[(ev.branch_id == bid) & (ev.date == prev_d)] if prev_d else ev.iloc[0:0]
            today = sm[sm.date == d]
            today_buys = []
            for r in today.itertuples():
                for x in r.buyers:
                    if x["branch_id"] == bid and x["amt"] >= 5_000_000:  # 500 萬以下不列
                        today_buys.append(dict(code=r.code, name=r.name, amt=fnum(x["amt"] / 1e8, 2)))
            prev_rows = []
            for e in prev.sort_values("amt", ascending=False).itertuples():
                qq = q[(q.date == prev_d) & (q.code == e.code)]
                prev_rows.append(dict(code=e.code, name=names.get(e.code, ""), net=int(e.net),
                                      amt=fnum(e.amt / 1e8, 2), ratio=fnum(e.ratio, 3), upper=fnum(e.upper, 3),
                                      pnl=fnum(e.pnl / 1e4, 0),
                                      close=float(qq.close.iloc[0]) if len(qq) else None))
            known = prev[prev.ratio.notna()]
            details.append(dict(
                branch=b["branch"], branch_id=bid, n_known=b["n_known"], rate=b["rate"],
                prev_date=prev_d, prev=prev_rows, prev_amt=fnum(prev.amt.sum() / 1e8, 2),
                prev_ratio=fnum((known.ratio.clip(lower=0) * known.net).sum() / known.net.sum(), 3) if len(known) else None,
                prev_pnl=fnum(prev.pnl.sum() / 1e4, 0) if prev.pnl.notna().any() else None,
                today=sorted(today_buys, key=lambda x: -(x["amt"] or 0)),
                today_amt=fnum(sum(x["amt"] or 0 for x in today_buys), 2)))
        watch = []
        for r in sm[(sm.date == d) & (sm.dt_ratio >= DT_WATCH) & (sm.dt_amt >= DT_MIN_AMT)].sort_values("dt_ratio", ascending=False).itertuples():
            oc1 = getattr(r, "oc1", np.nan)
            lu1 = getattr(r, "open_lu1", None)
            lu1 = None if lu1 is None or pd.isna(lu1) else bool(lu1)
            tradeable = not pd.isna(oc1) and not lu1 and not r.disp1
            watch.append(dict(
                code=r.code, name=r.name, close=r.close, dt_ratio=fnum(r.dt_ratio), dt_amt=fnum(r.dt_amt / 1e8, 2),
                lock=fnum(r.lock, 3), one_bar=bool(r.one_bar), consec=bool(r.consec), disp1=bool(r.disp1),
                main=bool(r.dt_ratio >= DT_MAIN), gap1=fnum(getattr(r, "gap1", None)), oc1=fnum(oc1),
                open_lu1=lu1, net=fnum(-oc1 - DT_COST) if tradeable else None))
        per[d] = dict(
            watch=watch,
            taiex_pct=fnum(dinfo.get(d), 2), window=st.attrs["window"], min_n=st.attrs["min_n"],
            dt_branches=dts, lean_branches=branch_rows(st, "偏隔日沖")[:15],
            swing_branches=branch_rows(st, "波段")[:15],
            stocks=stocks, details=details, has_next=t + 1 < len(days),
            next_date=days[t + 1] if t + 1 < len(days) else None)
    coefs = {}
    for tgt, m in models.items():
        w = m[0]
        coefs[tgt] = [dict(feature=lab, coef=fnum(c, 3)) for (_, lab), c in zip(FEATURES, w[1:])]
    return dict(
        generated_at=dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        last_date=rep_days[-1] if rep_days else None, dates=rep_days[::-1], per=per,
        backtest=bt, buckets=buckets, coefs=coefs, daytrade=daytrade,
        params=dict(window=WINDOW, min_events=MIN_EVENTS, min_flip_rate=MIN_FLIP_RATE,
                    big_buy=BIG_BUY_NTD, flip_ratio=FLIP_RATIO, lean_rate=LEAN_FLIP_RATE,
                    swing_rate=SWING_MAX_RATE, data_from=days[0], data_to=days[-1], n_days=len(days)))


def export_branch_class(asof, days):
    """最新一天的分點分類，給個股分析 (stock.py) 用。"""
    d = [x for x in days if x in asof][-1]
    st = asof[d]
    out = {bid: dict(branch=r.branch, cls=r.cls, n_known=int(r.n_known),
                     rate=None if pd.isna(r.rate) else round(float(r.rate), 3))
           for bid, r in st.iterrows()}
    (DATA_DIR / "branch_class.json").write_text(
        json.dumps(dict(date=d, branches=out), ensure_ascii=False), encoding="utf-8")


def main():
    days, q, z, fetched, z0, dinfo = load()
    print(f"交易日 {len(days)} 天：{days[0]} ~ {days[-1]}")
    ev = build_events(days, q, z, fetched, z0)
    print(f"漲停股大買事件 {len(ev)} 筆（已知隔天結果 {int(ev.flip.notna().sum())} 筆）")
    sm, asof = build_samples(days, q, z, ev, dinfo)
    print(f"漲停股樣本 {len(sm)} 筆")
    models = walk_forward(sm)
    bt = backtest_summary(sm)
    buckets = bucket_table(sm)
    dts = daytrade_stats(sm)
    m = dts["main"]
    print(f"當沖回測（隔日沖 ≥ {DT_MAIN*100:.0f}%）：{m['n']} 筆，扣成本平均 {m['net']}，勝率 {m['win']}，最大回落 {m['maxdd']}")
    data = build_report(days, q, ev, sm, asof, dinfo, bt, buckets, models, dts)
    export_branch_class(asof, days)
    REPORT_DIR.mkdir(exist_ok=True)
    idx = REPORT_DIR / "stocks" / "index.js"
    if not idx.exists():  # 個股分析目錄（stock.py 會更新）
        idx.parent.mkdir(exist_ok=True)
        idx.write_text("window.STOCK_PAGES = {};\n", encoding="utf-8")
    tpl = (ROOT / "report_template.html").read_text(encoding="utf-8")
    blob = json.dumps(clean(data), ensure_ascii=False, allow_nan=False).replace("</", "<\\/")
    html = tpl.replace("/*__DATA__*/null", blob)
    out = REPORT_DIR / "index.html"
    out.write_text(html, encoding="utf-8")
    print(f"回測：{bt['n']} 筆、{bt['days']} 天；綠K AUC={bt['green']['auc']}；下跌 AUC={bt['down']['auc']}")
    print(f"報表：{out}")


if __name__ == "__main__":
    main()
