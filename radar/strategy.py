"""策略選股：籌碼＋技術面組合，回測過才放上來。

用法：python -m radar.strategy   → 用 cache.db 算最新名單，產生 report/strategy.html
回測：python -m radar.strategy_backtest（要先用 radar.history 回補歷史）→ strategy_stats.json

網頁名單和回測共用這支檔案的 signals()／simulate()，兩邊一定是同一套規則。
- 收盤後出訊號，隔天開盤買；開盤就鎖漲停算買不到
- 同一天碰到停利又碰到停損，算停損先到；跌停鎖死賣不掉就順延
- 報酬都扣掉來回 0.6%（手續費 0.1425%×2 ＋ 證交稅 0.3%，沒算券商折扣）
"""
import datetime as dt
import json

import numpy as np
import pandas as pd

from . import methods
from .common import REPORT_DIR, db
from .common import ROOT as TPL_DIR
from .stock import clean

COST = 0.006
MIN_AMT = 3e7     # 20 日均成交額 3,000 萬以上
MIN_PRICE = 10
TRACK_DAYS = 45   # 往回追蹤幾個交易日的訊號
STATS = TPL_DIR.parent / "strategy_stats.json"
COMPARE = TPL_DIR.parent / "compare_stats.json"   # 常見線型的回測，compare_backtest.py 產生

RULES = {
    "trust": dict(name="投信認養股拉回", tp=0.05, sl=0.10, hold=20),
    "disposal": dict(name="處置前強勢股", tp=0.10, sl=None, hold=40),
}
BONUS = [("top10", "投信買超前 10%"), ("tr5", "投信近 5 日也在買"), ("fr20", "外資 20 日也買超"), ("ma60", "站在季線上"), ("amt", "日均成交額 1 億以上")]
MIN_SCORE = 4     # 投信拉回：5 項加分至少要有 4 項
LIVE = ("disposal",)  # 頁面上只列驗收通過的；投信那套沒過，規則留著給回測對照用


def load(con, start="0000"):
    """行情、投信買賣超、處置起訖日、加權指數 → 交易日 × 股票 的表。價格另外做一份還原權息的。"""
    q = pd.read_sql("SELECT date, code, open, high, low, close, prev_close, volume, amount FROM quotes WHERE date>=?", con, params=(start,))
    P = {c: q.pivot(index="date", columns="code", values=c).astype(float) for c in ("open", "high", "low", "close", "prev_close", "volume", "amount")}
    idx, cols, c = P["close"].index, P["close"].columns, P["close"]
    t = pd.read_sql("SELECT date, code, trust_net, foreign_net, total_net FROM inst WHERE date>=?", con, params=(start,)).pivot(index="date", columns="code")
    P["inst_ok"] = pd.Series(idx.isin(t.index), index=idx)
    for name in ("trust", "foreign", "total"):  # 有公布但沒列出 = 沒買賣
        P[name] = t[f"{name}_net"].reindex(index=idx, columns=cols).astype(float).fillna(0).where(P["inst_ok"], np.nan, axis=0)
    P["taiex"] = pd.read_sql("SELECT date, close FROM taiex ORDER BY date", con).set_index("date")["close"]
    P["disposal"] = pd.read_sql("SELECT DISTINCT code, start, end FROM disposal", con)
    lg = np.log((c / P["prev_close"]).where(lambda x: x > 0))
    lg = lg.where(lg.abs() < 0.2)  # 減資、換發等價格重設的日子不算報酬
    P["A"] = np.exp(lg.fillna(0).cumsum()).where(c.notna())
    k = P["A"] / c
    P["O"], P["H"], P["L"] = P["open"] * k, P["high"] * k, P["low"] * k
    P["amt20"] = P["amount"].rolling(20, min_periods=20).mean()
    P["uni"] = (P["amt20"] >= MIN_AMT) & (c >= MIN_PRICE) & P["A"].shift(60).notna()
    return P


