"""
大盤預測：下一個交易日加權指數會漲還是跌、大概多少，以及 5／10／20 天內可能落在哪個範圍。

三個時間點各用一種資料，愈晚愈準（係數、過去成績都在 forecast_model.json）：
  清晨    美股收盤（費半、標普 500、台積電 ADR），夜盤報價抓不到時才用
  開盤前  台指期夜盤收盤（05:00）
  08:45  台指期日盤開盤
算法就是一條直線：預估漲跌 ＝ 係數 × 期貨漲跌 ＋ 常數。樹模型、類神經網路、多加昨天走勢都沒有更準。

5／10／20 天的方向試過很多方法（包含 Kronos 模型 48 種設定），都沒有穩定贏過「一直猜漲」，
所以只給範圍：用近 5、20、60 天的波動和 VIX 估會動多大。

預測很準，不代表可以拿來賺錢：期貨 08:45 開盤時價格已經反映了這些消息，照著預測在開盤買賣，
過去平均每天賺不到交易成本。這件事要寫在畫面上。

只用標準函式庫。怎麼測的見 ARCHITECTURE.md「大盤預測」。
"""
import json
import math
import time

import market_bottom
import market_data
from app_core import BASE_DIR, fetch_json

MODEL_FILE = BASE_DIR / "forecast_model.json"
MODEL = json.loads(MODEL_FILE.read_text(encoding="utf-8")) if MODEL_FILE.exists() else {}  # 沒有這個檔時只有這個畫面不能用
US = (("^SOX", "費城半導體"), ("^GSPC", "標普 500"), ("TSM", "台積電 ADR"))
TW = 8 * 3600
HISTORY_DAYS = 60


def _day(ts, offset=TW):
    return time.strftime("%Y-%m-%d", time.gmtime(ts + offset))


def _hm(ts):
    return time.strftime("%m/%d %H:%M", time.gmtime(ts + TW))


def _closes(symbol, now):
    """美股日K 收盤，[(當地日期, 收盤)]，由舊到新，還沒收盤（當地 16:00）的那一天不算。"""
    r = fetch_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol.replace('^', '%5E')}?interval=1d&range=1mo", ttl=600)["chart"]["result"][0]
    offset = r["meta"].get("gmtoffset") or 0
    closed = lambda t: now + offset >= (t + offset) // 86400 * 86400 + 16.1 * 3600
    return [(_day(t, offset), c) for t, c in zip(r["timestamp"], r["indicators"]["quote"][0]["close"]) if c and closed(t)]


def _us_moves(prev_day, target, now):
    """台股上次收盤（prev_day）到 target 開盤前，美股漲跌多少。中間沒有新的美股收盤就是 None。"""
    out = []
    for symbol, name in US:
        rows = _closes(symbol, now)
        before = [r for r in rows if r[0] < prev_day]
        after = [r for r in rows if prev_day <= r[0] < target]
        out.append({"name": name, "day": after[-1][0], "pct": (after[-1][1] / before[-1][1] - 1) * 100} if before and after else None)
    return out if all(out) else None


def _guess(stage, xs):
    """xs：漲跌幅（%）。回傳預估漲跌幅（%）。"""
    m = MODEL["stages"][stage]
    return sum(a * x for a, x in zip(m["coef"], xs)) + m["intercept"]


def _confidence(stage, pct):
    """過去預測幅度差不多大的時候，猜對的比例。"""
    return next(b for b in MODEL["stages"][stage]["buckets"] if abs(pct) < b["below"])


def _ranges(s, vix):
    """5／10／20 個交易日後，八成機會落在哪個範圍（漲跌幅 %）。"""
    o, h, l, c = (s[k][-61:] for k in "ohlc")
    rv = [((c[i] / c[i - 1] - 1) ** 2 + math.log(h[i] / l[i]) ** 2 / (4 * math.log(2))) / 2 for i in range(1, len(c))]
    x = [1.0] + [math.log(max(1e-7, sum(rv[-n:]) / n)) for n in (1, 5, 20, 60)] + [math.log((vix / 100) ** 2 / 252)]
    out = []
    for m in MODEL["ranges"]:
        sigma = math.exp(sum(a * b for a, b in zip(m["coef"], x)) / 2) * 100
        out.append({"days": m["days"], "low": round(m["q"][0] * sigma, 1), "high": round(m["q"][1] * sigma, 1), "cover": m["cover"]})
    return out


