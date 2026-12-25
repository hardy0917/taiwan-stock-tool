"""
個股進出場訊號：日K／60分K／5分K 三種週期，各自用固定的規則算出「什麼時候進、停損放哪、
什麼時候出」，畫在K線上的每一個箭頭都是同一套程式從頭跑到尾的結果，不會事後修改。

規則是先做過回測才選進來的（signal_backtest.py，拿全部上市櫃股票跑，結果存在
signal_stats.json，網頁上會照實顯示哪些規則有通過、哪些沒有）：

  日K   順勢突破（大盤在季線上時）、超跌反彈（大盤在季線下時）
  60分K 順勢突破（日線、大盤方向要一致）
  5分K  開盤區間突破（只做當日，單獨拿來當沖扣掉成本是虧的，只適合抓進場時機）
  空方  轉弱跌破，照著放空平均是虧的，所以只當「該出場、先避開」的提醒

訊號一律用「已經收完」的那根K棒判斷，下一根開盤成交；還沒收完的K棒不算數。
只用標準函式庫。
"""
import calendar
import json
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import daily_store
from app_core import BASE_DIR, HEADERS, cached_call, fetch_json, throttled_urlopen
from market_data import fetch_stock_daily_rows_for_chart

STATS_FILE = BASE_DIR / "signal_stats.json"

TIMEFRAMES = {
    # cost：來回成本。日K／60分K 是手續費兩次加證交稅 0.3%，5分K 是當沖（證交稅減半 0.15%）
    "1d": {"label": "日K", "interval": "1d", "range": "5y", "ttl": 300, "cost": 0.00585, "minutes": None},
    "60m": {"label": "60分K", "interval": "60m", "range": "729d", "ttl": 300, "cost": 0.00585, "minutes": 60},
    "5m": {"label": "5分K", "interval": "5m", "range": "59d", "ttl": 90, "cost": 0.00435, "minutes": 5},
}

# 停損、移動停利的單位都是 ATR（14 根的平均波動幅度）：波動大的股票停損放遠一點，小的放近一點
RULES = {
    "1d": [
        {"id": "breakout", "side": 1, "name": "順勢突破",
         "exit": {"stop": 2.5, "ma20": True, "maxb": 120},
         "exit_text": "收盤跌破月線（20日均線）隔天開盤出場；還沒跌破月線前先碰到停損就停損"},
        {"id": "rebound", "side": 1, "name": "超跌反彈",
         "exit": {"stop": 2.0, "trail": 3.0, "maxb": 60},
         "exit_text": "從進場後的最高點回落 3 倍 ATR 出場（移動停利），最多抱 60 天"},
        {"id": "breakdown", "side": -1, "name": "轉弱跌破",
         "exit": {"stop": 2.0, "trail": 3.0, "maxb": 60},
         "exit_text": "從最低點反彈 3 倍 ATR"},
    ],
    "60m": [
        {"id": "breakout", "side": 1, "name": "順勢突破",
         "exit": {"stop": 2.5, "trail": 4.0, "maxb": 100},
         "exit_text": "從進場後的最高點回落 4 倍 ATR 出場（移動停利），最多抱 100 根（約 20 天）"},
        {"id": "breakdown", "side": -1, "name": "轉弱跌破",
         "exit": {"stop": 2.5, "trail": 4.0, "maxb": 100},
         "exit_text": "從最低點反彈 4 倍 ATR"},
    ],
    "5m": [
        {"id": "breakout", "side": 1, "name": "開盤區間突破",
         "exit": {"stop": 2.0, "tp": 4.0, "maxb": 60, "flat": True},
         "exit_text": "賺到 4 倍 ATR 停利、賠 2 倍 ATR 停損，都沒碰到就收盤前出場"},
        {"id": "breakdown", "side": -1, "name": "開盤區間跌破",
         "exit": {"stop": 2.0, "tp": 4.0, "maxb": 60, "flat": True},
         "exit_text": "賺到 4 倍 ATR 停利、賠 2 倍 ATR 停損，都沒碰到就收盤前出場"},
    ],
}

