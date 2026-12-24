"""個股分析：價量關係 + 分點籌碼。

用法：
  python -m radar.stock 3665            # 也可以打名稱，例如 貿聯
  python -m radar.stock 3665 2330 --days 60
  python -m radar.stock --auto          # 最新一天被隔日沖分點買進的漲停股（最多 8 檔）
產生 report/stocks/<代號>.html
"""
import argparse
import datetime as dt
import json
import math
import os
import re

from pathlib import Path

import numpy as np
import pandas as pd

from .chips import FIN_RATIO, assess, branch_turnover, margin_frame, margin_market_stats
from .common import DATA_DIR, REPORT_DIR, ROOT, db
from .fetch_data import _run_jobs, fetch_zco_one, log, trading_days

STOCK_DIR = REPORT_DIR / "stocks"
CLASS_PATH = DATA_DIR / "branch_class.json"
PV_CACHE = DATA_DIR / "pv_stats.json"
CHART_DAYS = 120
CATS = ["外資", "隔日沖", "波段", "其他"]
FOREIGN_RE = re.compile(r"^(美商|港商|新加坡商|英商|法商|德商|瑞士商|荷商|日商)|摩根|美林|花旗|麥格理|高盛|瑞銀|野村|匯豐|巴克萊|德意志|法銀|大和國泰")

# 純價量訊號：名稱、偏多/偏空、說明
SIGNALS = {
    "帶量突破": ("bull", "收盤突破前 20 日最高價，量是 20 日均量 1.5 倍以上"),
    "帶量跌破": ("bear", "收盤跌破前 20 日最低價，量是 20 日均量 1.5 倍以上"),
    "價創高量縮": ("bear", "收盤創 20 日新高，但 5 日均量不到 20 日均量的 8 成（量價背離）"),
    "爆量長紅": ("bull", "量是 20 日均量 2 倍以上，收盤比開盤高 4% 以上"),
    "爆量長黑": ("bear", "量是 20 日均量 2 倍以上，收盤比開盤低 4% 以上"),
    "高檔爆量長上影": ("bear", "觸及 20 日新高、爆量，上影線是實體 2 倍以上且超過 3%（賣壓湧現）"),
    "窒息量": ("neutral", "量不到 20 日均量的 4 成（觀望、常是變盤前兆）"),
    "均線多頭排列": ("bull", "5日 > 10日 > 20日 > 60日均線"),
    "均線空頭排列": ("bear", "5日 < 10日 < 20日 < 60日均線"),
    "價漲量增": ("bull", "收漲，量大於前 5 日均量"),
    "價漲量縮": ("neutral", "收漲，量小於前 5 日均量"),
    "價跌量增": ("bear", "收跌，量大於前 5 日均量"),
    "價跌量縮": ("neutral", "收跌，量小於前 5 日均量"),
}
PV_PATTERNS = ["價漲量增", "價漲量縮", "價跌量增", "價跌量縮"]


# ---------------------------------------------------------------- 價量指標（寬表：日期 × 股票，一次算全市場）

def wide(q):
    return {c: q.pivot(index="date", columns="code", values=c).sort_index()
            for c in ("open", "high", "low", "close", "prev_close", "volume", "amount")}


def indicators(W):
    o, h, l, c, pc = W["open"], W["high"], W["low"], W["close"], W["prev_close"]
    v = W["volume"] / 1000
    I = dict(open=o, high=h, low=l, close=c, vol=v, chg=c / pc - 1, amount=W["amount"],
             vwap=W["amount"] / W["volume"].replace(0, np.nan))
    for n in (5, 10, 20, 60):
        I[f"ma{n}"] = c.rolling(n, min_periods=n).mean()
    I["vma5"] = v.rolling(5, min_periods=5).mean()
    I["vma20"] = v.rolling(20, min_periods=20).mean()
    I["vol_ratio"] = v / I["vma20"].shift(1)
    I["vol_vs5"] = v / I["vma5"].shift(1)
    I["hi20"] = h.rolling(20, min_periods=20).max().shift(1)
    I["lo20"] = l.rolling(20, min_periods=20).min().shift(1)
    return I