def _futures_history():
    """最近幾個月每個交易日的 (夜盤漲跌 %, 日盤開盤漲跌 %)，都跟前一天的結算價比。FinMind 每天傍晚更新。"""
    url = ("https://api.finmindtrade.com/api/v4/data?dataset=TaiwanFuturesDaily&data_id=TX&start_date=" + _day(time.time() - 100 * 86400))
    rows = [r for r in fetch_json(url, ttl=3600)["data"] if "/" not in r["contract_date"] and r["volume"] > 0]
    settle = {(r["date"], r["contract_date"]): r["settlement_price"] or r["close"] for r in rows if r["trading_session"] == "position"}
    main = {}
    for r in rows:  # 每個時段取成交量最大的合約
        k = (r["date"], r["trading_session"])
        if k not in main or r["volume"] > main[k]["volume"]:
            main[k] = r
    days, out = sorted({d for d, _ in settle}), {}
    for before, day in zip(days, days[1:]):
        xs = []
        for session, field in (("after_market", "close"), ("position", "open")):
            r = main.get((day, session))
            base = r and settle.get((before, r["contract_date"]))
            xs.append((r[field] / base - 1) * 100 if base else None)
        out[day] = xs
    return out


def _history(s):
    """最近的每日預測和實際結果。係數固定，所以模型日期之後的每一天都是沒看過的考題。"""
    dates, c, out = [_day(t, 0) for t in s["t"]], s["c"], []
    moves = _futures_history()
    for i in range(max(1, len(c) - HISTORY_DAYS), len(c)):
        night, start = moves.get(dates[i], (None, None))
        if start is None:
            continue
        real = (c[i] / c[i - 1] - 1) * 100
        p = {k: round(_guess(k, [x]), 2) if x is not None else None for k, x in (("night", night), ("open", start))}
        out.append({"date": dates[i], **p, "real": round(real, 2)})
    return out


def _now_state(s, now):
    """現在該預測哪一天、用哪一種資料。"""
    try:
        q = market_data.fetch_txf_quote()
        f, idx = q["txf"], q["taiex"]
        *nights, (start, end) = sorted(f["windows"])
        target = _day(start)
        prev = idx["ref"] if _day(idx["ts"]) >= target else idx["price"]
        out = {"target": target, "prev_close": prev, "stage": None, "note": None}
        if _day(idx["ts"]) == target and idx["price"]:
            out["actual"] = {"price": idx["price"], "pct": round((idx["price"] / prev - 1) * 100, 2), "done": now >= end}
        if f["ts"] >= start and f["open"]:
            out.update(stage="open", xs=[(f["open"] / f["ref"] - 1) * 100], at=_hm(start))
        elif nights and f["ts"] >= nights[0][0]:
            out.update(stage="night", xs=[f["change_pct"]], at=_hm(f["ts"]))
            if now < nights[-1][1]:
                out["live"] = True
                out["note"] = "夜盤還沒收，數字會一直變，清晨 5 點以後才算數。"
        return out
    except Exception:  # 期貨報價抓不到：下一個上班日當作目標，美股收盤後才有得猜
        last = _day(s["t"][-1], 0)
        t = now + TW
        while _day(t, 0) <= last or time.gmtime(t).tm_wday > 4 or (_day(t, 0) == _day(now) and time.gmtime(t).tm_hour >= 14):
            t += 86400
        return {"target": _day(t, 0), "prev_close": s["c"][-1], "stage": None, "note": "期貨報價暫時抓不到，先用美股收盤估，準度比較低。"}


def get_forecast(now=None):
    now = now or time.time()
    s = market_bottom.fetch_index()
    out = _now_state(s, now)
    try:
        us = _us_moves(max(d for d in (_day(t, 0) for t in s["t"]) if d < out["target"]), out["target"], now)
    except Exception:
        us = None
    if out["stage"] is None and out["note"]:
        if us:
            out.update(stage="us", xs=[u["pct"] for u in us], at="美股收盤")
        else:
            out["note"] = "期貨報價暫時抓不到，稍後會自動再試。"
    out["us"] = us and [{**u, "pct": round(u["pct"], 2)} for u in us]
    if out["stage"]:
        m, pct = MODEL["stages"][out["stage"]], _guess(out["stage"], out["xs"])
        r = [s["c"][i] / s["c"][i - 1] - 1 for i in range(len(s["c"]) - 20, len(s["c"]))]
        vol = math.sqrt(sum((x - sum(r) / 20) ** 2 for x in r) / 19) * 100
        lo, hi = (pct + q * vol for q in m["q"])
        b = _confidence(out["stage"], pct)
        price = lambda p: round(out["prev_close"] * (1 + p / 100))
        out.update(pct=round(pct, 2), level=price(pct), low=price(lo), high=price(hi), low_pct=round(lo, 2), high_pct=round(hi, 2),
                   hit=b["hit"], unclear=b["unclear"], x=round(out["xs"][0], 2))
    out.pop("xs", None)
    try:
        vix = _closes("^VIX", now)[-1][1]
        out["ranges"] = _ranges(s, vix)
        out["base"] = {"date": _day(s["t"][-1], 0), "close": round(s["c"][-1])}
    except Exception:
        out["ranges"] = []
    try:
        out["history"] = _history(s)
    except Exception:
        out["history"] = []
    return {**out, "stages": [{"key": k, **{f: MODEL["stages"][k][f] for f in ("name", "when", "record")}} for k in ("us", "night", "open")],
            "kronos": MODEL["kronos"], "tested": MODEL["tested"]}
