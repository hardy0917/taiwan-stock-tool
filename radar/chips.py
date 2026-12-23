"""籌碼換手與賣壓評估：分點（前期主力有沒有出清、新買盤有沒有接）+ 融資（餘額、估計維持率）。

給 stock.py 的個股頁用；margin_market_stats() 另外做全市場回測。
"""
import json
import math

import numpy as np
import pandas as pd

from .common import DATA_DIR

FIN_RATIO = {"TWSE": 0.6, "TPEx": 0.5}   # 融資成數：上市 6 成、上櫃 5 成（個別調降的股票不在此列）
CALL_LINE = 1.30                           # 維持率低於 130% 會被追繳
WARN_LINE = 1.40
MSTATS_PATH = DATA_DIR / "margin_stats.json"


# ---------------------------------------------------------------- 融資：估計成本與維持率

def margin_frame(con, code, market):
    """每日融資資料 + 估計融資成本、維持率、低於 130% / 140% 的比例。"""
    m = pd.read_sql("SELECT * FROM margin WHERE code=? ORDER BY date", con, params=(code,)).set_index("date")
    if m.empty:
        return None
    q = pd.read_sql("SELECT date, close, volume, amount FROM quotes WHERE code=? ORDER BY date", con, params=(code,)).set_index("date")
    q["vwap"] = (q.amount / q.volume.replace(0, np.nan)).fillna(q.close)
    ratio = FIN_RATIO.get(market, 0.6)
    first = m.index[0]
    prior = q.loc[:first].iloc[-61:-1]
    # 最早那天的餘額成本不知道：用之前 60 天的均價代替（近似）
    init_cost = float(prior.vwap.mean()) if len(prior) else float(q.loc[first, "vwap"])
    cohorts = [[float(m.fin_bal.iloc[0]), init_cost]]   # [張數, 成本]
    rows = []
    for i, (d, r) in enumerate(m.iterrows()):
        if d not in q.index:
            continue
        if i > 0:
            prev = sum(c[0] for c in cohorts)
            reduce_ = r.fin_sell + r.fin_repay
            keep = max(prev - reduce_, 0) / prev if prev > 0 else 0
            for c in cohorts:
                c[0] *= keep                       # 賣出、償還：各批等比例減少
            if r.fin_buy > 0:
                cohorts.append([float(r.fin_buy), float(q.loc[d, "vwap"])])
            tot = sum(c[0] for c in cohorts)
            if tot > 0 and r.fin_bal > 0:          # 對齊官方餘額，避免累積誤差
                s = r.fin_bal / tot
                for c in cohorts:
                    c[0] *= s
            cohorts = [c for c in cohorts if c[0] > 0.01]
        px = float(q.loc[d, "close"])
        tot = sum(c[0] for c in cohorts)
        avg = sum(c[0] * c[1] for c in cohorts) / tot if tot > 0 else np.nan
        mt = lambda cost: px / (cost * ratio)
        below_call = sum(c[0] for c in cohorts if mt(c[1]) < CALL_LINE) / tot if tot > 0 else 0
        below_warn = sum(c[0] for c in cohorts if mt(c[1]) < WARN_LINE) / tot if tot > 0 else 0
        rows.append(dict(date=d, close=px, fin_bal=int(r.fin_bal), fin_buy=int(r.fin_buy), fin_sell=int(r.fin_sell),
                         fin_repay=int(r.fin_repay), fin_limit=int(r.fin_limit), sht_bal=int(r.sht_bal),
                         cost=avg, maint=px / (avg * ratio) if avg == avg else np.nan,
                         below_call=below_call, below_warn=below_warn, vol=float(q.loc[d, "volume"]) / 1000))
    return pd.DataFrame(rows).set_index("date"), ratio


# ---------------------------------------------------------------- 分點：前期主力出清了沒、新買盤有沒有接

