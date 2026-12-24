"""抄底雷達：大盤歷史相似行情 + 個股「5 天後收高」機率（walk-forward 回測）。

用法：python -m radar.bottom   → 產生 report/bottom.html 和 data/bottom_pred.json
"""
import datetime as dt
import json
import math

import numpy as np
import pandas as pd

from .analyze import auc, fit_logit, predict
from .common import DATA_DIR, REPORT_DIR, ROOT, db
from .stock import clean, indicators, wide

HORIZON = 5
CAND_DD = -0.10        # 抄底候選：距 20 日高點跌 10% 以上
CAND_RET5 = -0.08      # 或 5 天跌 8% 以上
MIN_AMT = 2e7          # 20 日均成交額 2,000 萬以上
REFIT_EVERY = 5
PRED_PATH = DATA_DIR / "bottom_pred.json"

FEATURES = [
    ("ret1", "今天漲跌"),
    ("ret5", "5 日漲跌"),
    ("ret20", "20 日漲跌"),
    ("dd20", "距 20 日高點"),
    ("dist60", "距季線"),
    ("lvr", "量比(log)"),
    ("lower", "下影線"),
    ("pos", "收在當天高低區間的位置"),
    ("streak", "連跌天數"),
    ("limit_down", "跌停"),
    ("mkt_ret5", "大盤 5 日漲跌"),
    ("mkt_dd20", "大盤距 20 日高點"),
]


# ---------------------------------------------------------------- 大盤：歷史相似行情

def market_analogs(con, k=60, gap=10):
    t = pd.read_sql("SELECT * FROM taiex ORDER BY date", con).set_index("date")
    c, h, l = t.close, t.high, t.low
    f = pd.DataFrame(index=t.index)
    f["ret5"] = c / c.shift(5) - 1
    f["dd20"] = c / h.rolling(20).max() - 1
    f["dist60"] = c / c.rolling(60).mean() - 1
    f["f5"] = c.shift(-5) / c - 1
    f["f20"] = c.shift(-20) / c - 1
    f["mae5"] = l[::-1].rolling(5).min()[::-1].shift(-1) / c - 1  # 之後 5 天最低點
    f = f.dropna(subset=["ret5", "dd20", "dist60"])
    today = f.iloc[-1]
    hist = f.iloc[:-20].dropna(subset=["f20"])
    X = hist[["ret5", "dd20", "dist60"]]
    sd = X.std()
    dist = (((X - today[["ret5", "dd20", "dist60"]]) / sd) ** 2).sum(axis=1) ** 0.5
    near = hist.assign(dist=dist).sort_values("dist").head(k)
    # 同一段行情只留最相似的一天
    pos = {d: i for i, d in enumerate(f.index)}
    eps = []
    for d, r in near.iterrows():
        if all(abs(pos[d] - pos[e["date"]]) > gap for e in eps):
            eps.append(dict(date=d, ret5=r.ret5, dd20=r.dd20, dist60=r.dist60, f5=r.f5, f20=r.f20, mae5=r.mae5, dist=r.dist))
    e = pd.DataFrame(eps)
    base = hist
    return dict(
        date=f.index[-1], close=float(c.iloc[-1]),
        today=dict(ret5=today.ret5, dd20=today.dd20, dist60=today.dist60),
        n=len(e), since=f.index[0],
        up5=float((e.f5 > 0).mean()), up20=float((e.f20 > 0).mean()),
        f5=float(e.f5.mean()), f20=float(e.f20.mean()), med5=float(e.f5.median()), med20=float(e.f20.median()),
        mae5=float(e.mae5.median()), worst_mae5=float(e.mae5.min()),
        base_up5=float((base.f5 > 0).mean()), base_up20=float((base.f20 > 0).mean()),
        base_f5=float(base.f5.mean()), base_f20=float(base.f20.mean()),
        episodes=sorted(eps, key=lambda x: x["date"], reverse=True))


# ---------------------------------------------------------------- 個股：特徵

