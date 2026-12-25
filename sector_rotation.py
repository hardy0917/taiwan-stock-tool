"""
產業資金輪動：每個產業每天的「法人買賣超金額、股價漲跌、成交值」，給動態泡泡圖用。

資料來自籌碼雷達的本機資料庫（radar/data/cache.db，用過「籌碼雷達 → 更新資料」就會有），
這裡只用標準函式庫的 sqlite3 唯讀打開；還沒有資料庫時回傳空的，網頁會改用原本的熱力圖。

- 法人買賣超金額＝（外資＋投信＋自營商）買賣超張數 × 當天收盤價，近 5 個交易日加總
- 股價漲跌＝產業內每檔股票的當日漲跌幅用成交值加權，再把 5 天連乘起來
"""
import sqlite3
import threading
from collections import defaultdict

from app_core import BASE_DIR, cached_call

RADAR_DB = BASE_DIR / "radar" / "data" / "cache.db"
WINDOW = 5
FRAMES = 40
MIN_STOCKS = 4


def _compute():
    if not RADAR_DB.exists():
        return {"dates": [], "sectors": []}
    con = sqlite3.connect(f"file:{RADAR_DB.as_posix()}?mode=ro", uri=True, timeout=10)
    try:
        days = [r[0] for r in con.execute(
            "select date from inst group by date having count(*) > 300 order by date desc limit ?", (FRAMES + WINDOW - 1,))][::-1]
        if len(days) < WINDOW + 1:
            return {"dates": [], "sectors": []}
        rows = con.execute("""
            select q.date, i.industry, q.code, i.name, q.close, q.prev_close, q.amount, coalesce(n.total_net, 0)
            from quotes q join industry i on i.code = q.code left join inst n on n.date = q.date and n.code = q.code
            where q.date >= ? and q.close > 0 and q.prev_close > 0 and q.amount > 0""", (days[0],)).fetchall()
    finally:
        con.close()
    pos = {d: k for k, d in enumerate(days)}
    n = len(days)
    net, amt, wsum = (defaultdict(lambda: [0.0] * n) for _ in range(3))
    stock_net, stocks, names = defaultdict(lambda: defaultdict(float)), defaultdict(set), {}
    for date, ind, code, name, close, prev, amount, tn in rows:
        k = pos.get(date)
        if k is None:
            continue
        net[ind][k] += tn * close / 1e5  # 張 × 1000 股 × 價格 ÷ 1 億
        amt[ind][k] += amount / 1e8
        wsum[ind][k] += max(-0.11, min(0.11, close / prev - 1)) * amount / 1e8  # 除權息、減資當天的假跳空不要算進來
        stocks[ind].add(code)
        if k >= n - WINDOW:
            stock_net[ind][code] += tn * close / 1e5
            names[code] = name
    total = [sum(a[k] for a in amt.values()) or 1 for k in range(n)]
    out = []
    for ind, a in amt.items():
        if len(stocks[ind]) < MIN_STOCKS:
            continue
        day_ret = [wsum[ind][k] / a[k] if a[k] else 0.0 for k in range(n)]
        frames = []
        for k in range(WINDOW - 1, n):
            r = 1.0
            for x in day_ret[k - WINDOW + 1:k + 1]:
                r *= 1 + x
            frames.append([round(sum(net[ind][k - WINDOW + 1:k + 1]), 2), round((r - 1) * 100, 2),
                           round(sum(a[k - WINDOW + 1:k + 1]) / WINDOW, 1), round(a[k] / total[k] * 100, 2)])
        ranked = sorted(stock_net[ind].items(), key=lambda x: -x[1])
        pick = lambda xs: [{"code": c, "name": names[c], "net": round(v, 1)} for c, v in xs]
        out.append({"name": ind, "n": len(stocks[ind]), "frames": frames,
                    "buy": pick([x for x in ranked[:3] if x[1] > 0]), "sell": pick([x for x in ranked[::-1][:3] if x[1] < 0])})
    out.sort(key=lambda s: -s["frames"][-1][2])
    return {"dates": days[WINDOW - 1:], "window": WINDOW, "sectors": out}


_cache, _lock = {}, threading.Lock()


def get_rotation():
    # 資料庫有更新（檔案時間變了）就重算，平常直接回傳上次的結果
    mtime = RADAR_DB.stat().st_mtime if RADAR_DB.exists() else 0
    return cached_call(_cache, _lock, "rotation", 600 if mtime else 60, _compute)
