"""選股三方法：處置股做多、營收強勢股做多、處置股一多一空。

網頁名單（live）和回測（methods_backtest.py）共用這支檔案，兩邊一定是同一套規則。
- 收盤後出訊號，隔天開盤買；開盤就接近漲停（+9.5%）算買不到
- 同一天碰到停利又碰到停損，算停損先到；跌停鎖死賣不掉就順延
- 做多扣來回 0.585%（手續費 0.1425%×2 ＋ 證交稅 0.3%）；配對以單邊本金計，一組扣 1%
"""
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np
import pandas as pd

from .common import HOME

COST, PAIR_COST = 0.00585, 0.010
MIN_AMT, MIN_PRICE = 5e7, 10   # 20 日均成交額 5,000 萬以上、股價 10 元以上
LIMIT = 1.095
TRACK_DAYS = 45                # 頁面往回列幾個交易日的訊號
STATS = HOME / "methods_stats.json"

DISPOSAL = dict(day=3, max_gain=0.05, max_vr=1.0, tp=0.10)
REVENUE = dict(yoy=0.20, months=12, near=0.03, keep=20, fut=0.5, tp=0.10, sl=0.15, hold=40)
PAIR = dict(corr_days=60, similar=10, min_amt=1e8)


# ---------------------------------------------------------------- 整理資料

def context(O, H, L, A, close, volume, amount, disposal, taiex, industry, fut, revenue):
    """日期 × 股票的表 → 規則要用的陣列。O/H/L/A 是還原權息的價格，close 是實際收盤價。
    disposal：DataFrame(code, start, end)；fut：外資台指期淨未平倉（日期 → 口數）；revenue：DataFrame(ym, code, rev, last_year)。"""
    days, codes = A.index, A.columns
    Af = A.ffill(limit=5)
    amt20 = amount.fillna(0).rolling(20, min_periods=20).mean()
    uni = (amt20 >= MIN_AMT) & (close >= MIN_PRICE) & A.notna() & A.shift(60).notna() & A.shift(1).notna()
    tx = taiex.reindex(days).ffill()
    f = fut.reindex(days).ffill(limit=3)
    X = SimpleNamespace(
        days=np.array(days), codes=np.array(codes), T=len(days), ci={c: i for i, c in enumerate(codes)},
        o=O.to_numpy(), h=H.to_numpy(), l=L.to_numpy(), a=A.to_numpy(), af=Af.to_numpy(), pc=Af.shift(1).to_numpy(), close=close.to_numpy(),
        amt=amt20.to_numpy(), uni=uni.to_numpy(), vr=(volume / volume.rolling(20).mean()).to_numpy(), r20=(A / Af.shift(20) - 1).to_numpy(),
        lr=np.log(A / Af.shift(1)).to_numpy(), tx=tx.to_numpy(), tx20=tx.rolling(20).mean().to_numpy(), tx60=tx.rolling(60).mean().to_numpy(),
        fut=f.to_numpy(), futrank=f.rolling(60).rank(pct=True).to_numpy(),
        industry=industry.reindex(codes).fillna("?").to_numpy(), disposal=disposal, H=H, A=A)
    X.during = np.zeros((X.T, len(codes)), bool)
    for code, s, e in disposal[["code", "start", "end"]].itertuples(index=False):
        if code in X.ci:
            X.during[X.days.searchsorted(s):X.days.searchsorted(e, side="right"), X.ci[code]] = True
    X.rev = revenue_table(X, revenue)
    return X