WARMUP = 70  # 前面這麼多根只拿來暖均線，不出訊號


# ---------- 資料 ----------

def series_from_yahoo(result):
    """Yahoo chart API 的一個 result → {t, o, h, l, c, v, k}。價格用還原權息後的（除權息的跳空
    不是真的下跌，不能拿來觸發停損），k 是還原倍數，除回去就是當時實際的成交價；最後一根 k=1。"""
    ts = result.get("timestamp") or []
    ind = result.get("indicators") or {}
    q = (ind.get("quote") or [{}])[0]
    adj = ((ind.get("adjclose") or [{}])[0] or {}).get("adjclose") or []
    s = {k: [] for k in "tohlcvk"}
    for i, t in enumerate(ts):
        row = [(q.get(n) or [None] * len(ts))[i] for n in ("open", "high", "low", "close")]
        if any(x is None or x <= 0 for x in row) or row[1] < row[2]:
            continue
        k = adj[i] / row[3] if i < len(adj) and adj[i] else 1.0
        for name, x in zip("ohlc", row):
            s[name].append(x * k)
        s["t"].append(t + 8 * 3600)  # 直接存成台灣時間，後面一律當 UTC 解讀
        s["v"].append((q.get("volume") or [0] * len(ts))[i] or 0)
        s["k"].append(k)
    return s


def _fetch_series(symbol, tf, cached=True):
    cfg = TIMEFRAMES[tf]
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}"
           f"?interval={cfg['interval']}&range={cfg['range']}")
    if cached:
        data = fetch_json(url, ttl=cfg["ttl"])
    else:  # 一次要看好幾百檔時不進快取，不然每檔 5 年股價都會留在記憶體裡
        with throttled_urlopen(urllib.request.Request(url, headers=HEADERS), timeout=15) as r:
            data = json.loads(r.read().decode("utf-8"))
    result = ((data.get("chart") or {}).get("result")) or []
    return series_from_yahoo(result[0]) if result else None


def _day(t):
    return t // 86400


def day_number(iso):
    """'2026-12-24' → 跟 _day(t) 同一種編號。"""
    return calendar.timegm(time.strptime(iso, "%Y-%m-%d")) // 86400


def _append_official_daily(code, s):
    """Yahoo 收盤後常常晚一兩天才補上最新日K，用官方收盤行情補齊：先看本機的全市場資料庫
    （上市、上櫃都有），還沒有資料庫時才去問證交所當月資料（只有上市）。"""
    last, rows = daily_store.rows_after(code, time.strftime("%Y-%m-%d", time.gmtime(s["t"][-1])))
    for r in rows:
        for name, x in zip("tohlcvk", (day_number(r[0]) * 86400 + 9 * 3600, *r[1:5], r[5], 1.0)):
            s[name].append(x)
    if last and day_number(last) >= _day(time.time() + 8 * 3600) - 4:
        return s
    try:
        rows = fetch_stock_daily_rows_for_chart(code, months=1)
    except Exception:
        return s
    for r in rows:
        y, m, d = (int(x) for x in r[0].split("/"))
        t = calendar.timegm((y + 1911, m, d, 9, 0, 0))
        if _day(t) <= _day(s["t"][-1]):
            continue
        try:
            v, o, h, l, c = (float(str(r[i]).replace(",", "")) for i in (1, 3, 4, 5, 6))
        except ValueError:
            continue
        for name, x in zip("tohlcvk", (t, o, h, l, c, v, 1.0)):
            s[name].append(x)
    return s


def load_series(code, tf, cached=True):
    for suffix in (".TW", ".TWO"):
        try:
            s = _fetch_series(code + suffix, tf, cached)
        except Exception:
            continue
        if s and len(s["c"]) > 5:
            if tf != "1d":
                return drop_after_close(s)
            return _append_official_daily(code, s)
    return None