def branch_turnover(z, days, vol):
    """z：個股每日前 15 大分點（含 signed、cat）；days：分點資料的交易日；vol：每日成交張數。"""
    if z is None or z.empty or len(days) < 20:
        return None
    early, last10, last5 = days[:-10], days[-10:], days[-5:]
    piv = z.pivot_table(index="branch_id", columns="date", values="signed", aggfunc="sum").reindex(columns=days).fillna(0)
    info = z.drop_duplicates("branch_id", keep="last").set_index("branch_id")[["branch", "cat"]]
    e = piv[early].sum(axis=1)
    r10 = piv[last10].sum(axis=1)
    r5 = piv[last5].sum(axis=1)
    not_dt = info.cat.reindex(piv.index) != "隔日沖"
    holders = e[(e > 0) & not_dt].sort_values(ascending=False).head(10)
    h = holders.index
    h_early, h_r10, h_r5 = float(holders.sum()), float(r10[h].sum()), float(r5[h].sum())
    cleared = max(-h_r10, 0) / h_early if h_early > 0 else None
    newb = r5[(~r5.index.isin(h)) & not_dt.reindex(r5.index).fillna(True) & (r5 > 0)]
    v5 = float(vol.reindex(last5).sum())
    v10 = float(vol.reindex(last10).sum())
    # 每天前 15 大賣超合計（張）：看賣壓有沒有在減少
    sells = (-z[z.signed < 0].groupby("date").signed.sum()).reindex(days).fillna(0)
    s3, s7 = float(sells.iloc[-3:].mean()), float(sells.iloc[-10:-3].mean())
    table = []
    for bid in h:
        table.append(dict(branch=info.branch.get(bid, bid), cat=info.cat.get(bid, ""), early=int(e[bid]),
                          r10=int(r10[bid]), r5=int(r5[bid]),
                          left=int(e[bid] + r10[bid]), cleared=max(-r10[bid], 0) / e[bid] if e[bid] > 0 else None))
    return dict(h_early=h_early, h_r10=h_r10, h_r5=h_r5, cleared=cleared, new5=float(newb.sum()),
                new_n=int(len(newb)), v5=v5, v10=v10, sell3=s3, sell7=s7, holders=table,
                early_from=early[0], early_to=early[-1])


# ---------------------------------------------------------------- 綜合判斷

STAT_KEY = {  # 判讀規則 → 全市場回測的訊號名稱
    "價跌融資沒退": "價跌融資沒退",
    "融資大退場": "融資大退場（20 日 −15% 以上）",
    "融資斷頭壓力": "估計維持率 < 140%",
}