def revenue_table(X, revenue):
    """月營收創 12 個月新高、而且年增 20% 以上的股票。每月 10 日前公布，保守從 11 日（含）以後的第一個交易日算起，有效 20 個交易日。"""
    piv = lambda v: revenue.pivot(index="ym", columns="code", values=v).reindex(columns=X.codes).astype(float)
    rv, ly = piv("rev"), piv("last_year")
    yoy = rv / ly.where(ly > 0) - 1
    good = ((rv >= rv.rolling(REVENUE["months"], min_periods=REVENUE["months"]).max()) & (yoy > REVENUE["yoy"])).to_numpy()
    ok, val, month = np.zeros((X.T, len(X.codes)), bool), np.full((X.T, len(X.codes)), np.nan), np.full(X.T, "", object)
    for i, ym in enumerate(rv.index):
        y, m = int(ym[:4]), int(ym[5:])
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        p = X.days.searchsorted(f"{y}-{m:02d}-11")
        ok[p:p + REVENUE["keep"]], val[p:p + REVENUE["keep"]], month[p:p + REVENUE["keep"]] = good[i], yoy.to_numpy()[i], ym
    return SimpleNamespace(ok=ok, yoy=val, month=month)


def year_high(X):
    """收盤離近 250 個交易日最高價多遠（0 = 就在最高點）。"""
    return (X.A / X.H.rolling(250, min_periods=120).max() - 1).to_numpy()


# ---------------------------------------------------------------- 出場

def run_trade(X, b, j, last, tp=None, sl=None):
    """b 那天開盤買，最晚抱到 last 那天收盤（None = 還不知道哪天，只算到資料最後一天）。
    回傳 (淨報酬, 最後一天的位置, 結果)。"""
    en, end = X.o[b, j], X.T - 1 if last is None else min(X.T - 1, last + 5)
    ret, at = np.nan, b
    for t in range(b, end + 1):
        if np.isnan(X.a[t, j]):
            continue  # 停牌
        ret, at = X.a[t, j] / en - 1 - COST, t
        if X.h[t, j] == X.l[t, j] and X.a[t, j] < X.pc[t, j] * 0.92:
            continue  # 跌停鎖死，賣不掉
        if last is None or t <= last:
            if sl and X.l[t, j] <= en * (1 - sl):
                return min(X.o[t, j], en * (1 - sl)) / en - 1 - COST, t, "停損"
            if tp and X.h[t, j] >= en * (1 + tp):
                return max(X.o[t, j], en * (1 + tp)) / en - 1 - COST, t, "停利"
        if last is not None and t >= last:
            return ret, t, "到期"
    return ret, at, "持有中"


def can_buy(X, b, j):
    return not np.isnan(X.o[b, j]) and X.o[b, j] < X.pc[b, j] * LIMIT


# ---------------------------------------------------------------- 方法一：處置股做多

def disposal_events(X):
    """每一次處置一列。b = 第 3 個處置日（進場日）的位置，等於 X.T 代表就是下一個交易日。"""
    out = []
    for code, s, e in X.disposal[["code", "start", "end"]].itertuples(index=False):
        if code not in X.ci:
            continue
        j, p, q = X.ci[code], X.days.searchsorted(s), X.days.searchsorted(e, side="right") - 1
        b = p + DISPOSAL["day"] - 1
        r = SimpleNamespace(code=code, j=j, start=s, end=e, p=p, b=b, last=q if e <= X.days[-1] else None, why=[], gain=None, vr=None)
        if 1 <= p and b <= X.T:
            r.gain, r.vr = X.a[b - 1, j] / X.a[p - 1, j] - 1, X.vr[b - 1, j]
            if not X.uni[b - 1, j]:
                r.why.append("成交額太小" if X.close[b - 1, j] >= MIN_PRICE else "股價低於 10 元或沒有成交")
            if not r.gain < DISPOSAL["max_gain"]:
                r.why.append("處置後已漲超過 5%")
            if not r.vr < DISPOSAL["max_vr"]:
                r.why.append("量沒有縮")
        r.ok = p >= 61 and b <= X.T and not r.why and (r.last is None or r.last > b)
        out.append(r)
    return out


