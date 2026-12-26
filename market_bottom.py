"""
大盤底部訊號：把「跌深 → 不再破底 → 帶量反攻 → 站回月線 → 站回季線」拆成一步一步的檢查，
告訴使用者現在走到哪一步，而不是猜「這裡就是底」。

核心訊號是「帶量反攻日」：大跌後，從 60 天低點算起第 4～15 個交易日之間，有一天大漲 1.5% 以上，
而且成交量比前一天大。這個條件每次都拿全部歷史重算一遍，過去出現後 20／60 天的結果、
之後又破底的比例都會列出來。跟「同樣在大跌中隨便挑一天」比，它沒有明顯比較準（60 天上漲比例幾乎一樣），
大約四成之後又破底；等到站回月線和季線才進場，價格貴一點，但只有一成多又破底，所以畫面上把那一步當成確認。

另一個獨立的訊號是「0050 低點爆量」：大跌中、大盤正在創 60 天新低，而 0050 成交值衝到平常（前 60 個
交易日平均）的 2.5 倍以上，代表恐慌賣壓集中出來。它不是步驟之一，因為大約一半的底部沒有爆量；
也常常早到，所以只說「可能接近底部」。門檻 2～4 倍、用平均或中位數、看 60 或 120 天，方向都一樣；
但樣本只有十幾次，而且 60 天的差距有一大部分來自 2008 年（一路破底、0050 都沒爆量），2012 年以後差距比較小。

只用標準函式庫；大盤日K 來自 Yahoo（2003 年以前沒有成交量，不列入統計）。0050 的歷史成交值
放在 e50_money.csv（2003-06 到 2026-12-24 的證交所成交金額；Yahoo 2011 年和 2025 年以後有些日子差很多，
會改變結果），之後的日子用 Yahoo 補，最近三個月再用證交所的數字蓋過去。
"""
import sqlite3
import time

import market_levels
import signals as sg
from app_core import BASE_DIR, fetch_json

E50_FILE = BASE_DIR / "e50_money.csv"
RADAR_DB = BASE_DIR / "radar" / "data" / "cache.db"
DROP = -0.10          # 從 120 天高點算起，跌超過這麼多才算「大跌」
LOW_WINDOW = 60       # 低點取近 60 個交易日
RALLY_DAYS = (3, 15)  # 低點之後第幾天到第幾天的反攻才算數（太早多半只是跌深反彈）
RALLY_PCT = 0.015
ERAS = (("2003～2011 年", 2003, 2012), ("2012 年以後", 2012, 2100))
SURGE = 2.5           # 0050 成交值是平常的幾倍才算爆量
SURGE_BASE = 60       # 「平常」＝前 60 個交易日的平均
SURGE_GAP = 20        # 20 個交易日內的爆量算同一次，統計只取第一天
SURGE_FRESH = 20      # 爆量後這麼多個交易日內，才拿來當「可能接近底部」的提醒


def fetch_index():
    data = fetch_json("https://query1.finance.yahoo.com/v8/finance/chart/%5ETWII?interval=1d&range=30y", ttl=300)
    s = sg.series_from_yahoo(data["chart"]["result"][0])
    s["k"] = [1.0] * len(s["c"])
    n = sg.confirmed_count(s, "1d")
    return {k: a[:n] for k, a in s.items()}