def drop_after_close(s):
    """13:30 以後的零股／盤後，還有 Yahoo 收盤時補上的那根零成交量，都不是正常K棒，拿掉。"""
    end = 13 * 3600 + 1800
    keep = [i for i, t in enumerate(s["t"]) if t % 86400 < end or (t % 86400 == end and s["v"][i] > 0)]
    return {k: [a[i] for i in keep] for k, a in s.items()}


def confirmed_count(s, tf, now=None):
    """已經收完的K棒數：最後一根如果還在走，先不拿來判斷訊號。"""
    n = len(s["t"])
    if not n:
        return 0
    now = (now if now is not None else time.time()) + 8 * 3600
    last = s["t"][-1]
    close = _day(last) * 86400 + 13 * 3600 + 1800
    end = close if tf == "1d" else min(close, last + TIMEFRAMES[tf]["minutes"] * 60)
    return n if now >= end else n - 1


# ---------- 指標（全部是 list，資料不夠的位置放 None） ----------

def sma(a, n):
    out, total = [None] * len(a), 0.0
    for i, x in enumerate(a):
        total += x
        if i >= n:
            total -= a[i - n]
        if i >= n - 1:
            out[i] = total / n
    return out


def wilder(a, n):
    out, prev = [], None
    for x in a:
        prev = x if prev is None else prev + (x - prev) / n
        out.append(prev)
    return out


def rsi(c, n=14):
    up = [max(c[i] - c[i - 1], 0.0) for i in range(1, len(c))]
    dn = [max(c[i - 1] - c[i], 0.0) for i in range(1, len(c))]
    return [None] + [100 - 100 / (1 + u / (d or 1e-12)) for u, d in zip(wilder(up, n), wilder(dn, n))]


def prev_extreme(a, n, fn):
    """前 n 根（不含自己）的最高或最低。"""
    return [fn(a[i - n:i]) if i >= n else None for i in range(len(a))]


def indicators(s):
    c, h, l, v = s["c"], s["h"], s["l"], s["v"]
    tr = [h[i] - l[i] if i == 0 else max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(len(c))]
    va = sma(v, 20)
    return {
        "ma5": sma(c, 5), "ma20": sma(c, 20), "ma60": sma(c, 60), "atr": wilder(tr, 14), "rsi": rsi(c),
        "vr": [v[i] / va[i - 1] if i and va[i - 1] else None for i in range(len(v))],
        "hh": prev_extreme(h, 20, max), "ll": prev_extreme(l, 20, min),
    }


def trend(c, ma60, i):
    """1 多、-1 空、0 盤整：看收盤在季線（60 根均線）的哪一邊，而且季線本身有沒有朝同方向走。"""
    if i < 70 or ma60[i] is None or ma60[i - 10] is None:
        return 0
    if c[i] > ma60[i] > ma60[i - 10]:
        return 1
    if c[i] < ma60[i] < ma60[i - 10]:
        return -1
    return 0


def daily_context(s):
    """日線給 60分／5分用的背景：每天收盤後的多空方向（多方還要站上月線，空方還要跌破月線）。"""
    ma20, ma60 = sma(s["c"], 20), sma(s["c"], 60)
    out = {}
    for i, t in enumerate(s["t"]):
        d = trend(s["c"], ma60, i)
        if d and (s["c"][i] - ma20[i]) * d <= 0:
            d = 0
        out[_day(t)] = d
    return out


def market_context(s):
    """大盤每天收盤有沒有站上季線。"""
    ma60 = sma(s["c"], 60)
    return {_day(t): s["c"][i] > ma60[i] for i, t in enumerate(s["t"]) if ma60[i] is not None}


def align(days, table, lag):
    """把「每天一個值」的表對到每一根K棒。lag=True 只用前一天以前的值（盤中不能偷看今天收盤）。"""
    keys = sorted(table)
    out, j, cur = [], 0, None
    for d in days:
        while j < len(keys) and (keys[j] < d or (not lag and keys[j] == d)):
            cur = table[keys[j]]
            j += 1
        out.append(cur)
    return out