def disposal_eve(P):
    """處置開始前的最後一個交易日（公告當天）。資料最後一天：已公告、還沒開始的都算。"""
    idx = P["close"].index
    eve = pd.DataFrame(False, index=idx, columns=P["close"].columns)
    for code, s, _ in P["disposal"].itertuples(index=False):
        before = idx[idx < s]
        if code not in eve.columns or not len(before):
            continue
        if s > idx[-1] and (dt.date.fromisoformat(s) - dt.date.fromisoformat(idx[-1])).days > 5:
            continue
        eve.loc[before[-1], code] = True
    return eve


def signals(P):
    """每個策略一張 True/False 表，外加頁面要顯示的數字。"""
    A, uni = P["A"], P["uni"]
    ma = lambda n: A.rolling(n, min_periods=n).mean()
    ma20, sd = ma(20), A.rolling(20, min_periods=20).std(ddof=0)
    vol = P["volume"] / 1000
    share = lambda who, n: P[who].rolling(n, min_periods=n).sum() / vol.rolling(n).sum()  # n 日買賣超占成交量
    tr20, tr5, fr20 = share("trust", 20), share("trust", 5), share("foreign", 20)
    tx = P["taiex"]
    mkt = (tx > tx.rolling(20).mean()).reindex(A.index)
    F = dict(tr20=tr20, tr5=tr5, fr20=fr20, trank=tr20.where(uni).rank(axis=1, pct=True), high=A / P["H"].rolling(250, min_periods=120).max() - 1,
             ma20=A / ma20 - 1, ma60=A / ma(60) - 1, z=(A - ma20) / sd, r20=A / A.shift(20) - 1, mkt=mkt)
    F["bonus"] = dict(top10=F["trank"] > 0.9, tr5=tr5 > 0, fr20=fr20 > 0, ma60=F["ma60"] > 0, amt=P["amt20"] >= 1e8)
    F["score"] = sum(b.astype(int) for b in F["bonus"].values())
    core = uni & (F["trank"] > 0.8) & (F["high"] > -0.10) & (F["ma20"] < 0)
    F["ready"] = core & (F["score"] >= MIN_SCORE)  # 不看大盤：大盤在月線下時當觀察名單
    F["core"] = core.mul(mkt.fillna(False).astype(bool), axis=0).astype(bool)
    F["eve"] = disposal_eve(P)
    S = dict(trust=F["core"] & (F["score"] >= MIN_SCORE), disposal=uni & F["eve"] & (F["z"] > 2))
    return S, F


def limit_up(P):
    up = P["prev_close"].to_numpy() * 1.1
    t = np.select([up < 10, up < 50, up < 100, up < 500, up < 1000], [0.01, 0.05, 0.1, 0.5, 1], 5)
    return np.floor(up / t + 1e-9) * t