def disposal_trades(X, tp=DISPOSAL["tp"], sl=None, events=None, live=False):
    """符合條件的處置股，一筆一列。live=False 時只算已經結束處置的。"""
    rows = []
    for r in events if events is not None else disposal_events(X):
        if not r.ok or r.b >= X.T or (r.last is None and not live):
            continue
        if not can_buy(X, r.b, r.j):
            if live:
                rows.append(dict(ev=r, code=r.code, j=r.j, b=r.b, at=r.b, ret=np.nan, why="開盤漲停，買不到"))
            continue
        ret, at, why = run_trade(X, r.b, r.j, r.last, tp, sl)
        if why != "持有中" or live:
            rows.append(dict(ev=r, code=r.code, j=r.j, b=r.b, at=at, ret=ret, why=why))
    return rows


# ---------------------------------------------------------------- 方法二：營收強勢股做多

def market_ok(X):
    """大盤在季線上，而且外資台指期淨單在最近 60 天的上半部。"""
    with np.errstate(invalid="ignore"):
        return (X.tx > X.tx60) & (X.futrank > REVENUE["fut"])


def revenue_setup(X, high):
    """個股條件（不看大盤）：營收創新高且年增 20%、離一年高點 3% 內、沒有在處置。"""
    with np.errstate(invalid="ignore"):
        return X.uni & ~X.during & X.rev.ok & (high > -REVENUE["near"])


def revenue_trades(X, setup, gate=None, tp=REVENUE["tp"], sl=REVENUE["sl"], hold=REVENUE["hold"], live=False):
    """同一檔出場以後才會再進場。"""
    gate = market_ok(X) if gate is None else gate
    rows, busy = [], np.zeros(len(X.codes), int)
    for t, j in zip(*np.nonzero(setup & gate[:, None])):
        b = t + 1
        if t < busy[j] or b >= X.T or (not live and b >= X.T - hold - 1) or not can_buy(X, b, j):
            continue
        last = b + hold - 1
        ret, at, why = run_trade(X, b, j, last if last < X.T else None, tp, sl)
        if why == "持有中" and not live:
            continue
        rows.append(dict(code=X.codes[j], j=j, b=b, at=at, ret=ret, why=why))
        busy[j] = X.T if why == "持有中" else at
    return rows


# ---------------------------------------------------------------- 方法三：處置股一多一空

def short_picks(X, b, j, n=3):
    """空方：同產業、最近 60 天走勢最像的 10 檔裡，近 20 天最弱的排前面。回傳 [(j, 相關係數)]。"""
    if b < PAIR["corr_days"] + 1 or X.industry[j] == "?":
        return []
    ok = (X.industry == X.industry[j]) & X.uni[b - 1] & (X.amt[b - 1] >= PAIR["min_amt"]) & ~X.during[b - 1]
    if b < X.T:  # 開盤就跌停空不到
        ok &= ~np.isnan(X.o[b]) & ~(X.o[b] <= X.pc[b] * 0.905)
    J = np.where(ok)[0]
    J = J[J != j]
    if len(J) < 3:
        return []
    W = np.nan_to_num(X.lr[b - PAIR["corr_days"]:b])
    x, Y = W[:, j] - W[:, j].mean(), W[:, J] - W[:, J].mean(0)
    cr = (x @ Y) / np.sqrt((x @ x) * (Y ** 2).sum(0) + 1e-12)
    top = np.argsort(-cr)[:PAIR["similar"]]
    top = top[np.argsort(X.r20[b - 1, J[top]], kind="stable")]
    return [(int(J[k]), float(cr[k])) for k in top[:n]]