def session_levels(s):
    """每天開盤前 30 分鐘（6 根 5分K）的高低點、當日均價線（VWAP）、當天第幾根。"""
    n = len(s["c"])
    k, orh, orl, vwap = [0] * n, [None] * n, [None] * n, [None] * n
    pv = vol = hi = lo = 0.0
    for i in range(n):
        if i == 0 or _day(s["t"][i]) != _day(s["t"][i - 1]):
            k[i], pv, vol, hi, lo = 0, 0.0, 0.0, s["h"][i], s["l"][i]
        else:
            k[i] = k[i - 1] + 1
        if k[i] < 6:
            hi, lo = max(hi, s["h"][i]), min(lo, s["l"][i])
        pv += (s["h"][i] + s["l"][i] + s["c"][i]) / 3 * s["v"][i]
        vol += s["v"][i]
        orh[i], orl[i] = hi, lo
        vwap[i] = pv / vol if vol else None
    return {"k": k, "orh": orh, "orl": orl, "vwap": vwap}


# ---------- 規則：每條規則是一串條件，全部成立才算訊號 ----------

def build_conditions(tf, s, ind, day_dir=None, mkt_up=None, raw=lambda i, p: p):
    """回傳 {規則 id: [(條件名稱, [每根K棒是否成立], 說明(i)), …]}。
    day_dir／mkt_up：對齊到每根K棒的日線方向、大盤是否在季線上；raw(i, 價格) 把還原價換回實際價。"""
    n, c, h = len(s["c"]), s["c"], s["h"]
    rng = range(n)
    tr = [trend(c, ind["ma60"], i) for i in rng]
    mk = mkt_up or [None] * n
    dd = day_dir or [0] * n
    fp = lambda i, p: "—" if p is None else fmt_price(raw(i, p))
    dist = lambda i, p: f"（還差 {(p / c[i] - 1) * 100:.1f}%）" if p and p > c[i] else ""
    vol = lambda i: "—" if ind["vr"][i] is None else f"目前 {ind['vr'][i]:.1f} 倍"
    word = lambda x: {1: "偏多", -1: "偏空"}.get(x, "方向不明")
    vol_ok = [x is not None and x > 1.5 for x in ind["vr"]]
    unit = {"1d": "日", "60m": "根", "5m": "根"}[tf]
    ma_name = "季線" if tf == "1d" else "60 根均線"
    mkt = lambda i: "—" if mk[i] is None else ("大盤在季線上" if mk[i] else "大盤在季線下")

    down = [
        (f"股價在{ma_name}下，而且{ma_name}往下", [x == -1 for x in tr], lambda i: f"{ma_name} {fp(i, ind['ma60'][i])}"),
        (f"收盤跌破前 20 {unit}低點", [ind["ll"][i] is not None and c[i] < ind["ll"][i] for i in rng],
         lambda i: f"前低 {fp(i, ind['ll'][i])}"),
    ]
    up = [
        (f"股價在{ma_name}上，而且{ma_name}往上", [x == 1 for x in tr], lambda i: f"{ma_name} {fp(i, ind['ma60'][i])}"),
        (f"收盤突破前 20 {unit}高點", [ind["hh"][i] is not None and c[i] > ind["hh"][i] for i in rng],
         lambda i: f"前高 {fp(i, ind['hh'][i])}{dist(i, ind['hh'][i])}"),
        ("量能放大到 20 根均量的 1.5 倍", vol_ok, vol),
    ]
    if tf == "1d":
        r = ind["rsi"]
        return {
            "breakout": up + [("大盤站在季線上", [x is True for x in mk], mkt)],
            "rebound": [
                ("大盤跌破季線（市場偏恐慌時才做反彈）", [x is False for x in mk], mkt),
                ("RSI 從 30 以下重新站回 30", [i > 1 and r[i - 1] is not None and r[i] > 30 >= r[i - 1] for i in rng],
                 lambda i: f"RSI 目前 {r[i]:.0f}"),
            ],
            "breakdown": down,
        }
    same_up = ("日線方向偏多", [x == 1 for x in dd], lambda i: f"日線{word(dd[i])}")
    same_dn = ("日線方向偏空", [x == -1 for x in dd], lambda i: f"日線{word(dd[i])}")
    if tf == "60m":
        return {"breakout": up + [same_up, ("大盤站在季線上", [x is True for x in mk], mkt)],
                "breakdown": down + [same_dn]}
    ss = session_levels(s)
    k, hi, lo, vw = ss["k"], ss["orh"], ss["orl"], ss["vwap"]
    prev = lambda i: c[i - 1] if i else c[i]
    in_time = ("時間在 09:30～12:05", [6 <= x <= 36 for x in k], lambda i: time.strftime("%H:%M", time.gmtime(s["t"][i])))
    return {
        "breakout": [
            in_time,
            ("突破開盤 30 分鐘的高點", [c[i] > hi[i] >= prev(i) for i in rng], lambda i: f"高點 {fp(i, hi[i])}{dist(i, hi[i])}"),
            ("股價在當日均價線上", [vw[i] is not None and c[i] > vw[i] for i in rng], lambda i: f"均價 {fp(i, vw[i])}"),
            ("量能放大到 20 根均量的 1.5 倍", vol_ok, vol), same_up],
        "breakdown": [
            in_time,
            ("跌破開盤 30 分鐘的低點", [c[i] < lo[i] <= prev(i) for i in rng], lambda i: f"低點 {fp(i, lo[i])}"),
            ("股價在當日均價線下", [vw[i] is not None and c[i] < vw[i] for i in rng], lambda i: f"均價 {fp(i, vw[i])}"),
            ("量能放大到 20 根均量的 1.5 倍", vol_ok, vol), same_dn],
    }