def simulate(P, sig, rule, live=False):
    """每個訊號一列：訊號日、代號、進場日、進場價、出場日、結果、淨報酬、持有天數。
    live=False（回測）：資料尾端還沒抱滿的訊號整批不算，否則只會留下已經停利的，勝率會虛高。
    live=True（追蹤）：還沒出場的也列出來，報酬用最後收盤價估。"""
    O, H, L, C = (P[x].to_numpy() for x in ("O", "H", "L", "A"))
    raw_o, days, codes = P["open"].to_numpy(), P["close"].index, P["close"].columns
    T, tp, sl, hold = len(days), rule["tp"], rule["sl"], rule["hold"]
    t, j = np.nonzero(sig.to_numpy())
    if not live:
        keep = t + hold < T
        t, j = t[keep], j[keep]
    n = len(t)
    nxt = np.minimum(t + 1, T - 1)
    pending = t + 1 >= T
    e = np.where(pending, np.nan, O[nxt, j])
    locked = ~pending & (raw_o[nxt, j] >= limit_up(P)[nxt, j] - 1e-9)
    e[locked] = np.nan
    px, held, last = np.full(n, np.nan), np.zeros(n, int), np.full(n, np.nan)
    why = np.where(pending, "明天開盤", np.where(locked, "開盤漲停，買不到", "持有中")).astype(object)
    for k in range(1, hold + 11):
        d = t + k
        act = (d < T) & np.isnan(px) & ~np.isnan(e)
        a = np.nonzero(act)[0]
        if not len(a):
            break
        a = a[~np.isnan(C[d[a], j[a]])]  # 停牌的那天跳過
        dd, jj, en = d[a], j[a], e[a]
        o, h, l, c = O[dd, jj], H[dd, jj], L[dd, jj], C[dd, jj]
        last[a], held[a] = c, k
        ok = ~((h == l) & (c < C[dd - 1, jj] * 0.92))  # 跌停鎖死賣不掉
        hit_sl = ok & (l <= en * (1 - sl)) if sl is not None and k <= hold else np.zeros(len(a), bool)
        hit_tp = ok & ~hit_sl & (h >= en * (1 + tp)) if tp is not None and k <= hold else np.zeros(len(a), bool)
        end = ok & ~hit_sl & ~hit_tp & (k >= hold)
        for m, val, name in ((hit_sl, lambda m: np.minimum(o[m], en[m] * (1 - sl)), "停損"),
                             (hit_tp, lambda m: np.maximum(o[m], en[m] * (1 + tp)), "停利"), (end, lambda m: c[m], "到期")):
            if m.any():
                px[a[m]], why[a[m]] = val(m), name
    closed = ~np.isnan(px)
    out = pd.DataFrame(dict(date=days[t], code=codes[j], entry_date=np.where(np.isnan(e), None, days[nxt]), entry=np.where(np.isnan(e), np.nan, raw_o[nxt, j]),
                            exit_date=[days[x] if y else None for x, y in zip(np.minimum(t + held, T - 1), closed)], why=why,
                            ret=np.where(closed, px, last) / e - 1 - COST, days=held))
    return out if live else out[closed].reset_index(drop=True)


def random_base(P, rule):
    """對照組：每天在同樣的母體裡隨便買一檔、用同樣的出場方式，每天的平均報酬和勝率。"""
    r = simulate(P, P["uni"], rule)
    g = r.groupby("date").ret
    return pd.DataFrame(dict(avg=g.mean(), win=g.apply(lambda x: (x > 0).mean())))


def picks(P, tables, F, names):
    """最新一天的名單，附上觸發的數字。tables：{名稱: True/False 表}"""
    d = P["close"].index[-1]
    out = {}
    for key, table in tables.items():
        rows = []
        for code in table.columns[table.loc[d]]:
            v = lambda f: F[f].loc[d, code]
            c = P["close"].loc[d, code]
            rows.append(dict(code=code, name=names.get(code, code), close=c, chg=c / P["prev_close"].loc[d, code] - 1, amt=P["amt20"].loc[d, code],
                             trank=v("trank"), tr20=v("tr20"), high=v("high"), ma20=v("ma20"), r20=v("r20"), score=int(v("score")),
                             bonus={k: bool(b.loc[d, code]) for k, b in F["bonus"].items()}))
        out[key] = sorted(rows, key=lambda x: -x["amt"] if key == "disposal" else (-x["score"], -x["trank"]))
    return out


