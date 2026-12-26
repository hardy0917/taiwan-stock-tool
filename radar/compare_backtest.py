"""常見技術線型的成績：布林、斐波那契、突破、均線、RSI、KD、MACD，各用日K、60分K、5分K 測一次。

python -m radar.compare_backtest <資料夾> → radar/compare_stats.json（進版控，「哪種方法比較準」頁面用）
資料夾要有（不在版控裡，都是還原權息的價格）：
- daily.pkl：dict(D=dict(o,h,l,c,raw_c,v,amt))，index 是 'YYYY-MM-DD'、columns 是股票代號
- k60m.pkl、k5m.pkl：dict(o,h,l,c,v,bad)，index 是每根 K 棒的開始時間；bad=True 是跟日K 對不上、不能用的格子

- 訊號用收完的 K 棒，下一根開盤買；開盤漲幅 9.5% 以上當作買不到；同一根碰到停利和停損算停損；同一檔抱著時不重複買
- 對照組「隨便買」：同一根 K 棒，股票池裡每一檔都買，用一樣的賣法
- 5分K 是當沖：當天最後一根一定賣掉。Yahoo 只給最近 60 天的 5分K，樣本短，只能參考
- 只有事先寫好的 12 種訊號，沒有挑參數，所以不分研究期和驗證期，分段只是看穩不穩
- per_stock：每檔股票各自挑「過去 3 年勝率最高的方法」，下一年還準不準（日K）
- combos 是另外一批回測的結果（2026-12-27）：線型 × 大盤 × 股票類型 × 賣法的大量組合，只在前段資料挑，
  挑完才拿後段資料驗證。這支程式不會重算，重跑時原樣保留
"""
import json
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).with_name("compare_stats.json")
# exit＝停利、停損、最多幾根；loose＝停利放近、停損放遠的賣法，用來說明勝率高不代表賺錢
CONFIG = {
    "day": dict(label="日K", file="daily.pkl", exit=(.10, .10, 20), loose=(.05, .20, 20), cost=.00585, amt=5e7, wave=.15,
                periods=[("2018～2021", "2018-01-01", "2021-12-31"), ("2022～2025/6", "2022-01-01", "2025-06-30"), ("2025/7～2026/12", "2025-07-01", "2026-12-31")]),
    "m60": dict(label="60分K", file="k60m.pkl", exit=(.05, .05, 50), loose=(.03, .10, 50), cost=.00585, amt=1e8, wave=.08,
                periods=[("2024/2～2025/6", "2024-02-01", "2025-06-30"), ("2025/7～2026/12", "2025-07-01", "2026-12-31")]),
    "m5": dict(label="5分K 當沖", file="k5m.pkl", exit=(.02, .02, 60), loose=(.01, .03, 60), cost=.00435, amt=1e8, wave=.03,
               periods=[("2026/10～12", "2026-10-01", "2026-12-31")]),
}


def signals(o, h, l, c, v, wave):
    ma, sd = c.rolling(20).mean(), c.rolling(20).std(ddof=0)
    up, dn, ma60 = ma + 2 * sd, ma - 2 * sd, c.rolling(60).mean()
    width = (up - dn) / ma
    d, wilder = c.diff(), lambda x: x.ewm(alpha=1 / 14, adjust=False).mean()
    rsi = 100 - 100 / (1 + wilder(d.clip(lower=0)) / wilder(-d.clip(upper=0)))
    low9, high9 = l.rolling(9).min(), h.rolling(9).max()
    k = ((c - low9) / (high9 - low9) * 100).ewm(alpha=1 / 3, adjust=False).mean()
    kd = k.ewm(alpha=1 / 3, adjust=False).mean()
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    hist = macd - macd.ewm(span=9, adjust=False).mean()
    # 斐波那契：前 60 根先低後高、漲幅夠大，最近 3 根的低點落在回檔區間，而且這根收紅、站上前一根高點
    h1, l1 = h.shift(1), l.shift(1)
    top, bottom = h1.rolling(60).max(), l1.rolling(60).min()
    rising = l1.rolling(60).apply(np.argmin, raw=True) < h1.rolling(60).apply(np.argmax, raw=True)
    deep = (top - l.rolling(3).min()) / (top - bottom)
    turn = rising & ((top - bottom) / bottom >= wave) & (c > o) & (c > h1)
    fib = lambda a, b: turn & (deep >= a) & (deep < b)
    high20 = h1.rolling(20).max()
    return {
        "布林：跌破下軌後收回": (c.shift(1) < dn.shift(1)) & (c >= dn),
        "布林：壓縮後突破上軌": (width.shift(1) <= width.shift(1).rolling(120).quantile(.2)) & (c > up) & (c.shift(1) <= up.shift(1)),
        "布林：站上中線": (c > ma) & (c.shift(1) <= ma.shift(1)),
        "斐波那契：38%～50% 止跌": fib(.36, .5),
        "斐波那契：50%～62% 止跌": fib(.5, .64),
        "斐波那契：62%～79% 止跌": fib(.64, .81),
        "突破前 20 根高點": c > high20,
        "帶量突破前 20 根高點": (c > high20) & (v >= 2 * v.shift(1).rolling(20).mean()),
        "站上 60 根均線": (c > ma60) & (c.shift(1) <= ma60.shift(1)),
        "RSI 超賣回升": (rsi > 30) & (rsi.shift(1) <= 30),
        "KD 低檔黃金交叉": (k > kd) & (k.shift(1) <= kd.shift(1)) & (k < 30),
        "MACD 翻正": (hist > 0) & (hist.shift(1) <= 0),
    }