def signal_flags(conds):
    return [all(x) for x in zip(*(flags for _, flags, _ in conds))]


# ---------- 模擬：訊號出現後，下一根開盤進場，照規則走到出場 ----------

def walk(s, ind, sig, side, ex):
    """從訊號K棒 sig 走一筆交易。回傳 dict：entry/exit 是K棒位置，exit=None 代表還在場上；
    entry == len(s) 代表訊號剛出現、還沒成交；pending 代表最後一根已經觸發出場、等下一根開盤。"""
    o, h, l, c = s["o"], s["h"], s["l"], s["c"]
    n, e, a = len(c), sig + 1, ind["atr"][sig]
    px = o[e] if e < n else c[sig]
    stop = px - side * ex["stop"] * a
    tp = px + side * ex["tp"] * a if "tp" in ex else None
    best, ma20 = px, ind["ma20"]
    t = {"sig": sig, "entry": e, "px": px, "init_stop": stop, "stop": stop, "tp": tp, "side": side,
         "exit": None, "exit_px": None, "why": None, "pending": None}

    def done(j, price, why):
        t.update(exit=j, exit_px=price, why=why, stop=stop)
        return t

    for j in range(e, n):
        if (l[j] <= stop) if side > 0 else (h[j] >= stop):
            gap = min(o[j], stop) if side > 0 else max(o[j], stop)
            return done(j, gap if j > e else stop, "停損" if stop == t["init_stop"] else "移動停利")
        if tp is not None and ((h[j] >= tp) if side > 0 else (l[j] <= tp)):
            gap = max(o[j], tp) if side > 0 else min(o[j], tp)
            return done(j, gap if j > e else tp, "停利")
        if ex.get("flat") and (s["t"][j] % 86400 >= 13 * 3600 + 1200 or (j + 1 < n and _day(s["t"][j + 1]) != _day(s["t"][j]))):
            return done(j, c[j], "收盤前出場")
        if ex.get("ma20") and j > e and (c[j] - ma20[j]) * side < 0:
            if j + 1 < n:
                return done(j + 1, o[j + 1], "跌破月線" if side > 0 else "站回月線")
            t["pending"] = "跌破月線" if side > 0 else "站回月線"
            return t
        if j - e + 1 >= ex["maxb"]:
            return done(j, c[j], "抱滿時間")
        if "trail" in ex:
            best = max(best, h[j]) if side > 0 else min(best, l[j])
            trail = best - side * ex["trail"] * a
            stop = max(stop, trail) if side > 0 else min(stop, trail)
            t["stop"] = stop
    return t