def pair_trades(X, rows, live=False):
    """rows：disposal_trades 的結果。多空同時開盤進、處置最後一天收盤一起出，不停利。報酬以單邊本金計。"""
    out = []
    for r in rows:
        ev, b, j = r["ev"], r["b"], r["j"]
        if not can_buy(X, b, j):
            continue
        s = short_picks(X, b, j, 1)
        if not s:
            continue
        q, corr = s[0]
        t = ev.last if ev.last is not None else X.T - 1
        up, dn = X.af[t, j] / X.o[b, j] - 1, X.af[t, q] / X.o[b, q] - 1
        if np.isnan(up - dn):
            continue
        out.append(dict(code=r["code"], short=X.codes[q], j=j, q=q, corr=corr, b=b, at=t, ret=up - dn - PAIR_COST, long=up - COST, short_ret=-dn - (PAIR_COST - COST),
                        why="持有中" if ev.last is None else "到期"))
    return out


# ---------------------------------------------------------------- 網頁資料

def live_context(con, P):
    """P：strategy.load() 讀好的行情。"""
    industry = pd.read_sql("SELECT code, industry FROM industry", con).set_index("code").industry
    fut = pd.read_sql("SELECT date, net FROM fut_inst ORDER BY date", con).set_index("date").net.astype(float)
    revenue = pd.read_sql("SELECT ym, code, rev, last_year FROM revenue", con)
    return context(P["O"], P["H"], P["L"], P["A"], P["close"], P["volume"], P["amount"], P["disposal"], P["taiex"], industry, fut, revenue)


def _yahoo_high(code):
    """Yahoo 的長歷史 → {日期: 收盤離近 250 天最高價多遠}。"""
    import signals  # 主站的股價讀取，會用官方收盤行情補上 Yahoo 還沒更新的日子
    s = signals.load_series(code, "1d", cached=False)
    if not s:
        return {}
    h, c = pd.Series(s["h"]), pd.Series(s["c"])
    d = pd.to_datetime(np.array(s["t"]), unit="s").strftime("%Y-%m-%d")
    return dict(zip(d, c / h.rolling(250, min_periods=120).max() - 1))