def signals(I):
    c, o, h = I["close"], I["open"], I["high"]
    body = c - o
    upper = h - np.maximum(o, c)
    ma5, ma10, ma20, ma60 = I["ma5"], I["ma10"], I["ma20"], I["ma60"]
    vr, v5 = I["vol_ratio"], I["vol_vs5"]
    S = {
        "帶量突破": (c > I["hi20"]) & (vr >= 1.5),
        "帶量跌破": (c < I["lo20"]) & (vr >= 1.5),
        "價創高量縮": (c >= I["hi20"]) & (I["vma5"] < I["vma20"] * 0.8),
        "爆量長紅": (vr >= 2) & (c / o - 1 >= 0.04),
        "爆量長黑": (vr >= 2) & (c / o - 1 <= -0.04),
        "高檔爆量長上影": (vr >= 2) & (h >= I["hi20"]) & (upper >= 2 * body.abs()) & (upper / c >= 0.03),
        "窒息量": vr <= 0.4,
        "均線多頭排列": (ma5 > ma10) & (ma10 > ma20) & (ma20 > ma60),
        "均線空頭排列": (ma5 < ma10) & (ma10 < ma20) & (ma20 < ma60),
        "價漲量增": (I["chg"] > 0) & (v5 > 1),
        "價漲量縮": (I["chg"] > 0) & (v5 <= 1),
        "價跌量增": (I["chg"] < 0) & (v5 > 1),
        "價跌量縮": (I["chg"] < 0) & (v5 <= 1),
    }
    return S


def market_stats(con, last_date):
    """全市場回測：每個價量訊號出現後，隔天、5 天後的平均報酬與上漲機率。"""
    if PV_CACHE.exists():
        cached = json.loads(PV_CACHE.read_text(encoding="utf-8"))
        if cached.get("date") == last_date:
            return cached
    log("計算全市場價量訊號統計…")
    q = pd.read_sql("SELECT date, code, open, high, low, close, prev_close, volume, amount FROM quotes", con)
    I = indicators(wide(q))
    S = signals(I)
    c = I["close"]
    # 用官方「昨收」算每日報酬，除權息的跳空不會被當成下跌
    lg = np.log1p(I["chg"])
    cum = lg.fillna(0).cumsum()
    r1 = (np.exp(cum.shift(-1) - cum) - 1).where(c.shift(-1).notna()).values
    r5 = (np.exp(cum.shift(-5) - cum) - 1).where(c.shift(-5).notna()).values
    liquid = (I["amount"].rolling(20, min_periods=20).mean() >= 2e7).values
    valid = liquid & ~np.isnan(r5) & ~np.isnan(I["ma60"].values)

    def summ(mask):
        n = int(mask.sum())
        if n == 0:
            return dict(n=0)
        return dict(n=n, r1=float(np.nanmean(r1[mask])), r5=float(np.nanmean(r5[mask])),
                    win5=float((r5[mask] > 0).mean()))

    out = dict(date=last_date, base=summ(valid),
               signals={k: summ(S[k].values & valid) for k in SIGNALS},
               period=[str(c.index[valid.any(axis=1)][0]), str(c.index[valid.any(axis=1)][-1])])
    PV_CACHE.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


# ---------------------------------------------------------------- 分點籌碼

def load_class():
    if not CLASS_PATH.exists():
        raise SystemExit("找不到分點分類，請先執行 python -m radar.analyze")
    return json.loads(CLASS_PATH.read_text(encoding="utf-8"))["branches"]


def category(bid, name, cmap):
    c = cmap.get(bid, {}).get("cls", "")
    if c in ("隔日沖", "偏隔日沖"):
        return "隔日沖"
    if FOREIGN_RE.search(name):
        return "外資"
    if c == "波段":
        return "波段"
    return "其他"


def ensure_branch_data(con, code, days):
    have = {r[0] for r in con.execute("SELECT date FROM zco_fetched WHERE code=?", (code,))}
    jobs = [(d, code) for d in days if d not in have]
    if jobs:
        log(f"{code} 抓 {len(jobs)} 天分點進出")
        _run_jobs(con, sorted(jobs, reverse=True), fetch_zco_one, f"{code} 分點")