def simulate(s, ind, flags_by_rule, rules, flat_same_day=False):
    """同一時間只有一個部位；同一根同時觸發兩條規則時，照 rules 的順序取第一條。"""
    n, i, out = len(s["c"]), WARMUP, []
    while i < n:
        hit = next((r for r in rules if flags_by_rule[r["id"]][i]), None)
        if hit is None or not ind["atr"][i] > 0 or (
                flat_same_day and i + 1 < n and _day(s["t"][i + 1]) != _day(s["t"][i])):
            i += 1
            continue
        t = walk(s, ind, i, hit["side"], hit["exit"])
        t["rule"] = hit["id"]
        out.append(t)
        if t["exit"] is None:
            break
        i = max(t["exit"], i + 1)
    return out


# ---------- 給網頁的結果 ----------

def tick(p):
    for limit, step in ((10, 0.01), (50, 0.05), (100, 0.1), (500, 0.5), (1000, 1.0)):
        if p < limit:
            return step
    return 5.0


def fmt_price(p):
    return f"{p:,.2f}"


def round_tick(p):
    step = tick(p)
    return round(round(p / step) * step, 2)


def exit_label(why, pct):
    """停損線往上移之後才碰到的，賺錢叫移動停利，賠錢就是移動停損。"""
    return "移動停損" if why == "移動停利" and pct is not None and pct < 0 else why


def _trade_json(t, s, cost, names):
    k_in = s["k"][min(t["entry"], len(s["k"]) - 1)]
    out = {"rule": names[t["rule"]], "side": t["side"], "sig_t": s["t"][t["sig"]],
           "entry_t": s["t"][t["entry"]] if t["entry"] < len(s["t"]) else None, "entry": round(t["px"] / k_in, 2)}
    if t["exit"] is not None:
        out.update(exit_t=s["t"][t["exit"]], exit=round(t["exit_px"] / s["k"][t["exit"]], 2), why=t["why"],
                   pct=round((t["side"] * (t["exit_px"] / t["px"] - 1) - cost) * 100, 2), bars=t["exit"] - t["entry"])
        out["why"] = exit_label(t["why"], out["pct"])
    return out


def _levels(entry, stop):
    risk = entry - stop
    return {"entry": round_tick(entry), "stop": round_tick(stop), "target": round_tick(entry + 2 * risk),
            "risk_pct": round(risk / entry * 100, 2)}