def fetch_e50_money():
    """0050 每天的成交值（元），{日期編號: 成交值}。用成交值不用張數，因為 2025 年 6 月一股拆成四股。"""
    out = {}
    if E50_FILE.exists():
        for line in E50_FILE.read_text(encoding="utf-8").splitlines()[1:]:
            day, million = line.split(",")
            out[sg.day_number(day)] = float(million) * 1e6
    last = max(out, default=0)
    try:
        data = fetch_json("https://query1.finance.yahoo.com/v8/finance/chart/0050.TW?interval=1d&range=5y", ttl=1800)
        r = data["chart"]["result"][0]
        q = r["indicators"]["quote"][0]
        for t, close, vol in zip(r["timestamp"], q["close"], q["volume"]):
            day = (t + 8 * 3600) // 86400
            if day > last and close and vol:
                out[day] = close * vol
    except Exception:
        pass
    # 最近三個月用證交所的數字蓋過去：Yahoo 偶爾缺一天，收盤後也常常晚一兩天才更新
    now = time.gmtime(time.time() + 8 * 3600)
    for back in range(3):
        y, m = divmod(now.tm_year * 12 + now.tm_mon - 1 - back, 12)
        try:
            d = fetch_json("https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY"
                           f"?date={y}{m + 1:02d}01&stockNo=0050&response=json", ttl=86400 if back else 1800)
            for row in d.get("data") or []:
                yy, mm, dd = row[0].split("/")
                out[sg.day_number(f"{int(yy) + 1911}-{mm}-{dd}")] = float(row[2].replace(",", ""))
        except Exception:
            continue
    return out