def branch_tables(z, days, vwap, close, cmap, window):
    zw = z[z.date.isin(days[-window:])].copy()
    if zw.empty:
        return [], [], None
    zw["vwap"] = zw.date.map(vwap)
    zw["buy_lots"] = zw.signed.clip(lower=0)
    last5 = set(days[-5:])
    rows = []
    for bid, g in zw.groupby("branch_id"):
        bl = g.buy_lots.sum()
        rows.append(dict(
            branch=g.branch.iloc[-1], branch_id=bid, cat=g.cat.iloc[0],
            cls=cmap.get(bid, {}).get("cls", ""), rate=cmap.get(bid, {}).get("rate"),
            net=int(g.signed.sum()), net5=int(g[g.date.isin(last5)].signed.sum()),
            buy_days=int((g.signed > 0).sum()), sell_days=int((g.signed < 0).sum()),
            cost=float((g.buy_lots * g.vwap).sum() / bl) if bl > 0 else None,
            last=g.date.max()))
    df = pd.DataFrame(rows)
    buyers = df[df.net > 0].sort_values("net", ascending=False).head(10)
    sellers = df[df.net < 0].sort_values("net").head(10)
    main_cost = None
    b = buyers[buyers.cost.notna()]
    if len(b):
        main_cost = float((b.cost * b.net).sum() / b.net.sum())
    for x in (buyers, sellers):
        x["gap"] = [close / c - 1 if c else None for c in x.cost]
    return buyers.to_dict("records"), sellers.to_dict("records"), main_cost


# ---------------------------------------------------------------- 判讀

def fmt_lots(x):
    return f"{'+' if x > 0 else ''}{int(round(x)):,} 張"


