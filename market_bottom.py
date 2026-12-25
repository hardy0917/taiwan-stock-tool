"""
大盤底部訊號：把「跌深 → 不再破底 → 帶量反攻 → 站回月線 → 站回季線」拆成一步一步的檢查，
告訴使用者現在走到哪一步，而不是猜「這裡就是底」。

核心訊號是「帶量反攻日」：大跌後，從 60 天低點算起第 4～15 個交易日之間，有一天大漲 1.5% 以上，
而且成交量比前一天大。這個條件每次都拿全部歷史重算一遍，過去出現後 20／60 天的結果、
之後又破底的比例都會列出來；2003～2011 和 2012 以後分開算，因為兩段的結果差很多。

只用標準函式庫；大盤日K 來自 Yahoo（2003 年以前沒有成交量，不列入統計）。
"""
import sqlite3
import time

import signals as sg
from app_core import BASE_DIR, fetch_json

RADAR_DB = BASE_DIR / "radar" / "data" / "cache.db"
DROP = -0.10          # 從 120 天高點算起，跌超過這麼多才算「大跌」
LOW_WINDOW = 60       # 低點取近 60 個交易日
RALLY_DAYS = (3, 15)  # 低點之後第幾天到第幾天的反攻才算數（太早多半只是跌深反彈）
RALLY_PCT = 0.015
ERAS = (("2003～2011 年", 2003, 2012), ("2012 年以後", 2012, 2100))


def fetch_index():
    data = fetch_json("https://query1.finance.yahoo.com/v8/finance/chart/%5ETWII?interval=1d&range=30y", ttl=300)
    s = sg.series_from_yahoo(data["chart"]["result"][0])
    s["k"] = [1.0] * len(s["c"])
    n = sg.confirmed_count(s, "1d")
    return {k: a[:n] for k, a in s.items()}


def features(s):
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
        and c[i] / c[i - 1] - 1 > RALLY_PCT and v[i] > v[i - 1] > 0 for i in range(n)]
    return f


def past_signals(s, f):
    """每個低點只算第一次反攻日。held＝之後 60 天內有沒有跌破訊號當時的低點。"""
    c, l, n, used, out = s["c"], s["l"], len(s["c"]), set(), []
    for i in range(n):
        if not f["rally"][i] or f["low_at"][i] in used:
            continue
        used.add(f["low_at"][i])
        after = l[i + 1:i + 61]
        broke = bool(after) and min(after) < l[f["low_at"][i]]
        fwd = lambda k: round((c[i + k] / c[i] - 1) * 100, 1) if i + k < n else None
        out.append({"i": i, "t": s["t"][i], "close": round(c[i]), "d20": fwd(20), "d60": fwd(60),
                    "broke": True if broke else (None if len(after) < 60 else False)})
    return out


def _stat(vals):
    vals = [v for v in vals if v is not None]
    return {"n": len(vals), "avg": round(sum(vals) / len(vals), 1),
            "win": round(100 * sum(v > 0 for v in vals) / len(vals))} if vals else {"n": 0}


def track_record(s, sigs):
    c, out = s["c"], []
    year = [time.gmtime(t).tm_year for t in s["t"]]
    for label, a, b in ERAS:
        mine = [x for x in sigs if a <= year[x["i"]] < b]
        row = {"era": label, "n": len(mine), "broke": sum(x["broke"] is True for x in mine),
               "judged": sum(x["broke"] is not None for x in mine)}
        for k in (20, 60):
            row[f"d{k}"] = _stat([x[f"d{k}"] for x in mine])
            row[f"base{k}"] = _stat([(c[i + k] / c[i] - 1) * 100 for i in range(len(c) - k) if a <= year[i] < b])
        out.append(row)
    return out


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


def analyze(s, evidence=True):
    f = features(s)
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
    if not had_drop:
        stage, title, text = "none", ("多頭格局，不用找底" if up60 else "回檔中，還不到大跌"), (
            f"大盤離高點 {abs(drop_now) * 100:.1f}%，近 60 天沒有跌超過 10%，底部訊號這時候不適用。")
    elif up60 and up20:
        stage, title, text = "trend", "已站回季線，趨勢轉多", "反彈已經走出來，順勢突破的個股訊號可以開始用。"
    elif rallies:
        stage, title, text = "signal", "底部訊號成立", (
            "跌深之後出現帶量反攻，而且低點沒有再破。可以分批試單；跌破低點就代表這次訊號失敗，要停損。")
    elif since_low >= 3:
        stage, title, text = "watch", "止跌觀察中，還沒有底部訊號", (
            "已經幾天沒有破底，但還沒看到大漲又量增的一天，買盤還不夠積極。先觀察，不急著抄底。")
    else:
        stage, title, text = "falling", "還在破底，沒有底部訊號", "低點還在往下移，這時候抄底等於接刀子，先等不再破底。"
    sigs = past_signals(s, f)
    last = sigs[-1] if sigs else None
    if stage in ("watch", "falling") and last and i - last["i"] <= 60 and last["broke"]:
        text += f"（{day(last['i'])} 出現過一次底部訊號，但後來又跌破低點，那次是失敗的。）"
    out = {
        "stage": stage, "title": title, "text": text, "t": s["t"][i], "close": round(c[i], 2),
        "chg": round((c[i] / c[i - 1] - 1) * 100, 2), "high": round(high), "low": round(low), "low_t": s["t"][low_i],
        "drop_now": round(drop_now * 100, 1), "drop_max": round(drop_max * 100, 1), "steps": steps,
        "rsi": round(f["rsi"][i]), "rsi_min": round(rsi_min), "bias": round(bias[-1] * 100, 1), "bias_min": round(min(bias) * 100, 1),
        "chart": [[s["t"][j], round(c[j]), round(f["ma20"][j]), round(f["ma60"][j])] for j in range(max(60, i - 119), i + 1)],
        "past": [{k: v for k, v in x.items() if k != "i"} for x in sigs[-12:]][::-1],
        "record": track_record(s, sigs), "evidence": [],
    }
    if evidence:
        hi_i = max(range(max(0, i - 119), i + 1), key=lambda j: s["h"][j])
        out["evidence"] = extra_evidence(time.strftime("%Y-%m-%d", time.gmtime(s["t"][hi_i])))
    return out


def get_market_bottom():
    return analyze(fetch_index())