def analyze(tf, s, day_dir_table=None, mkt_table=None, now=None):
    """單一週期的完整分析。s 是 load_series 的結果。"""
    n_ok = confirmed_count(s, tf, now)
    live = s["c"][-1]
    live_t = s["t"][-1]
    s = {k: a[:n_ok] for k, a in s.items()}
    if n_ok < WARMUP + 5:
        return {"error": "這檔股票的歷史資料太短，算不出訊號"}
    cfg, rules = TIMEFRAMES[tf], RULES[tf]
    ind = indicators(s)
    days = [_day(t) for t in s["t"]]
    intraday = tf != "1d"
    dd = align(days, day_dir_table or {}, True) if intraday else None
    mk = align(days, mkt_table or {}, intraday)
    conds = build_conditions(tf, s, ind, dd, mk, raw=lambda i, p: p / s["k"][i])
    flags = {rid: signal_flags(cs) for rid, cs in conds.items()}
    names = {r["id"]: r["name"] for r in rules}
    longs = [r for r in rules if r["side"] > 0]
    trades = simulate(s, ind, flags, longs, flat_same_day=tf == "5m")
    i = n_ok - 1
    closed = [t for t in trades if t["exit"] is not None]
    cur = trades[-1] if trades and trades[-1]["exit"] is None else None

    # 空方提醒：連續好幾根都在破底只標第一次，避免整排都是箭頭
    bears, last_bear = [], -99
    for j in range(WARMUP, n_ok):
        if flags["breakdown"][j]:
            if j - last_bear > (10 if tf != "5m" else 0):
                bears.append(j)
            last_bear = j
    # 5分K 的訊號只管當天；日K、60分K 看最近 3 根
    fresh = (lambda j: _day(s["t"][j]) == _day(s["t"][i])) if tf == "5m" else (lambda j: i - j < 3)
    bear_now = last_bear > 0 and fresh(last_bear)

    a = ind["atr"][i]
    rule_by_id = {r["id"]: r for r in rules}
    status = {"trend": trend(s["c"], ind["ma60"], i), "bear": bear_now}
    # 觀望時要盯哪條規則：日K 看大盤在季線哪一邊，其他週期只有一條
    focus = "rebound" if tf == "1d" and mk[i] is False else "breakout"
    if cur is not None:
        focus = cur["rule"]
        rule = rule_by_id[focus]
        status.update(rule=rule["name"], exit_text=rule["exit_text"])
        if cur["entry"] == n_ok:
            status.update(state="entry", since=s["t"][cur["sig"]], **_levels(cur["px"], cur["init_stop"]))
        else:
            k = s["k"][cur["entry"]]
            exit_line = ind["ma20"][i] if rule["exit"].get("ma20") else None
            status.update(state="exit" if cur["pending"] else "hold", since=s["t"][cur["entry"]],
                          entry=round(cur["px"] / k, 2), stop=round_tick(cur["stop"]), why=cur["pending"],
                          exit_line=round_tick(exit_line) if exit_line else None,
                          pct=round((live / cur["px"] - 1) * 100, 2), bars=i - cur["entry"] + 1)
    else:
        rule = rule_by_id[focus]
        status.update(state="avoid" if bear_now else "wait", rule=rule["name"], exit_text=rule["exit_text"])
        # 觀望時先算好「如果觸發」的價位：突破價就是要盯的進場價
        trigger = ind["hh"][i] if focus == "breakout" and tf != "5m" else None
        if tf == "5m":
            ss = session_levels(s)
            if 6 <= ss["k"][i] <= 36:
                trigger = ss["orh"][i]
            else:  # 開盤前半小時、或過了進場時段：今天不會再有新的進場點
                status["off_hours"] = True
        if trigger:
            trigger = max(trigger, s["h"][i]) if tf != "5m" else trigger
            entry = trigger if trigger > s["c"][i] else s["c"][i]
            status["plan"] = _levels(entry, entry - rule["exit"]["stop"] * a)
        if closed and i - closed[-1]["exit"] < 3:
            status["last_exit"] = _trade_json(closed[-1], s, cfg["cost"], names)

    pcts = [(t["exit_px"] / t["px"] - 1 - cfg["cost"]) * 100 for t in closed]
    record = {"n": len(pcts)}
    if pcts:
        record.update(win=round(sum(p > 0 for p in pcts) / len(pcts) * 100), avg=round(sum(pcts) / len(pcts), 2),
                      best=round(max(pcts), 1), worst=round(min(pcts), 1), since=s["t"][0])
    keep = 1600  # 畫面上放得下的根數就好
    lo = max(0, n_ok - keep)
    out = {
        "label": cfg["label"], "last_t": s["t"][i], "live": round(live, 2), "live_t": live_t,
        "status": status, "focus": focus,
        "checks": [{"label": lb, "ok": bool(f[i]), "detail": d(i)} for lb, f, d in conds[focus]],
        "bear_checks": [{"label": lb, "ok": bool(f[i]), "detail": d(i)} for lb, f, d in conds["breakdown"]],
        "trades": [_trade_json(t, s, cfg["cost"], names) for t in trades if t["sig"] >= lo],
        "bears": [s["t"][j] for j in bears if j >= lo], "record": record,
        "atr_pct": round(a / s["c"][i] * 100, 2),
    }
    if intraday:
        out["bars"] = [[s["t"][j]] + [round(s[x][j], 2) for x in "ohlc"] + [int(s["v"][j])] for j in range(lo, n_ok)]
    return out