def simulate(O, H, L, C, ok, prev, day, plan, cost, intraday):
    """每一根、每一檔都假設下一根開盤買，回傳（扣成本報酬, 抱幾根）。算不出來的是 NaN。"""
    take, stop, most = plan
    T, S = C.shape
    entry = np.full((T, S), np.nan)
    entry[:-1] = O[1:]
    alive = np.isfinite(entry) & (entry < prev * 1.095)
    alive[:-1] &= ok[1:]
    if intraday:
        left = np.zeros(T, int)   # 今天還剩幾根
        for i in range(T - 2, -1, -1):
            left[i] = left[i + 1] + 1 if day[i] == day[i + 1] else 0
        alive &= (left >= 6)[:, None]
    else:
        alive[T - most - 1:] = False
    ret, held = np.full((T, S), np.nan), np.zeros((T, S), int)

    def close(hit, price, k):
        nonlocal alive
        ret[hit], held[hit] = (price / entry - 1)[hit], k
        alive &= ~hit

    for k in range(1, most + 1):
        a, hi, lo, cl = (np.full((T, S), np.nan) for _ in range(4))
        a[:-k], hi[:-k], lo[:-k], cl[:-k] = O[k:], H[k:], L[k:], C[k:]
        s, t = entry * (1 - stop), entry * (1 + take)
        close(alive & (lo <= s), np.where(a < s, a, s), k)
        close(alive & (hi >= t), np.where(a > t, a, t), k)
        last = (left == k)[:, None] | (k == most) if intraday else k == most
        close(alive & last & np.isfinite(cl), cl, k)
    return ret - cost, held


def no_overlap(sig, held):
    out = np.zeros_like(sig)
    for j in range(sig.shape[1]):
        free = -1
        for i in np.flatnonzero(sig[:, j]):
            if i >= free:
                out[i, j], free = True, i + held[i, j]
    return out


def per_stock(events):
    """events：每一筆的 method、code、day、ret、any。拿前 3 年（扣掉 12 月，避免跨年還沒出場）分組，看下一年。"""
    e, out = pd.DataFrame(events), []
    e["year"] = e.day.str[:4].astype(int)
    e["won"] = e.ret > 0
    parts = []
    for y in range(e.year.min() + 3, e.year.max() + 1):
        past = e[(e.year >= y - 3) & (e.year < y) & (e.day < f"{y - 1}-12-01")].groupby(["method", "code"]).won.agg(["size", "mean"])
        past = past[past["size"] >= 5]["mean"].rename("past").reset_index()
        parts.append(e[e.year == y].merge(past, on=["method", "code"]))
    x = pd.concat(parts)
    for a, b in ((0, .3), (.3, .5), (.5, .6), (.6, .7), (.7, .8), (.8, 1.01)):
        g = x[(x.past >= a) & (x.past < b)]
        out.append(dict(low=a, high=min(b, 1), n=int(len(g)), past=round(float(g.past.mean()), 4), win=round(float(g.won.mean()), 4),
                        avg=round(float(g.ret.mean()), 5), any_win=round(float(g.any_win.mean()), 4)))
        print(f"過去 3 年勝率 {a:.0%}～{min(b, 1):.0%} → 下一年 {len(g)} 筆 勝率 {g.won.mean():.1%}（隨便買 {g.any_win.mean():.1%}）平均 {g.ret.mean():+.2%}")
    return out