def verdict(r):
    """驗收期成績 → 一句話結論。門檻在驗收前就訂好：平均賺錢、明顯贏過同一天隨便買（t≥2）、勝率 7 成。"""
    if not r or r.get("win") is None:
        return dict(level="none", text="還沒有驗收資料")
    good = r["avg"] > 0 and r["avg"] > r["base_avg"] and (r["t"] or 0) >= 2
    nums = f"沒看過的期間勝率 {r['win']:.0%}（隨便買 {r['base_win']:.0%}），平均每筆 {r['avg']:+.1%}"
    if good and r["win"] >= 0.7:
        more = (f"但同一天漲幅、波動差不多的股票，用一樣的賣法勝率也有 {r['sim_win']:.0%}（平均 {r['sim_avg']:+.1%}），"
                f"所以策略真正多贏的是 {(r['win'] - r['sim_win']) * 100:.0f} 個百分點。") if r.get("sim_win") is not None else ""
        return dict(level="pass", text=f"驗收通過：{nums}。{more}")
    return dict(level="fail", text=f"驗收沒過，不要照著買：{nums}。研究期的高勝率主要來自那段行情。")


def today(data):
    """首頁那一列用的摘要：下個交易日可以買哪些、還有幾筆沒賣。內容跟「明日進場清單」頁一致。"""
    m = data["methods"]
    buy = [r for r in m["disposal"] if r["state"] == "buy"] + data["picks"]["disposal"] + ([r for r in m["revenue"] if not r["holding"]] if m["market"]["ok"] else [])
    hold = [r for rows in (m["track"]["disposal"], data["track"]["disposal"], m["track"]["revenue"], m["track"]["pair"]) for r in rows if r["why"] == "持有中"]
    return dict(date=data["date"], buy=list({r["code"]: r["name"] for r in buy}.values()), hold=len(hold))


def main():
    con = db()
    try:
        first = con.execute("SELECT MIN(date) FROM (SELECT DISTINCT date FROM quotes ORDER BY date DESC LIMIT 330)").fetchone()[0]
        P = load(con, first)
        names = dict(con.execute("SELECT code, name FROM quotes WHERE date=?", (P["close"].index[-1],)).fetchall())
        names = {**dict(con.execute("SELECT code, name FROM industry").fetchall()), **names}
        new = methods.build(con, P, names)
    finally:
        con.close()
    S, F = signals(P)
    days, tx = P["close"].index, P["taiex"]
    ma20 = tx.rolling(20).mean()
    recent = pd.Series(days >= days[-TRACK_DAYS], index=days)
    track = {}
    for key in LIVE:
        rule = RULES[key]
        t = simulate(P, S[key].mul(recent, axis=0).astype(bool), rule, live=True)
        track[key] = [dict(r, name=names.get(r["code"], r["code"])) for r in t.astype(object).where(t.notna(), None).to_dict("records")][::-1]
    stats = json.loads(STATS.read_text(encoding="utf-8")) if STATS.exists() else None
    data = clean(dict(
        generated_at=dt.datetime.now().strftime("%Y-%m-%d %H:%M"), date=days[-1], inst_date=P["inst_ok"][P["inst_ok"]].index.max() if P["inst_ok"].any() else None,
        taiex=dict(close=tx.get(days[-1]), ma20=ma20.get(days[-1])), rules=RULES, bonus=BONUS, min_score=MIN_SCORE, cost=COST, track_days=TRACK_DAYS,
        methods=new, picks=picks(P, {k: S[k] for k in LIVE}, F, names), track=track, stats=stats,
        compare=json.loads(COMPARE.read_text(encoding="utf-8")) if COMPARE.exists() else None,
        verdict={k: verdict(stats["rules"][k].get("holdout")) for k in LIVE} if stats else {}))
    html = (TPL_DIR / "strategy_template.html").read_text(encoding="utf-8")
    blob = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("</", "<\\/")
    (REPORT_DIR / "today.json").write_text(json.dumps(today(data), ensure_ascii=False), encoding="utf-8")
    out = REPORT_DIR / "strategy.html"
    out.write_text(html.replace("/*__DATA__*/null", blob), encoding="utf-8")
    print(f"策略選股 {days[-1]}：" + "、".join(f"{RULES[k]['name']} {len(data['picks'][k])} 檔" for k in LIVE) + f" → {out}")


if __name__ == "__main__":
    main()