def assess(bt, mf, ratio, px, mstats=None):
    """回傳 (結論, 理由清單)。px：個股價量（含 vol_ratio、new_low、calm）。
    融資規則有全市場回測時，綜合判斷用「實際統計」的方向（5 天超額報酬 ±0.5%），沒有的用一般解讀。"""
    bear, bull = [], []
    if bt:
        v5 = bt["v5"] or 1
        if bt["h_r5"] < 0 and -bt["h_r5"] / v5 >= 0.03 and (bt["cleared"] is None or bt["cleared"] < 0.7):
            bear.append(("前期主力還在賣", f"前期買超前 10 名分點近 5 日淨賣 {int(-bt['h_r5']):,} 張（占 5 日成交 {-bt['h_r5'] / v5 * 100:.1f}%），"
                                         f"近 10 日只出清了前期買超的 {(bt['cleared'] or 0) * 100:.0f}%"))
        if bt["cleared"] is not None and bt["cleared"] >= 0.7:
            bull.append(("前期主力大致出清", f"前期買超前 10 名分點，近 10 日已賣掉前期買超的 {bt['cleared'] * 100:.0f}%，這批賣壓大多已經出來"))
        if bt["new5"] / v5 >= 0.03 and bt["h_r5"] < 0:
            bull.append(("有新買盤在接（換手）", f"前期主力賣的同時，{bt['new_n']} 個新分點（不含隔日沖）近 5 日買超 {int(bt['new5']):,} 張"))
        if bt["sell7"] > 0:
            if bt["sell3"] <= bt["sell7"] * 0.5:
                bull.append(("賣壓遞減", f"前 15 大賣超分點每天合計：最近 3 天平均 {bt['sell3']:,.0f} 張，比之前 7 天的 {bt['sell7']:,.0f} 張少一半以上"))
            elif bt["sell3"] >= bt["sell7"] * 1.2:
                bear.append(("賣壓沒有減少", f"前 15 大賣超分點每天合計：最近 3 天平均 {bt['sell3']:,.0f} 張，比之前 7 天的 {bt['sell7']:,.0f} 張還多"))
    if mf is not None and len(mf) >= 21:
        last = mf.iloc[-1]
        b5, b20 = mf.fin_bal.iloc[-6], mf.fin_bal.iloc[-21]
        c5 = last.fin_bal / b5 - 1 if b5 else 0
        c20 = last.fin_bal / b20 - 1 if b20 else 0
        p5 = last.close / mf.close.iloc[-6] - 1
        if p5 <= -0.05 and c5 > -0.03:
            bear.append(("價跌融資沒退", f"近 5 日股價 {p5 * 100:+.1f}%，融資餘額 {c5 * 100:+.1f}%：散戶融資還沒認賠，後面可能還有斷頭賣壓"))
        if c20 <= -0.15:
            bull.append(("融資大退場", f"融資餘額 20 日 {c20 * 100:+.1f}%，槓桿籌碼已經洗掉一大段"))
        if last.below_warn >= 0.2:
            bear.append(("融資斷頭壓力", f"估計有 {last.below_warn * 100:.0f}% 的融資維持率低於 140%（{last.below_call * 100:.0f}% 低於 130% 追繳線），再跌容易引發斷頭賣壓"))
        elif last.maint == last.maint and last.maint >= 1.6 and last.below_warn < 0.05:
            bull.append(("融資斷頭壓力小", f"估計融資維持率 {last.maint * 100:.0f}%，低於 140% 的不到 5%"))
    if px is not None:
        if px.get("new_low") and (px.get("vol_ratio") or 0) >= 1.5:
            bear.append(("帶量破底", f"收盤跌破前 20 日低點，量是 20 日均量 {px['vol_ratio']:.1f} 倍"))
        if px.get("calm"):
            bull.append(("量縮價穩", "最近 3 天沒有再破低，成交量縮到 20 日均量 7 成以下"))

    reasons = [dict(tone="bear", title=t, text=x) for t, x in bear] + [dict(tone="bull", title=t, text=x) for t, x in bull]
    base = (mstats or {}).get("base") or {}
    for r in reasons:
        key = STAT_KEY.get(r["title"])
        st = (mstats or {}).get("signals", {}).get(key) if key else None
        r["stat"], r["data_tone"] = None, None
        if st and st.get("n", 0) >= 200 and base.get("n"):
            ex = st["r5"] - base["r5"]
            r["stat"] = dict(key=key, n=st["n"], r5=st["r5"], win5=st["win5"], base_r5=base["r5"], base_win5=base["win5"], excess=ex)
            r["data_tone"] = "bull" if ex >= 0.005 else "bear" if ex <= -0.005 else "neutral"
    eff = [r["data_tone"] or r["tone"] for r in reasons]
    nb, nu = eff.count("bear"), eff.count("bull")
    if nb >= 2 and nb > nu:
        verdict = "賣壓未盡"
    elif nu >= 3 and nb <= 1:
        verdict = "換手完成 / 賣壓衰竭"
    elif nu >= 2 and nb >= 1:
        verdict = "換手中"
    elif nb > nu:
        verdict = "偏有賣壓"
    elif nu > nb:
        verdict = "偏賣壓減輕"
    else:
        verdict = "不明顯"
    return verdict, reasons


# ---------------------------------------------------------------- 全市場回測（融資訊號）