def run(folder, key):
    cfg, daily = CONFIG[key], pd.read_pickle(folder / "daily.pkl")["D"]
    K = daily if key == "day" else pd.read_pickle(folder / cfg["file"])
    o, h, l, c, v = (K[x].astype("float64") for x in "ohlcv")
    day = np.array(c.index if key == "day" else c.index.strftime("%Y-%m-%d"))
    bad = c.isna() if key == "day" else K["bad"]
    lag = 0 if key == "day" else 1   # 分 K 只能用前一天以前的日K 資料
    amt = daily["amt"].fillna(0).rolling(20).mean().shift(lag).reindex(columns=c.columns)
    raw = daily["raw_c"].ffill().shift(lag).reindex(columns=c.columns)
    pool = ((amt >= cfg["amt"]) & (raw >= 10)).reindex(day).to_numpy()
    ok = ~bad.to_numpy(bool) & c.notna().to_numpy() & o.notna().to_numpy()
    c = c.ffill()   # Yahoo 有些日子缺資料（2025-08-01 整天沒有），不補的話均線會空白好幾個月；缺的格子不能進場
    o, h, l, v = o.fillna(c), h.fillna(c), l.fillna(c), v.fillna(0)
    O, H, L, C = (x.to_numpy() for x in (o, h, l, c))
    prev = C if key == "day" else np.vstack([c.groupby(day).last().shift(1).reindex(day).to_numpy()[1:], np.full((1, C.shape[1]), np.nan)])
    ret, held = simulate(O, H, L, C, ok, prev, day, cfg["exit"], cfg["cost"], key == "m5")
    loose, loose_held = simulate(O, H, L, C, ok, prev, day, cfg["loose"], cfg["cost"], key == "m5")
    valid, valid2 = np.isfinite(ret) & pool, np.isfinite(loose) & pool
    any_avg = np.nanmean(np.where(valid, ret, np.nan), 1)
    any_win = np.nanmean(np.where(valid, ret > 0, np.nan), 1)
    stat = lambda r: dict(n=int(len(r)), win=round(float((r > 0).mean()), 4), avg=round(float(r.mean()), 5))
    rows, events = [], []
    for name, s in signals(o, h, l, c, v, cfg["wave"]).items():
        s = s.fillna(False).to_numpy(bool) & ok
        hit, hit2, periods = no_overlap(s & valid, held), no_overlap(s & valid2, loose_held), []
        if key == "day":
            i, j = np.nonzero(hit & (day >= cfg["periods"][0][1])[:, None])
            events.append(pd.DataFrame(dict(method=name, code=np.array(c.columns)[j], day=day[i], ret=ret[i, j], any_win=any_win[i])))
        for label, a, b in cfg["periods"]:
            span = ((day >= a) & (day <= b))[:, None]
            i, j = np.nonzero(hit & span)
            diff = pd.Series(ret[i, j] - any_avg[i]).groupby(day[i]).mean()
            if key != "m5":   # 用「週」當單位算 t 值，避免同一天很多筆被當成很多次證據
                diff = diff.groupby(pd.PeriodIndex(diff.index, freq="W")).mean()
            periods.append(dict(period=label, **stat(ret[i, j]), any_win=round(float(any_win[i].mean()), 4), any_avg=round(float(any_avg[i].mean()), 5),
                                t=round(float(diff.mean() / diff.std(ddof=1) * len(diff) ** .5), 2), loose=stat(loose[hit2 & span])))
        rows.append(dict(name=name, periods=periods))
        print(f"{cfg['label']} {name}：" + "｜".join(f"{p['period']} {p['n']} 筆 勝率 {p['win']:.0%}（隨便買 {p['any_win']:.0%}）平均 {p['avg']:+.2%}（{p['any_avg']:+.2%}）" for p in periods), flush=True)
    return dict(label=cfg["label"], exit=cfg["exit"], loose=cfg["loose"], cost=cfg["cost"], range=[str(day[(day >= cfg["periods"][0][1])][0]), str(day[-1])], rows=rows,
                **(dict(per_stock=per_stock(pd.concat(events))) if events else {}))


def main():
    if len(sys.argv) != 2:
        raise SystemExit("用法：python -m radar.compare_backtest <資料夾>")
    warnings.filterwarnings("ignore")
    old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    old["common"] = {key: run(Path(sys.argv[1]), key) for key in CONFIG}   # 其他欄位（組合條件的結果）保留
    OUT.write_text(json.dumps(old, ensure_ascii=False, indent=1), encoding="utf-8")
    print("→", OUT)


if __name__ == "__main__":
    main()