def live_high(X, want):
    """資料庫只有約 150 天行情，一年高點要另外查。先用 150 天篩（離 150 天高點都超過 3% 的，離一年高點一定更遠），剩下的才去查。"""
    with np.errstate(invalid="ignore"):
        local = (X.A / X.H.rolling(250, min_periods=20).max() - 1).to_numpy()
        want = want & X.uni & ~X.during & X.rev.ok & (local > -REVENUE["near"])
    out, J = np.full(local.shape, np.nan), np.nonzero(want.any(0))[0]
    failed = []

    def one(j):
        try:
            return j, _yahoo_high(X.codes[j])
        except Exception:
            return j, {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for j, m in pool.map(one, J):
            if not m:
                failed.append(X.codes[j])
            for t in np.nonzero(want[:, j])[0]:
                out[t, j] = m.get(X.days[t], np.nan)
    return out, failed


def build(con, P, names):
    """策略選股頁上半部的資料。"""
    X = live_context(con, P)
    T, day = X.T, lambda t: X.days[t]
    since = T - TRACK_DAYS
    name = lambda c: names.get(c, c)
    margin = {r[0]: r[1:] for r in con.execute("SELECT code, sht_limit, sht_bal, note FROM margin WHERE date=(SELECT MAX(date) FROM margin)")}

    def shortable(code):
        """能不能融券：用最新一天公布的融券限額和註記判斷，實際以券商為準。"""
        m = margin.get(code)
        if not m or not m[0]:
            return "不能融券"
        if "X" in (m[2] or "").upper() or "!" in (m[2] or "") or m[1] >= m[0]:
            return "目前停止融券" if m[1] < m[0] else "融券額滿"
        return "可融券"

    def quote(j, t=T - 1):
        return dict(code=X.codes[j], name=name(X.codes[j]), close=X.close[t, j], chg=X.a[t, j] / X.pc[t, j] - 1, amt=X.amt[t, j])

    def shorts(b, j):
        return [dict(quote(q), corr=c, r20=X.r20[b - 1, q], shortable=shortable(X.codes[q])) for q, c in short_picks(X, b, j)]

    # 處置股：每一檔現在在哪一步
    events = disposal_events(X)
    trades = disposal_trades(X, events=events, live=True)
    held = {(r["code"], r["ev"].start): r for r in trades}
    now = []
    for r in events:
        if r.end <= day(T - 1) or r.p > T:
            continue  # 已經結束；或資料日之後很久才開始
        row = dict(quote(r.j), start=r.start, end=r.end, done=max(T - r.p, 0), gain=r.gain, vr=r.vr)
        t = held.get((r.code, r.start))
        if r.b > T:
            row.update(state="wait")
        elif r.b == T and r.ok:
            row.update(state="buy", shorts=shorts(T, r.j))
        elif t and t["why"] == "持有中":
            en = X.close[t["b"], r.j] * X.o[t["b"], r.j] / X.a[t["b"], r.j]
            row.update(state="hold", entry_date=day(t["b"]), entry=en, target=en * (1 + DISPOSAL["tp"]), ret=t["ret"], shorts=shorts(r.b, r.j))
        elif t:
            row.update(state="sold", why=[t["why"] + (" " + day(t["at"]) if t["why"] == "停利" else "")], ret=None if np.isnan(t["ret"]) else t["ret"])
        else:
            row.update(state="skip", why=r.why or ["條件不符"])
        now.append(row)
    order = dict(buy=0, hold=1, wait=2, sold=3, skip=4)
    now.sort(key=lambda r: (order[r["state"]], -r["amt"] if r["amt"] == r["amt"] else 0))

    # 營收強勢股：大盤兩個條件都過才算訊號，沒過時個股符合的當觀察名單
    gate = market_ok(X)
    want = np.zeros_like(X.uni)
    want[max(since - 1, 0):] = gate[max(since - 1, 0):, None]
    want[T - 1] = True
    high, failed = live_high(X, want)
    setup = revenue_setup(X, high)
    rtrades = revenue_trades(X, setup, gate, live=True)
    busy = {r["code"] for r in rtrades if r["why"] == "持有中"}
    picks = [dict(quote(j), yoy=X.rev.yoy[T - 1, j], high=high[T - 1, j], holding=X.codes[j] in busy) for j in np.nonzero(setup[T - 1])[0]]
    picks.sort(key=lambda r: -r["amt"])

    def track(rows, signal=lambda r: r["b"]):
        out = []
        for r in rows:
            if signal(r) < since:
                continue
            b, j = r["b"], r["j"]
            raw = X.close[b, j] * X.o[b, j] / X.a[b, j]
            row = dict(code=r["code"], name=name(r["code"]), entry_date=day(b), entry=raw, exit_date=day(r["at"]) if r["why"] in ("停利", "停損", "到期") else None,
                       why=r["why"], days=int(r["at"] - b + 1), ret=r["ret"])
            if "short" in r:
                row.update(short=r["short"], short_name=name(r["short"]), long=r["long"], short_ret=r["short_ret"])
            out.append(row)
        return out[::-1]

    trades.sort(key=lambda r: r["b"])
    pairs = pair_trades(X, trades, live=True)
    stats = json.loads(STATS.read_text(encoding="utf-8")) if STATS.exists() else None
    fut_days = pd.read_sql("SELECT MAX(date) d FROM fut_inst", con).d[0]
    return dict(
        date=day(T - 1), rules=dict(disposal=DISPOSAL, revenue=REVENUE, pair=PAIR), track_days=TRACK_DAYS, stats=stats,
        market=dict(close=X.tx[-1], ma60=X.tx60[-1], above=bool(X.tx[-1] > X.tx60[-1]), fut=X.fut[-1], futrank=X.futrank[-1], fut_ok=bool(X.futrank[-1] > REVENUE["fut"]),
                    fut_date=fut_days, ok=bool(gate[-1]), month=X.rev.month[-1]),
        disposal=now, revenue=picks, missing_high=failed,
        track=dict(disposal=track(trades), revenue=track(rtrades), pair=track(pairs)))