def surge_ratios(s, money):
    """每個大盤交易日的 0050 成交值是平常的幾倍；沒有資料的日子放 None。"""
    days = sorted(money)
    at = {d: k for k, d in enumerate(days)}
    out = []
    for t in s["t"]:
        k = at.get(t // 86400)
        out.append(None if k is None or k < SURGE_BASE
                   else money[days[k]] / (sum(money[d] for d in days[k - SURGE_BASE:k]) / SURGE_BASE))
    return out


def features(s, money=None):
    c, h, l, v = s["c"], s["h"], s["l"], s["v"]
    n = len(c)
    high = [max(h[max(0, i - 119):i + 1]) for i in range(n)]
    dd_low = [l[i] / high[i] - 1 for i in range(n)]
    low_at = []
    for i in range(n):
        lo = max(0, i - LOW_WINDOW + 1)
        low_at.append(min(range(lo, i + 1), key=lambda j: (l[j], j)))
    f = {"high": high, "low_at": low_at, "rsi": sg.rsi(c), "ma20": sg.sma(c, 20), "ma60": sg.sma(c, 60),
         "drop": [min(dd_low[max(0, i - 19):i + 1]) for i in range(n)]}
    f["rally"] = [
        i > 120 and f["drop"][i] <= DROP and RALLY_DAYS[0] <= i - low_at[i] <= RALLY_DAYS[1]
        and low_at[low_at[i]] == low_at[i]  # 60 天的窗往前滾、舊低點掉出去時，會冒出不是真正新低的「低點」
        and c[i] / c[i - 1] - 1 > RALLY_PCT and v[i] > v[i - 1] > 0 for i in range(n)]
    f["ratio"] = surge_ratios(s, money or {})
    # 大跌中、當天或前一天剛創 60 天新低
    f["at_low"] = [i > 120 and f["drop"][i] <= DROP and i - low_at[i] <= 1 for i in range(n)]
    f["surge"] = [f["at_low"][i] and (f["ratio"][i] or 0) >= SURGE for i in range(n)]
    return f


def surge_windows(s, f):
    """每個交易日收盤時，是不是在 0050 低點爆量後 SURGE_FRESH 個交易日內：{YYYY-MM-DD: (符合嗎, 上次爆量日, 過了幾天)}。
    當天的 0050 成交值還沒有、前面也沒有爆量時，符合與否是 None（還不知道）。"""
    iso = [time.strftime("%Y-%m-%d", time.gmtime(t)) for t in s["t"]]
    out, last = {}, None
    for i, day in enumerate(iso):
        if f["surge"][i]:
            last = i
        ok = last is not None and i - last <= SURGE_FRESH
        out[day] = (ok or (None if f["ratio"][i] is None else False), None if last is None else iso[last],
                    None if last is None else i - last)
    return out


def get_surge_windows():
    """給名單成績和回測用：全部歷史的 surge_windows。"""
    s = fetch_index()
    return surge_windows(s, features(s, fetch_e50_money()))


def first_of_each(idx):
    """連續幾天都符合的只算一次（取第一天），不然同一次大跌會被重複計算。"""
    out = []
    for i in idx:
        if not out or i - out[-1] > SURGE_GAP:
            out.append(i)
    return out


def near_surge(f, i):
    """反攻日 i 的那個低點，前 5 天到反攻日之間有沒有 0050 低點爆量。"""
    return any(f["surge"][max(0, f["low_at"][i] - 5):i + 1])


def surge_record(s, f, sigs):
    """有爆量和沒爆量放在一起比：先比創新低的日子，再比帶量反攻的日子。"""
    c, l, n = s["c"], s["l"], len(s["c"])
    known = [i for i in range(n) if f["ratio"][i] is not None]
    if not known:
        return None
    fwd = lambda i, k: (c[i + k] / c[i] - 1) * 100 if i + k < n else None
    worse = lambda i: min(0.0, (min(l[i + 1:i + 61]) / c[i] - 1) * 100) if i + 1 < n else None
    lows = [i for i in known if f["at_low"][i]]
    rallies = [x["i"] for x in sigs if f["ratio"][x["i"]] is not None]
    surges = first_of_each([i for i in lows if f["surge"][i]])
    # 對照組要排除爆量後 20 天內的日子，不然同一次大跌會兩邊都算到
    quiet = first_of_each([i for i in lows if not any(f["surge"][max(0, i - SURGE_GAP):i + 1])])
    rows = []
    for name, idx in (("創新低，0050 有爆量", surges),
                      ("創新低，0050 沒爆量", quiet),
                      ("帶量反攻，低點有爆量", [i for i in rallies if near_surge(f, i)]),
                      ("帶量反攻，低點沒爆量", [i for i in rallies if not near_surge(f, i)])):
        idx = [i for i in idx if i + 60 < n]  # 滿 60 天的才算，不然兩欄的次數會對不起來
        rows.append({"name": name, "d20": _stat([fwd(i, 20) for i in idx]), "d60": _stat([fwd(i, 60) for i in idx]),
                     "worse": _stat([worse(i) for i in idx]), "deep": sum(worse(i) <= -10 for i in idx)})
    rnd = lambda x: None if x is None else round(x, 1)
    past = [{"t": s["t"][i], "ratio": round(f["ratio"][i], 1), "close": round(c[i]), "d20": rnd(fwd(i, 20)),
             "d60": rnd(fwd(i, 60)), "worse": rnd(worse(i)), "done": i + 60 < n} for i in surges]
    late = lambda idx: _stat([fwd(i, 60) for i in idx if time.gmtime(s["t"][i]).tm_year >= ERAS[1][1]])
    return {"since": time.gmtime(s["t"][known[0]]).tm_year, "rows": rows, "past": past[::-1],
            "recent": {"from": ERAS[1][1], "hit": late(surges), "quiet": late(quiet)}}


def surge_now(s, f, money, start):
    """這一波下跌（從高點 start 到現在）0050 有沒有低點爆量，和畫成交值用的資料。"""
    c, l, i = s["c"], s["l"], len(s["c"]) - 1
    if not any(r is not None for r in f["ratio"][-SURGE_BASE:]):
        return None
    day = lambda j: time.strftime("%m/%d", time.gmtime(s["t"][j]))
    hits = [j for j in range(start, i + 1) if f["surge"][j]]
    low_i, latest = f["low_at"][i], next(j for j in range(i, -1, -1) if f["ratio"][j] is not None)
    out = {"hit": bool(hits), "fresh": bool(hits) and i - hits[-1] <= SURGE_FRESH, "need": SURGE,
           "today": round(f["ratio"][latest], 1), "today_t": s["t"][latest], "days": [
               {"t": s["t"][j], "ratio": round(f["ratio"][j], 1)} for j in hits]}
    if hits:
        a = hits[-1]
        after = min(l[a + 1:], default=c[a])
        out["short"] = f"最近一次 {day(a)}，是平常的 {f['ratio'][a]:.1f} 倍"
        text = [f"這波下跌有 {len(hits)} 天在低點爆量，{out['short']}。" if len(hits) > 1
                else f"這波下跌 {day(a)} 在低點爆量，是平常的 {f['ratio'][a]:.1f} 倍。"]
        if a < i:
            worse = f"最多再跌 {(1 - after / c[a]) * 100:.1f}%" if after < c[a] else "沒有再低於當天收盤"
            text.append(f"那天之後大盤{worse}，現在比那天{'高' if c[i] >= c[a] else '低'} {abs(c[i] / c[a] - 1) * 100:.1f}%。")
        first = hits[0]
        if a - first > 1 and min(l[first + 1:]) / c[first] - 1 <= -0.05:
            text.append(f"但第一次爆量在 {day(first)}，後來最多又跌了 {abs(min(l[first + 1:]) / c[first] - 1) * 100:.0f}%，爆量常常早到。")
        if low_i > a + 1 and f["ratio"][low_i] is not None:
            text.append(f"{day(low_i)} 再創新低那天只有平常的 {f['ratio'][low_i]:.1f} 倍，沒有爆量。")
    else:
        out["short"] = f"這波還沒出現，{day(latest)} 是平常的 {f['ratio'][latest]:.1f} 倍"
        text = [f"這波下跌還沒有在低點爆量（要到平常的 {SURGE} 倍）。{day(latest)} 是平常的 {f['ratio'][latest]:.1f} 倍。"]
    out["text"] = "".join(text)
    by_day = lambda j: money.get(s["t"][j] // 86400)
    # 名單上的「符合 0050 條件」標示用，只需要最近幾天
    out["windows"] = [[d, *w] for d, w in list(surge_windows(s, f).items())[-15:]]
    out["window_days"] = SURGE_FRESH
    out["bars"] = [[s["t"][j], round(by_day(j) / 1e8, 1), f["surge"][j]] for j in range(max(60, i - 119), i + 1) if by_day(j)]
    return out


def _outcome(s, i, low):
    """第 i 天收盤之後怎麼走。broke＝之後 60 天內有沒有跌破 low（還沒滿 60 天、也還沒破就是 None）。"""
    c, l, n = s["c"], s["l"], len(s["c"])
    after = l[i + 1:i + 61]
    broke = bool(after) and min(after) < low
    fwd = lambda k: round((c[i + k] / c[i] - 1) * 100, 1) if i + k < n else None
    return {"i": i, "t": s["t"][i], "close": round(c[i]), "d20": fwd(20), "d60": fwd(60), "cost": (c[i] / low - 1) * 100,
            "broke": True if broke else (None if len(after) < 60 else False)}


def past_signals(s, f):
    """每個低點只算第一次反攻日。"""
    used, out = set(), []
    for i in range(len(s["c"])):
        if f["rally"][i] and f["low_at"][i] not in used:
            used.add(f["low_at"][i])
            out.append(_outcome(s, i, s["l"][f["low_at"][i]]))
    return out


def past_confirms(s, f):
    """每個低點只算一次：反攻之後，第一天收盤同時站回月線和季線（最晚看到低點後 120 天，中間再破底就重來）。"""
    c, low, rallied, out = s["c"], None, False, []
    for i in range(121, len(c)):
        if f["low_at"][i] == i and s["l"][i] / f["high"][i] - 1 <= DROP:
            low, rallied = i, False
        elif low is not None and i - low > 120:
            low = None
        elif low is not None:
            rallied = rallied or f["rally"][i]
            if rallied and c[i] > f["ma20"][i] and c[i] > f["ma60"][i]:
                out.append(_outcome(s, i, s["l"][low]))
                low = None
    return out


def _stat(vals):
    vals = [v for v in vals if v is not None]
    return {"n": len(vals), "avg": round(sum(vals) / len(vals), 1),
            "win": round(100 * sum(v > 0 for v in vals) / len(vals))} if vals else {"n": 0}


def track_record(s, f, sigs, confirms):
    """訊號出現後的結果，跟「同樣在大跌中隨便一天」和「任何一天」比。只跟任何一天比會高估，因為大跌之後本來就容易反彈。"""
    c, n = s["c"], len(s["c"])
    year = [time.gmtime(t).tm_year for t in s["t"]]
    fwd = lambda i, k: (c[i + k] / c[i] - 1) * 100 if i + k < n else None

    def signal(name, xs):
        judged = [x for x in xs if x["broke"] is not None]
        return {"name": name, "n": len(xs), "broke": round(100 * sum(x["broke"] for x in judged) / len(judged)) if judged else None,
                "cost": round(sum(x["cost"] for x in xs) / len(xs), 1) if xs else None, **{f"d{k}": _stat([x[f"d{k}"] for x in xs]) for k in (20, 60)}}

    def days(name, idx):
        return {"name": name, "n": None, "broke": None, "cost": None, **{f"d{k}": _stat([fwd(i, k) for i in idx]) for k in (20, 60)}}

    span = [i for i in range(121, n) if year[i] >= ERAS[0][1]]
    down = [i for i in span if s["l"][f["low_at"][i]] / f["high"][i] - 1 <= DROP]
    rows = [signal("帶量反攻（早）", sigs), signal("再站回月線和季線（晚）", confirms), days("大跌中隨便一天", down), days("任何一天", span)]
    eras = []
    for label, a, b in ERAS:
        inside = lambda i: a <= year[i] < b
        mine = [x for x in sigs if inside(x["i"])]
        eras.append({**signal(label, mine), "base60": _stat([fwd(i, 60) for i in down if inside(i)])})
    return {"rows": rows, "eras": eras}


def extra_evidence(high_day):
    """籌碼雷達資料庫裡的輔助觀察（沒有做過回測，只給參考）。沒有資料庫就回傳空的。"""
    if not RADAR_DB.exists():
        return []
    out = []
    try:
        con = sqlite3.connect(f"file:{RADAR_DB.as_posix()}?mode=ro", uri=True, timeout=5)
        try:
            days = [r[0] for r in con.execute("select distinct date from quotes order by date desc limit 25")][::-1]
            closes = {}
            for code, close in con.execute(
                    "select code, close from quotes where date >= ? and close > 0 and length(code) = 4 order by date", (days[0],)):
                closes.setdefault(code, []).append(close)
            above = lambda back: [a[-1 - back] > sum(a[len(a) - back - 20:len(a) - back]) / 20
                                  for a in closes.values() if len(a) >= 20 + back]
            now, before = above(0), above(5)
            if len(now) > 200:
                pct = lambda x: round(100 * sum(x) / len(x))
                out.append({"label": "站上月線的股票比例", "value": f"{pct(now)}%",
                            "note": f"5 天前 {pct(before)}%。低於 15% 通常是全面殺低", "date": days[-1]})
            m = dict(con.execute("select date, sum(fin_bal) from margin group by date"))
            keys = sorted(m)
            start = [k for k in keys if k >= high_day]
            if start and m[start[0]]:
                chg = (m[keys[-1]] / m[start[0]] - 1) * 100
                out.append({"label": "融資張數（從大盤高點至今）", "value": f"{chg:+.0f}%",
                            "note": "減得越多，代表散戶槓桿清得越乾淨", "date": keys[-1]})
            r = con.execute("""select sum(i.foreign_net * q.close) / 1e5, sum(i.trust_net * q.close) / 1e5, min(i.date), max(i.date)
                from inst i join quotes q on q.date = i.date and q.code = i.code
                where i.date in (select distinct date from inst order by date desc limit 5)""").fetchone()
            if r and r[0] is not None:
                out.append({"label": "近 5 天法人買賣超", "value": f"外資 {r[0]:+,.0f} 億",
                            "note": f"投信 {r[1]:+,.0f} 億", "date": r[3]})
        finally:
            con.close()
    except sqlite3.Error:
        pass
    return out


def index_levels(s):
    """大盤的壓力支撐，每個價位附上「過去離這麼遠時，20 個交易日內碰得到的比例」；另外給最近 120 天的日K 畫圖用。"""
    dates = [time.strftime("%Y-%m-%d", time.gmtime(t)) for t in s["t"]]
    out = market_levels.levels(s["o"], s["h"], s["l"], s["c"], s["v"], dates)
    since = next((i for i, d in enumerate(dates) if d >= f"{ERAS[0][1]}"), 0)
    for side, up in (("resistance", True), ("support", False)):
        for z in out[side]:
            z["touch"] = market_levels.touch_chance(s["h"], s["l"], s["c"], abs((z["low"] if up else z["high"]) - out["price"]) / out["atr"], up, since)
        out[f"hold_{side}"] = market_levels.HOLD[side]
    out["low60"] = round(min(s["l"][-LOW_WINDOW:]))
    out["bars"] = [[s["t"][i], *(round(s[k][i], 1) for k in "ohlc")] for i in range(max(0, len(dates) - 120), len(dates))]
    return out


def analyze(s, evidence=True, money=None):
    f = features(s, money)
    c, i = s["c"], len(s["c"]) - 1
    low_i, high = f["low_at"][i], f["high"][i]
    since_low, low = i - low_i, s["l"][low_i]
    drop_now, drop_max = c[i] / high - 1, low / high - 1
    after_low = range(low_i, i + 1)
    rallies = [j for j in after_low if f["rally"][j]]
    # 大漲但量沒跟上的日子：差一點點成立，特別講出來
    near = [j for j in after_low if RALLY_DAYS[0] <= j - low_i <= RALLY_DAYS[1] and c[j] / c[j - 1] - 1 > RALLY_PCT and j not in rallies]
    bias = [c[j] / f["ma20"][j] - 1 for j in range(max(0, i - 19), i + 1)]
    rsi_min = min(f["rsi"][max(0, i - 19):i + 1])
    up20, up60 = c[i] > f["ma20"][i], c[i] > f["ma60"][i]
    had_drop = drop_max <= DROP
    day = lambda j: time.strftime("%m/%d", time.gmtime(s["t"][j]))
    gap = lambda ma: f"月線 {ma:,.0f}" if ma == f["ma20"][i] else f"季線 {ma:,.0f}"
    need = lambda ma: f"{gap(ma)}，還差 {(ma / c[i] - 1) * 100:.1f}%" if c[i] <= ma else f"{gap(ma)}，已站上"
    steps = [
        {"name": "跌深", "ok": had_drop, "detail": f"從高點 {high:,.0f} 最多跌 {abs(drop_max) * 100:.0f}%"},
        {"name": "不再破底", "ok": had_drop and since_low >= 3,
         "detail": f"低點 {low:,.0f}（{day(low_i)}），已守住 {since_low} 天" if since_low else f"今天又創新低 {low:,.0f}"},
        {"name": "帶量反攻", "ok": bool(rallies),
         "detail": f"{day(rallies[0])} 漲 {(c[rallies[0]] / c[rallies[0] - 1] - 1) * 100:.1f}% 而且量增" if rallies
         else (f"{day(near[-1])} 漲 {(c[near[-1]] / c[near[-1] - 1] - 1) * 100:.1f}%，但量比前一天少" if near
               else "還沒出現（要單日漲 1.5% 以上，而且量比前一天大）")},
        {"name": "站回月線", "ok": had_drop and up20, "detail": need(f["ma20"][i])},
        {"name": "站回季線", "ok": had_drop and up60, "detail": need(f["ma60"][i])},
    ]
    sigs, confirms = past_signals(s, f), past_confirms(s, f)
    record = track_record(s, f, sigs, confirms)
    early, late = record["rows"][:2]
    if not had_drop:
        stage, title, text = "none", ("多頭格局，不用找底" if up60 else "回檔中，還不到大跌"), (
            f"大盤離高點 {abs(drop_now) * 100:.1f}%，近 60 天沒有跌超過 10%，底部訊號這時候不適用。")
    elif up60 and up20:
        stage, title, text = "trend", "已站回季線，趨勢轉多", (
            f"反彈已經走出來，過去走到這一步之後只有 {late['broke']}% 又跌破低點。順勢突破的個股訊號可以開始用。")
    elif rallies:
        stage, title, text = "signal", "底部訊號成立", (
            f"跌深之後出現帶量反攻，而且低點沒有再破。但過去大約 {early['broke']}% 後來又破底，最多先小量試單；"
            f"等站回月線和季線再加碼比較穩（那時只有 {late['broke']}% 又破底）。跌破低點 {low:,.0f} 就代表這次失敗，要停損。")
    elif since_low >= 3:
        stage, title, text = "watch", "止跌觀察中，還沒有底部訊號", (
            "已經幾天沒有破底，但還沒看到大漲又量增的一天，買盤還不夠積極。先觀察，不急著抄底。"
            + (f"{day(near[-1])} 只差量沒有跟上；過去不看量的結果差不多，不用把它當成很大的差別。" if near else ""))
    else:
        stage, title, text = "falling", "還在破底，沒有底部訊號", "低點還在往下移，這時候抄底等於接刀子，先等不再破底。"
    hi_i = max(range(max(0, i - 119), i + 1), key=lambda j: s["h"][j])
    surge, surges = surge_now(s, f, money or {}, hi_i), surge_record(s, f, sigs)
    if surge and stage == "none":
        surge["short"] = f"大盤沒有大跌，現在用不到（目前是平常的 {surge['today']} 倍）"
        surge["text"] = surge["short"] + "。"
    if surge and surge["fresh"] and stage in ("watch", "falling"):
        stage, title = "panic", "0050 低點爆量，可能接近底部"
        text = ("大盤創新低時 0050 成交值衝高，通常是恐慌賣壓集中出來。過去這種日子之後的表現比較好，但常常早到，"
                "後面還可能再跌一段。先當成提醒，等不再破底、帶量反攻再確認。")
    elif surge and stage == "signal" and near_surge(f, rallies[0]):
        text += "這次低點附近 0050 也有爆量，過去這種反攻的表現比沒爆量的好。"
    last = sigs[-1] if sigs else None
    if stage in ("watch", "falling", "panic") and last and i - last["i"] <= 60 and last["broke"]:
        text += f"（{day(last['i'])} 出現過一次底部訊號，但後來又跌破低點，那次是失敗的。）"
    out = {
        "stage": stage, "title": title, "text": text, "t": s["t"][i], "close": round(c[i], 2),
        "chg": round((c[i] / c[i - 1] - 1) * 100, 2), "high": round(high), "low": round(low), "low_t": s["t"][low_i],
        "drop_now": round(drop_now * 100, 1), "drop_max": round(drop_max * 100, 1), "steps": steps,
        "rsi": round(f["rsi"][i]), "rsi_min": round(rsi_min), "bias": round(bias[-1] * 100, 1), "bias_min": round(min(bias) * 100, 1),
        "chart": [[s["t"][j], round(c[j]), round(f["ma20"][j]), round(f["ma60"][j])] for j in range(max(60, i - 119), i + 1)],
        "past": [{k: v for k, v in x.items() if k not in ("i", "cost")} for x in sigs[-12:]][::-1],
        "record": record, "surge": surge, "surge_record": surges, "levels": index_levels(s), "evidence": [],
    }
    if evidence:
        out["evidence"] = extra_evidence(time.strftime("%Y-%m-%d", time.gmtime(s["t"][hi_i])))
    return out


def get_market_bottom():
    try:
        money = fetch_e50_money()
    except Exception:  # 抓不到 0050 時，其他步驟照樣能看
        money = {}
    return analyze(fetch_index(), money=money)