def interpret(L, S_last, flows, vol, days, main_cost, close, stats):
    """L: 最新一天的指標；S_last: 最新一天觸發的訊號；flows: 每日分類淨買超(張)。"""
    obs = []

    def add(tone, title, text, stat=None):
        obs.append(dict(tone=tone, title=title, text=text, stat=stat))

    vr = L["vol_ratio"]
    vr_txt = f"量是 20 日均量 {vr:.1f} 倍" if vr == vr else "均量資料不足"
    pv = next((p for p in PV_PATTERNS if S_last.get(p)), None)
    if pv:
        add(SIGNALS[pv][0], f"今天{pv}", f"收盤 {L['close']:,.2f}（{L['chg']*100:+.1f}%），{vr_txt}。", pv)
    for k in ("帶量突破", "帶量跌破", "價創高量縮", "爆量長紅", "爆量長黑", "高檔爆量長上影", "窒息量"):
        if S_last.get(k):
            add(SIGNALS[k][0], k, SIGNALS[k][1] + "。", k)
    if S_last.get("均線多頭排列"):
        add("bull", "均線多頭排列", "5、10、20、60 日均線由上而下排列，趨勢向上。", "均線多頭排列")
    elif S_last.get("均線空頭排列"):
        add("bear", "均線空頭排列", "5、10、20、60 日均線由下而上排列，趨勢向下。", "均線空頭排列")
    elif L["ma20"] == L["ma20"]:
        side = "站上" if close >= L["ma20"] else "跌破"
        add("bull" if side == "站上" else "bear", f"{side}月線",
            f"收盤 {close:,.2f}，20 日均線 {L['ma20']:,.2f}（{(close / L['ma20'] - 1) * 100:+.1f}%）。")

    if flows is None or flows.empty:
        return obs
    f = flows.reindex(days).fillna(0)
    v = vol.reindex(days)
    main = f[CATS].sum(axis=1)
    d1, d5, d20 = days[-1:], days[-5:], days[-20:]
    conc = lambda ds: main.loc[ds].sum() / v.loc[ds].sum() if v.loc[ds].sum() else 0
    c1, c5, c20 = conc(d1), conc(d5), conc(d20)
    p5 = close / L["close5"] - 1 if L.get("close5") else 0

    if c5 >= 0.05:
        add("bull", "近 5 日籌碼集中", f"前 15 大分點買超減賣超，占 5 日成交量 {c5*100:+.1f}%（20 日 {c20*100:+.1f}%）。")
    elif c5 <= -0.05:
        add("bear", "近 5 日籌碼分散", f"前 15 大分點賣超多於買超，占 5 日成交量 {c5*100:+.1f}%（20 日 {c20*100:+.1f}%）。")

    if p5 > 0.03 and c5 < -0.02:
        add("bear", "股價漲、主力賣（籌碼背離）", f"近 5 日股價 {p5*100:+.1f}%，但前 15 大分點淨賣 {fmt_lots(main.loc[d5].sum())}，上漲可能靠散戶追價。")
    elif p5 < -0.03 and c5 > 0.02:
        add("bull", "股價跌、主力買", f"近 5 日股價 {p5*100:+.1f}%，前 15 大分點逢低淨買 {fmt_lots(main.loc[d5].sum())}。")

    fw = f.loc[d5, "外資"].sum() if "外資" in f else 0
    sw = f.loc[d5, "波段"].sum() if "波段" in f else 0
    v5 = v.loc[d5].sum()
    for name, x in (("外資券商", fw), ("波段分點", sw)):
        if v5 and abs(x) / v5 >= 0.03:
            add("bull" if x > 0 else "bear", f"{name}近 5 日{'買超' if x > 0 else '賣超'}",
                f"合計 {fmt_lots(x)}，占 5 日成交 {abs(x) / v5 * 100:.1f}%。")

    dt_today = f.loc[d1, "隔日沖"].sum() if "隔日沖" in f else 0
    v1 = v.loc[d1].sum()
    if v1 and dt_today > 0 and dt_today / v1 >= 0.03:
        add("caution", "今天有隔日沖分點進場", f"隔日沖分點買超 {fmt_lots(dt_today)}，占今天成交 {dt_today / v1 * 100:.1f}%，明天容易開高後出現賣壓。")

    if pv == "價漲量增" and c1 > 0 and (f.loc[d1, ["外資", "波段"]].sum(axis=1).sum() if {"外資", "波段"} <= set(f.columns) else 0) > 0:
        add("bull", "量價籌碼同向", "今天價漲量增，前 15 大分點買超，且外資或波段分點也在買。")
    if pv == "價跌量增" and c1 < 0:
        add("bear", "價跌量增、主力賣超", f"今天前 15 大分點淨賣 {fmt_lots(main.loc[d1].sum())}，有出貨跡象。")
    if pv == "價跌量縮" and c5 > 0:
        add("neutral", "量縮回檔、主力仍買", "今天量縮下跌，但前 15 大分點近 5 日仍是買超，可能是洗盤。")

    if main_cost:
        gap = close / main_cost - 1
        if gap >= 0.1:
            add("caution", "主力獲利 1 成以上", f"近 20 日前 10 大買超分點的估計均價 {main_cost:,.2f}，現價高出 {gap*100:.1f}%，要留意獲利了結。")
        elif gap <= -0.05:
            add("neutral", "主力套牢", f"近 20 日前 10 大買超分點的估計均價 {main_cost:,.2f}，現價低 {abs(gap)*100:.1f}%，上方有解套賣壓。")
    return obs


# ---------------------------------------------------------------- 主流程

def resolve(con, arg):
    last = con.execute("SELECT MAX(date) FROM quotes").fetchone()[0]
    if re.fullmatch(r"\d{4}", arg):
        r = con.execute("SELECT code, name FROM quotes WHERE date=? AND code=?", (last, arg)).fetchone()
    else:
        r = con.execute("SELECT code, name FROM quotes WHERE date=? AND name LIKE ? ORDER BY LENGTH(name) LIMIT 1",
                        (last, f"%{arg}%")).fetchone()
    return r