def margin_market_stats(con, last_date):
    n_days = con.execute("SELECT COUNT(*) FROM margin_fetched").fetchone()[0]
    if MSTATS_PATH.exists():
        c = json.loads(MSTATS_PATH.read_text(encoding="utf-8"))
        if c.get("date") == last_date and c.get("n_days") == n_days:
            return c
    m = pd.read_sql("SELECT date, code, fin_buy, fin_sell, fin_repay, fin_bal FROM margin", con)
    if m.empty:
        return None
    q = pd.read_sql("SELECT date, code, market, high, close, prev_close, volume, amount FROM quotes WHERE date>=?", con,
                    params=(m.date.min(),))
    W = lambda df, col: df.pivot(index="date", columns="code", values=col).sort_index()
    bal, buy, red = W(m, "fin_bal"), W(m, "fin_buy"), W(m, "fin_sell") + W(m, "fin_repay")
    c, pc, hi = W(q, "close"), W(q, "prev_close"), W(q, "high")
    vwap = (W(q, "amount") / W(q, "volume").replace(0, np.nan)).fillna(c)
    idx = bal.index.intersection(c.index)
    cols = bal.columns.intersection(c.columns)
    bal, buy, red, c, pc, hi, vwap = (x.reindex(index=idx, columns=cols) for x in (bal, buy, red, c, pc, hi, vwap))
    mk = q.drop_duplicates("code").set_index("code").market.reindex(cols)
    ratio = np.where(mk.values == "TPEx", 0.5, 0.6)
    # 平均成本遞推（等比例減少不改變平均成本）
    cost = np.full(len(cols), np.nan)
    costs = np.full(bal.shape, np.nan)
    B, BU, R, V = bal.values, buy.fillna(0).values, red.fillna(0).values, vwap.values
    for t in range(len(idx)):
        if t == 0:
            cost = V[0].copy()
        else:
            cost = np.where(np.isnan(cost), V[t], cost)
            keep = np.clip(B[t - 1] - R[t], 0, None)
            tot = keep + BU[t]
            new = np.where(tot > 0, (keep * cost + BU[t] * np.nan_to_num(V[t])) / np.where(tot > 0, tot, 1), cost)
            cost = np.where(np.isnan(new), cost, new)
        costs[t] = cost
    maint = c.values / (costs * ratio)
    ret = np.log(c / pc)
    cum = ret.fillna(0).cumsum()
    f5 = (np.exp(cum.shift(-5) - cum) - 1).where(c.shift(-5).notna()).values
    liquid = (W(q, "amount").reindex(index=idx, columns=cols).rolling(20, min_periods=15).mean() >= 2e7).values
    c5 = (bal / bal.shift(5) - 1).values
    c20 = (bal / bal.shift(20) - 1).values
    p5 = (np.exp(cum - cum.shift(5)) - 1).values
    dd20 = (c / hi.rolling(20, min_periods=15).max() - 1).values
    warm = np.zeros(bal.shape, bool)
    warm[40:] = True   # 前 40 天成本還在暖機
    valid = liquid & ~np.isnan(f5) & warm & (bal.values > 100)

    def summ(mask):
        mask = mask & valid
        n = int(mask.sum())
        if n < 30:
            return dict(n=n)
        return dict(n=n, r5=float(np.nanmean(f5[mask])), win5=float((f5[mask] > 0).mean()))

    sig = {
        "價跌融資沒退": (p5 <= -0.05) & (c5 > -0.03),
        "融資大退場（20 日 −15% 以上）": c20 <= -0.15,
        "融資大退場 + 跌深（距 20 日高 −15% 以上）": (c20 <= -0.15) & (dd20 <= -0.15),
        "估計維持率 < 140%": maint < 1.4,
        "估計維持率 140–160%": (maint >= 1.4) & (maint < 1.6),
        "估計維持率 ≥ 180%": maint >= 1.8,
    }
    out = dict(date=last_date, n_days=n_days, base=summ(np.ones(bal.shape, bool)), signals={k: summ(v) for k, v in sig.items()},
               period=[str(idx[40]) if len(idx) > 40 else str(idx[0]), str(idx[-1])])
    MSTATS_PATH.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out