def stock_features(con):
    q = pd.read_sql("SELECT date, code, open, high, low, close, prev_close, volume, amount FROM quotes", con)
    names = dict(pd.read_sql("SELECT code, name FROM quotes WHERE date=(SELECT MAX(date) FROM quotes)", con).values)
    W = wide(q)
    I = indicators(W)
    c, o, h, l, chg = I["close"], I["open"], I["high"], I["low"], I["chg"]
    cum = np.log1p(chg).fillna(0).cumsum()
    pc = c / (1 + chg)
    F = {
        "ret1": chg,
        "ret5": np.exp(cum - cum.shift(5)) - 1,
        "ret20": np.exp(cum - cum.shift(20)) - 1,
        "dd20": c / h.rolling(20, min_periods=20).max() - 1,
        "dist60": c / I["ma60"] - 1,
        "lvr": np.log(I["vol_ratio"].clip(0.05, 20)),
        "lower": (np.minimum(o, c) - l) / pc,
        "pos": ((c - l) / (h - l)).where(h > l, 0.5),
        "limit_down": (chg <= -0.094).astype(float).where(chg.notna()),
    }
    down = (chg < 0).values
    st = np.zeros(down.shape)
    for i in range(1, len(st)):
        st[i] = np.where(down[i], st[i - 1] + 1, 0)
    F["streak"] = pd.DataFrame(np.minimum(st, 10), index=c.index, columns=c.columns).where(chg.notna())

    tx = pd.read_sql("SELECT date, high, close FROM taiex ORDER BY date", con).set_index("date")
    mret5 = (tx.close / tx.close.shift(5) - 1).reindex(c.index)
    mdd20 = (tx.close / tx.high.rolling(20).max() - 1).reindex(c.index)
    F["mkt_ret5"] = pd.DataFrame(np.repeat(mret5.values[:, None], c.shape[1], 1), index=c.index, columns=c.columns)
    F["mkt_dd20"] = pd.DataFrame(np.repeat(mdd20.values[:, None], c.shape[1], 1), index=c.index, columns=c.columns)

    f5 = (np.exp(cum.shift(-HORIZON) - cum) - 1).where(c.shift(-HORIZON).notna())
    liquid = I["amount"].rolling(20, min_periods=20).mean() >= MIN_AMT

    D, C = c.shape
    long = pd.DataFrame({k: v.reindex(index=c.index, columns=c.columns).values.ravel() for k, v in F.items()})
    long["t"] = np.repeat(np.arange(D), C)
    long["date"] = np.repeat(c.index.values, C)
    long["code"] = np.tile(c.columns.values, D)
    long["close"] = c.values.ravel()
    long["f5"] = f5.values.ravel()
    long["liquid"] = liquid.values.ravel()
    feats = [f for f, _ in FEATURES]
    long = long[long.liquid & np.isfinite(long[feats]).all(axis=1)].copy()
    long["y"] = (long.f5 > 0).astype(float).where(long.f5.notna())
    long["cand"] = (long.dd20 <= CAND_DD) | (long.ret5 <= CAND_RET5)
    long["name"] = long.code.map(names)
    return long, D


def walk_forward(long, D):
    feats = [f for f, _ in FEATURES]
    long["p"] = np.nan
    long["base"] = np.nan
    t_first = int(long.t.min())
    start = t_first + 20
    model = None
    for t0 in range(start, D, REFIT_EVERY):
        train = long[(long.t <= t0 - HORIZON) & long.y.notna()]
        if len(train) < 5000:
            continue
        model = fit_logit(train[feats].values, train.y.values, l2=50)
        idx = (long.t >= t0) & (long.t < t0 + REFIT_EVERY)
        long.loc[idx, "p"] = predict(model, long.loc[idx, feats].values)
        long.loc[idx, "base"] = train.y.mean()
    # 今天：用所有已知結果重新訓練
    T = D - 1
    train = long[(long.t <= T - HORIZON) & long.y.notna()]
    final = fit_logit(train[feats].values, train.y.values, l2=50)
    today = long[long.t == T].copy()
    today["p"] = predict(final, today[feats].values)
    return final, today, train.y.mean()


def evaluate(long):
    ev = long[long.p.notna() & long.y.notna()]
    out = {}
    for key, sub in (("all", ev), ("cand", ev[ev.cand])):
        if len(sub) < 100:
            out[key] = dict(n=int(len(sub)))
            continue
        day_auc = [auc(g.y, g.p) for _, g in sub.groupby("t") if g.y.nunique() == 2 and len(g) >= 20]
        cal = []
        for _, g in sub.groupby(pd.qcut(sub.p, 5, duplicates="drop"), observed=True):
            cal.append(dict(p=float(g.p.mean()), actual=float(g.y.mean()), ret=float(g.f5.mean()), n=int(len(g))))
        out[key] = dict(
            n=int(len(sub)), days=int(sub.t.nunique()), base=float(sub.y.mean()), ret=float(sub.f5.mean()),
            auc=float(auc(sub.y, sub.p)), day_auc=float(np.nanmean(day_auc)) if day_auc else None,
            brier=float(((sub.p - sub.y) ** 2).mean()), brier_base=float(((sub.base - sub.y) ** 2).mean()),
            calib=cal, from_=str(sub.date.min()), to=str(sub.date.max()))
    # 每天的平均預測 vs 實際（看大盤時機）
    daily = ev.groupby("date").agg(p=("p", "mean"), y=("y", "mean")).reset_index()
    out["daily"] = [dict(date=str(r.date), p=float(r.p), y=float(r.y)) for r in daily.itertuples()]
    return out