def analyze_stock(con, code, n_flow_days, cmap, stats):
    days_all = trading_days(con)
    flow_days = days_all[-n_flow_days:]
    ensure_branch_data(con, code, flow_days)

    q = pd.read_sql("SELECT * FROM quotes WHERE code=? ORDER BY date", con, params=(code,))
    name, market = q.name.iloc[-1], q.market.iloc[-1]
    I = indicators(wide(q))
    S = signals(I)
    df = pd.DataFrame({k: v[code] for k, v in I.items()})
    sig = pd.DataFrame({k: v[code] for k, v in S.items()})
    df["close5"] = df.close.shift(5)
    last = df.index[-1]
    L = df.loc[last].to_dict()
    S_last = {k: bool(sig.loc[last, k]) for k in SIGNALS}
    close = L["close"]

    z = pd.read_sql("SELECT * FROM zco WHERE code=? AND date>=?", con, params=(code, flow_days[0]))
    flows = None
    buyers = sellers = []
    main_cost = None
    if not z.empty:
        z["signed"] = np.where(z.side == "B", z.net, -z.net)
        z["cat"] = [category(b, n, cmap) for b, n in zip(z.branch_id, z.branch)]
        flows = z.pivot_table(index="date", columns="cat", values="signed", aggfunc="sum")
        for c in CATS:
            if c not in flows:
                flows[c] = 0.0
        flows = flows[CATS].reindex(flow_days)
        buyers, sellers, main_cost = branch_tables(z, flow_days, df.vwap.to_dict(), close, cmap, 20)

    obs = interpret(L, S_last, flows, df.vol, flow_days, main_cost, close, stats)
    # 純價量訊號：用全市場實際統計決定偏多/偏空（5 天超額報酬 ±0.5%、樣本 ≥ 200）；籌碼規則用一般解讀
    base5 = stats["base"]["r5"]
    for o in obs:
        st = stats["signals"].get(o["stat"]) if o["stat"] else None
        o["data_tone"] = None
        if st and st.get("n", 0) >= 200:
            ex = st["r5"] - base5
            o["excess5"] = ex
            o["data_tone"] = "bull" if ex >= 0.005 else "bear" if ex <= -0.005 else "neutral"
    eff = [o["data_tone"] or o["tone"] for o in obs]
    score = sum(t == "bull" for t in eff) - sum(t in ("bear", "caution") for t in eff)
    verdict = "偏多" if score >= 2 else "偏空" if score <= -2 else "多空互見"

    chip, mf = chip_assessment(con, code, market, z, flow_days, df, L, close, days_all)

    cd = df.index[-CHART_DAYS:]
    fl = flows.reindex(cd) if flows is not None else None
    main_daily = fl[CATS].sum(axis=1, min_count=1) if fl is not None else None

    def ser(s, nd=2):
        return [None if (x is None or (isinstance(x, float) and math.isnan(x))) else round(float(x), nd) for x in s]

    vol = df.vol.loc[cd]
    daily = []
    for d in df.index[-20:][::-1]:
        r = df.loc[d]
        frow = flows.loc[d] if flows is not None and d in flows.index else None
        tot = frow[CATS].sum() if frow is not None and frow.notna().any() else None
        daily.append(dict(
            date=d, close=r.close, chg=r.chg, vol=r.vol, vol_ratio=r.vol_ratio,
            pv=next((p for p in PV_PATTERNS if sig.loc[d, p]), "平盤"),
            tags=[k for k in SIGNALS if k not in PV_PATTERNS and k not in ("均線多頭排列", "均線空頭排列") and sig.loc[d, k]],
            main=tot, conc=tot / r.vol if tot is not None and r.vol else None,
            **{c: (None if frow is None or pd.isna(frow[c]) else float(frow[c])) for c in CATS}))

    return dict(
        code=code, name=name, market=market, date=last,
        generated_at=dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        last=dict(close=close, chg=L["chg"], vol=L["vol"], vol_ratio=L["vol_ratio"],
                  ma20=L["ma20"], ma60=L["ma60"], main_cost=main_cost,
                  pv=next((p for p in PV_PATTERNS if S_last[p]), "平盤"),
                  flow5={c: float(flows.loc[flow_days[-5:], c].sum()) for c in CATS} if flows is not None else None,
                  flow20={c: float(flows.loc[flow_days[-20:], c].sum()) for c in CATS} if flows is not None else None,
                  vol5=float(df.vol.iloc[-5:].sum()), vol20=float(df.vol.iloc[-20:].sum())),
        verdict=verdict, obs=obs,
        chart=dict(dates=list(cd),
                   ohlc=[[o, c, l, h] for o, c, l, h in zip(ser(df.open.loc[cd]), ser(df.close.loc[cd]),
                                                            ser(df.low.loc[cd]), ser(df.high.loc[cd]))],
                   chg=ser(df.chg.loc[cd], 4), vol=ser(vol, 0), vma20=ser(df.vma20.loc[cd], 0),
                   ma5=ser(df.ma5.loc[cd]), ma20=ser(df.ma20.loc[cd]), ma60=ser(df.ma60.loc[cd]),
                   flows={c: ser(fl[c], 0) for c in CATS} if fl is not None else None,
                   main=ser(main_daily, 0) if main_daily is not None else None,
                   fin_bal=ser(mf.fin_bal.reindex(cd), 0) if mf is not None else None,
                   maint=ser(mf.maint.reindex(cd), 3) if mf is not None else None),
        buyers=buyers, sellers=sellers, daily=daily, bottom=load_bottom(code), chip=chip,
        stats=stats, signal_desc={k: dict(tone=v[0], desc=v[1]) for k, v in SIGNALS.items()},
        params=dict(flow_days=n_flow_days, flow_from=flow_days[0], flow_to=flow_days[-1], class_date=None))


