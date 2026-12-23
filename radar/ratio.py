"""任選兩檔的股價比值分析（像看盤軟體的「相似度」畫面）。

給 server.py 的 /api/pair 用：比值、平均比值、偏差率、走勢相似度、處置期間、兩檔的主力 5 日集中度。
ratio_backtest() 給 pairs.py 做全市場回測。
"""
import numpy as np
import pandas as pd

from .fetch_data import trading_days


def _quotes(con, code):
    q = pd.read_sql("SELECT date, close, prev_close, volume FROM quotes WHERE code=? ORDER BY date", con, params=(code,))
    q = q.set_index("date")
    q["lp"] = np.log(q.close / q.prev_close).fillna(0).cumsum()   # 還原權息的 log 股價
    return q


def _disposal(con, code, start, end, today):
    rows = con.execute("SELECT start, end FROM disposal WHERE code=? AND end>=? ORDER BY start", (code, start)).fetchall()
    periods = [dict(start=s, end=e) for s, e in rows if s <= end]
    now = next((p for p in periods if p["start"] <= today <= p["end"]), None)
    future = next((dict(start=s, end=e) for s, e in rows if s > today), None)
    return periods, now, future


def _main5(con, code, days, vol):
    """主力 5 日集中度：前 15 大買超減賣超，近 5 日加總 ÷ 近 5 日成交量。"""
    from . import stock as S
    S.ensure_branch_data(con, code, days)
    z = pd.read_sql("SELECT date, side, net FROM zco WHERE code=? AND date>=?", con, params=(code, days[0]))
    if z.empty:
        return pd.Series(np.nan, index=days)
    z["signed"] = np.where(z.side == "B", z.net, -z.net)
    net = z.groupby("date").signed.sum().reindex(days)
    v = vol.reindex(days) / 1000
    return net.rolling(5, min_periods=5).sum() / v.rolling(5, min_periods=5).sum()


def pair_ratio(con, a, b, window=60):
    days_all = trading_days(con)
    qa, qb = _quotes(con, a), _quotes(con, b)
    days = [d for d in days_all if d in qa.index and d in qb.index][-window:]
    if len(days) < 20:
        raise ValueError("兩檔共同交易的天數太少")
    A, B = qa.loc[days], qb.loc[days]
    raw = (A.close / B.close).values                    # 實際股價比值
    lr = (A.lp - B.lp).values
    # 用還原權息的比值算平均和偏差（除權息不會變成假的跳動），再對齊到今天的實際比值
    adj = np.exp(lr - lr[-1]) * raw[-1]
    avg = float(adj.mean())
    dev = adj / avg - 1
    ra, rb = np.diff(A.lp.values), np.diff(B.lp.values)
    sim_ret = float(np.corrcoef(ra, rb)[0, 1])
    sim_px = float(np.corrcoef(A.lp.values, B.lp.values)[0, 1])
    branch_days = [d for d in days_all if d <= days[-1]][-(window + 4):]
    m5a = _main5(con, a, branch_days, qa.volume).reindex(days)
    m5b = _main5(con, b, branch_days, qb.volume).reindex(days)
    today = days[-1]
    disp = {}
    for code in (a, b):
        periods, now, future = _disposal(con, code, days[0], today, today)
        disp[code] = dict(periods=periods, now=now, future=future)
    return dict(a=a, b=b, days=days, ratio=[round(float(x), 4) for x in adj], raw=[round(float(x), 4) for x in raw],
                avg=avg, cur=float(raw[-1]), dev=[round(float(x), 4) for x in dev], sim_px=sim_px, sim_ret=sim_ret,
                close_a=[float(x) for x in A.close], close_b=[float(x) for x in B.close],
                main5_a=[None if np.isnan(x) else round(float(x), 4) for x in m5a.values],
                main5_b=[None if np.isnan(x) else round(float(x), 4) for x in m5b.values],
                disposal=disp, window=window)


# ---------------------------------------------------------------- 全市場回測

def _roll(x, W):
    c = np.cumsum(np.nan_to_num(x), axis=0)
    out = c.copy()
    out[W:] = c[W:] - c[:-W]
    out[:W - 1] = np.nan
    return out


def _rcorr(X, Y, W):
    sx, sy, sxx, syy, sxy = (_roll(v, W) for v in (X, Y, X * X, Y * Y, X * Y))
    cov = sxy / W - sx * sy / W ** 2
    return cov / np.sqrt(np.clip((sxx / W - (sx / W) ** 2) * (syy / W - (sy / W) ** 2), 1e-18, None))


def ratio_backtest(ret, lp, amt20, min_amt, W=60, n_pairs=40000, seed=0):
    """隨機抽成交量夠的兩檔：走勢相似度（近 60 天股價相關）≥ 0.9 時，比值偏離 60 日平均 ±th 當天進場
    （偏低 → 多 A 空 B，偏高 → 反過來），看之後 h 天比值的變化。每組配對只在「剛穿過門檻」那天算一次。"""
    R, LP = ret.fillna(0).values, lp.values
    LIQ = (amt20 >= min_amt).values
    liq = np.where(LIQ[-200:].mean(axis=0) > 0.5)[0]
    rng = np.random.default_rng(seed)
    a, b = rng.choice(liq, n_pairs), rng.choice(liq, n_pairs)
    keep = a != b
    a, b = a[keep], b[keep]
    acc = {}
    for s in range(0, len(a), 8000):
        A, B = a[s:s + 8000], b[s:s + 8000]
        lr = LP[:, A] - LP[:, B]
        dev = np.exp(lr - pd.DataFrame(lr).rolling(W, min_periods=W).mean().values) - 1
        prev = np.vstack([np.full((1, dev.shape[1]), np.nan), dev[:-1]])
        ok = (_rcorr(np.nan_to_num(LP[:, A]), np.nan_to_num(LP[:, B]), W) >= 0.9) & LIQ[:, A] & LIQ[:, B]
        for th in (0.10, 0.15, 0.20):
            lo = ok & (dev <= -th) & (prev > -th)
            hi = ok & (dev >= th) & (prev < th)
            for h in (5, 10, 20):
                # 實際能做的損益：多 1 元、空 1 元，兩邊各自的漲跌相減（以單邊本金計）
                fwd = lambda X: np.vstack([np.exp(X[h:] - X[:-h]) - 1, np.full((h, X.shape[1]), np.nan)])
                fa, fb = fwd(LP[:, A]), fwd(LP[:, B])
                v = np.concatenate([(fa - fb)[lo], (fb - fa)[hi]])
                v = v[~np.isnan(v)]
                k = (th, h)
                n0, s0, w0 = acc.get(k, (0, 0.0, 0))
                acc[k] = (n0 + len(v), s0 + float(v.sum()), w0 + int((v > 0).sum()))
    return [dict(th=th, h=h, n=n, avg=s / n if n else None, win=w / n if n else None) for (th, h), (n, s, w) in sorted(acc.items())]