DD_BINS = [(-9, -0.3, "跌 30% 以上"), (-0.3, -0.2, "跌 20–30%"), (-0.2, -0.15, "跌 15–20%"),
           (-0.15, -0.1, "跌 10–15%"), (-0.1, -0.05, "跌 5–10%"), (-0.05, 1, "跌不到 5%")]


def dd_bucket(x):
    for lo, hi, lab in DD_BINS:
        if lo < x <= hi:
            return lab
    return DD_BINS[-1][2]


def bucket_stats(long):
    """依「距 20 日高點跌幅」分組：5 天後收高的實際比例。"""
    k = long[long.y.notna()].assign(b=lambda d: d.dd20.map(dd_bucket))
    out = []
    for _, _, lab in DD_BINS:
        g = k[k.b == lab]
        out.append(dict(label=lab, n=int(len(g)), days=int(g.t.nunique()),
                        up=float(g.y.mean()) if len(g) else None, ret=float(g.f5.mean()) if len(g) else None,
                        med=float(g.f5.median()) if len(g) else None))
    return out


def main():
    con = db()
    n_tx = con.execute("SELECT COUNT(*) FROM taiex").fetchone()[0]
    if n_tx < 300:
        raise SystemExit("加權指數歷史資料不足，請先執行 python -m radar.fetch_data")
    mk = market_analogs(con)
    print(f"大盤：{mk['date']} 距 20 日高 {mk['today']['dd20']*100:.1f}%，相似 {mk['n']} 段，5 天後上漲 {mk['up5']*100:.0f}%、20 天後 {mk['up20']*100:.0f}%")
    long, D = stock_features(con)
    model, today, base_today = walk_forward(long, D)
    ev = evaluate(long)
    a, cnd = ev["all"], ev["cand"]
    print(f"個股：回測 {a['n']} 筆，AUC {a['auc']:.3f}（同一天內排序 {a['day_auc']:.3f}），候選股 AUC {cnd.get('auc', float('nan')):.3f}")
    w = model[0]
    coefs = [dict(feature=lab, coef=float(cf)) for (_, lab), cf in zip(FEATURES, w[1:])]
    # 模型只有在回測證明有用時才拿來用：同一天內排序 AUC ≥ 0.55 且 Brier 比平均好
    model_ok = bool(a.get("day_auc") and a["day_auc"] >= 0.55 and a["brier"] < a["brier_base"])
    buckets = bucket_stats(long)
    bmap = {b["label"]: b for b in buckets}
    today = today.sort_values("dd20")
    rows = []
    for r in today.itertuples():
        b = bmap[dd_bucket(r.dd20)]
        rows.append(dict(code=r.code, name=r.name, close=r.close, ret1=r.ret1, ret5=r.ret5, ret20=r.ret20, dd20=r.dd20,
                         dist60=r.dist60, lvr=math.exp(r.lvr), streak=int(r.streak), limit_down=bool(r.limit_down),
                         bucket=b["label"], p=b["up"], n=b["n"], p_model=r.p if model_ok else None, cand=bool(r.cand)))
    date = str(today.date.iloc[0])
    PRED_PATH.write_text(json.dumps(clean(dict(date=date, base=base_today, preds={
        r["code"]: dict(p=r["p_model"] if model_ok else r["p"], bucket=r["bucket"], n=r["n"], cand=r["cand"], dd20=r["dd20"])
        for r in rows})), ensure_ascii=False), encoding="utf-8")
    data = clean(dict(generated_at=dt.datetime.now().strftime("%Y-%m-%d %H:%M"), date=date, market=mk,
                      base_today=base_today, eval=ev, coefs=coefs, stocks=rows, buckets=buckets, model_ok=model_ok,
                      params=dict(horizon=HORIZON, cand_dd=CAND_DD, cand_ret5=CAND_RET5, min_amt=MIN_AMT)))
    tpl = (ROOT / "bottom_template.html").read_text(encoding="utf-8")
    blob = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("</", "<\\/")
    out = REPORT_DIR / "bottom.html"
    out.write_text(tpl.replace("/*__DATA__*/null", blob), encoding="utf-8")
    print(f"報表：{out}")


if __name__ == "__main__":
    main()