def chip_assessment(con, code, market, z, flow_days, df, L, close, days_all):
    """籌碼換手 / 賣壓評估（分點 + 融資）。回傳 (給網頁的資料, 每日融資表)。"""
    try:
        bt = branch_turnover(z if not z.empty else None, flow_days, df.vol)
        res = margin_frame(con, code, market)
        mf, ratio = res if res else (None, FIN_RATIO.get(market, 0.6))
        lo20 = df.lo20.iloc[-1]
        px = dict(vol_ratio=L["vol_ratio"],
                  new_low=bool(lo20 == lo20 and close < lo20),
                  calm=bool(df.low.iloc[-3:].min() >= df.low.iloc[-8:-3].min()
                            and df.vol.iloc[-3:].mean() < 0.7 * df.vma20.iloc[-4]))
        mstats = margin_market_stats(con, days_all[-1])
        verdict, reasons = assess(bt, mf, ratio, px, mstats)
        margin = None
        summary = None
        if mf is not None and len(mf):
            last = mf.iloc[-1]
            pick = lambda n: mf.fin_bal.iloc[-n - 1] if len(mf) > n else np.nan
            summary = dict(date=mf.index[-1], fin_bal=last.fin_bal, chg1=last.fin_bal - pick(1),
                           chg5=last.fin_bal / pick(5) - 1, chg20=last.fin_bal / pick(20) - 1,
                           usage=last.fin_bal / last.fin_limit if last.fin_limit else None,
                           cost=last.cost, maint=last.maint, below_call=last.below_call, below_warn=last.below_warn,
                           sht_bal=last.sht_bal, sht_ratio=last.sht_bal / last.fin_bal if last.fin_bal else None)
            margin = [dict(date=d, close=r.close, fin_bal=r.fin_bal, chg=r.fin_bal - p, buy=r.fin_buy,
                           reduce=r.fin_sell + r.fin_repay, maint=r.maint, below_warn=r.below_warn, sht_bal=r.sht_bal)
                      for (d, r), p in zip(mf.iloc[-15:].iterrows(), mf.fin_bal.shift(1).iloc[-15:])][::-1]
        return dict(verdict=verdict, reasons=reasons, turnover=bt, margin_summary=summary, margin=margin,
                    ratio=ratio, mstats=mstats), mf
    except Exception as e:  # 籌碼評估失敗不影響其他部分
        log(f"{code} 籌碼評估失敗：{e}")
        return dict(error=str(e)), None