def load_market():
    return _fetch_series("^TWII", "1d")


_stats_cache = {"mtime": None, "data": {}}


def load_stats():
    try:
        mtime = STATS_FILE.stat().st_mtime
        if _stats_cache["mtime"] != mtime:
            _stats_cache.update(data=json.loads(STATS_FILE.read_text(encoding="utf-8")), mtime=mtime)
    except (OSError, ValueError):
        return {}
    return _stats_cache["data"]


def _compute(code):
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {tf: pool.submit(load_series, code, tf) for tf in TIMEFRAMES}
        mkt_f = pool.submit(load_market)
        data = {tf: f.result() for tf, f in futs.items()}
        try:
            mkt = mkt_f.result()
        except Exception:
            mkt = None
    if not data["1d"]:
        return {"code": code, "error": "查無這檔股票的歷史資料"}
    day_dir = daily_context(data["1d"])
    mkt_table = market_context(mkt) if mkt else {}
    tfs = {}
    for tf in TIMEFRAMES:
        tfs[tf] = analyze(tf, data[tf], day_dir, mkt_table) if data[tf] else {"error": "這個週期沒有資料"}
    market_up = mkt_table.get(max(mkt_table)) if mkt_table else None
    return {"code": code, "market_up": market_up, "summary": summarize(tfs, market_up), "tfs": tfs, "stats": load_stats()}


def summarize(tfs, market_up):
    """三個週期合起來一句話：先看日K 決定做不做，60分K 找位置，5分K 只抓時機。"""
    d, h = tfs["1d"].get("status"), tfs["60m"].get("status")
    if not d:
        return "日K 資料不夠，先不要用這裡的訊號。"
    if d["state"] == "entry":
        text = f"日K 剛出現「{d['rule']}」進場訊號：下一個交易日開盤是規則的進場點，跌到 {d['stop']:,g} 就停損。"
    elif d["state"] == "hold":
        line = f"收盤跌破月線 {d['exit_line']:,g} 或盤中碰到停損 {d['stop']:,g}" if d.get("exit_line") else f"跌到 {d['stop']:,g}"
        text = f"日K 多單還在進行，從 {d['entry']:,g} 進場到現在 {d['pct']:+.1f}%；{line} 才出場。"
    elif d["state"] == "exit":
        text = f"日K 出現出場訊號（{d['why']}），下一個交易日開盤是規則的出場點。"
    elif d["state"] == "avoid":
        text = "日K 剛跌破前低、趨勢往下，先避開；手上有多單要檢查停損。"
    else:
        text = {1: "日線偏多，但還沒有進場點。", -1: "日線偏空，做多先等。", 0: "日線方向不明，還沒有進場點。"}[d["trend"]]
        if h and h["state"] in ("entry", "hold"):
            text += "60分K 有多單訊號，但日K 沒有配合，部位要小。"
    if market_up is False and d["state"] in ("wait", "avoid"):
        text += "大盤還在季線下，追突破容易失敗，規則只接受超跌反彈。"
    return text


_result_cache, _result_lock = {}, threading.Lock()


def get_signals(code):
    return cached_call(_result_cache, _result_lock, code, 60, lambda: _compute(code))


def get_signal_briefs(codes):
    """觀察清單卡片上的小標籤：只要日K、60分K 的狀態。"""
    def one(code):
        try:
            tfs = get_signals(code).get("tfs") or {}
        except Exception:
            return code, None
        return code, {tf: {k: tfs[tf]["status"].get(k) for k in ("state", "trend", "rule", "stop", "pct")}
                      for tf in ("1d", "60m") if tfs.get(tf, {}).get("status")}

    with ThreadPoolExecutor(max_workers=4) as pool:
        return {code: r for code, r in pool.map(one, codes) if r}