def load_bottom(code):
    """抄底模型（bottom.py）對這檔的 5 天後收高機率。"""
    p = DATA_DIR / "bottom_pred.json"
    if not p.exists():
        return None
    b = json.loads(p.read_text(encoding="utf-8"))
    x = b["preds"].get(code)
    return dict(x, base=b["base"], date=b["date"]) if x else None


def clean(o):
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, (np.bool_, bool)):
        return bool(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, (float, np.floating)):
        return None if (math.isnan(o) or math.isinf(o)) else round(float(o), 6)
    return o


def _page_version():
    """個股頁的程式版本：產生頁面的程式或範本改過，版本就不同，舊頁面會被重新產生。"""
    import hashlib
    h = hashlib.md5()
    for p in (Path(__file__), Path(__file__).with_name("chips.py"), ROOT / "stock_template.html"):
        if p.exists():
            h.update(p.read_bytes())
    return h.hexdigest()[:8]


PAGE_VERSION = _page_version()  # 載入時就算好，代表「現在正在跑的」程式，不是磁碟上後來改過的


def page_index():
    idx_path = STOCK_DIR / "index.js"
    if not idx_path.exists():
        return {}
    m = re.search(r"=\s*(\{.*\})", idx_path.read_text(encoding="utf-8"), re.S)
    return json.loads(m.group(1)) if m else {}


def write_page(data):
    STOCK_DIR.mkdir(parents=True, exist_ok=True)
    tpl = (ROOT / "stock_template.html").read_text(encoding="utf-8")
    blob = json.dumps(clean(data), ensure_ascii=False, allow_nan=False).replace("</", "<\\/")
    out = STOCK_DIR / f"{data['code']}.html"
    out.write_text(tpl.replace("/*__DATA__*/null", blob), encoding="utf-8")
    # 目錄：主報表用來決定哪些代號可以點
    idx_path = STOCK_DIR / "index.js"
    pages = {}
    if idx_path.exists():
        m = re.search(r"=\s*(\{.*\})", idx_path.read_text(encoding="utf-8"), re.S)
        if m:
            pages = json.loads(m.group(1))
    pages[data["code"]] = dict(name=data["name"], date=data["date"], v=PAGE_VERSION)
    idx_path.write_text("window.STOCK_PAGES = " + json.dumps(pages, ensure_ascii=False) + ";\n", encoding="utf-8")
    return out


def auto_codes(con, cmap, limit=8):
    last = con.execute("SELECT MAX(date) FROM zco_fetched").fetchone()[0]
    rows = con.execute("""
        SELECT z.code, z.branch_id, z.net * q.close FROM zco z JOIN quotes q USING(date, code)
        WHERE z.date=? AND z.side='B' AND q.is_limit_up=1""", (last,)).fetchall()
    amt = {}
    for code, bid, a in rows:
        if cmap.get(bid, {}).get("cls") == "隔日沖":
            amt[code] = amt.get(code, 0) + a
    return [c for c, _ in sorted(amt.items(), key=lambda x: -x[1])][:limit]


def run(codes=(), days=60, auto=False, open_page=False):
    con = db()
    cmap = load_class()
    todo = []
    for x in codes:
        r = resolve(con, x)
        if not r:
            print(f"找不到 {x}（請確認代號，或先更新行情）")
            continue
        todo.append(r[0])
    if auto:
        todo += [c for c in auto_codes(con, cmap) if c not in todo]
    if not todo:
        print("沒有要分析的股票")
        return
    stats = market_stats(con, trading_days(con)[-1])
    for code in todo:
        data = analyze_stock(con, code, days, cmap, stats)
        out = write_page(data)
        log(f"{code} {data['name']}：{data['verdict']} → {out}")
        if open_page:
            os.startfile(out)
    con.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="*")
    ap.add_argument("--days", type=int, default=60, help="分點資料天數（預設 60）")
    ap.add_argument("--auto", action="store_true", help="最新一天隔日沖買進的漲停股")
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    run(a.codes, a.days, a.auto, not a.no_open)


if __name__ == "__main__":
    main()
