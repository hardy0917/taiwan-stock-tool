"""
今日進場訊號：每天收盤後把全市場股票掃一遍，列出日K 剛出現做多進場訊號的股票。

分兩步，才能又快又跟個股頁一致：
1. 初篩：用本機的全市場收盤行情（daily_store）把規則條件放寬一點，從約 2,000 檔挑出幾十檔候選。
2. 確認：候選股再用 signals.py（個股走勢圖那一套，5 年還原股價）重算一次，它說有訊號才列出來。
   所以清單上的每一檔，點進去看到的一定是同一個結論。

只列「平均每天成交 5,000 萬以上」的股票，因為規則只在這個範圍回測過（見 signal_backtest.py）。
在自己的背景執行緒裡跑，網頁只讀結果；結果存在 scan_data/result.json，重開伺服器不用重算。
"""
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import daily_store
import signals as sg
from app_core import atomic_write_json

RESULT_FILE = daily_store.DATA_DIR / "result.json"
MIN_AMOUNT = 5e7       # 跟 signal_backtest.MIN_AMOUNT["1d"] 一樣
RECENT_BARS = 5        # 「最近進場、還在進行」往回看幾個交易日
CHECK_EVERY = 900      # 每 15 分鐘看一次有沒有新的收盤資料
REBOUND = next(r["name"] for r in sg.RULES["1d"] if r["id"] == "rebound")
VERSION = 1            # 規則或輸出格式改了就加一，舊結果會重算

_state = {"status": "preparing", "message": "", "result": None}
_lock = threading.Lock()


def _set(**kw):
    with _lock:
        _state.update(kw)


# ---------- 第一步：初篩 ----------

def _series(rows, adjusted):
    """資料庫的列 → 指標用的序列。adjusted：參考價跟前一天收盤對不上的那天（除權息、減資）把之前的
    股價一起調整；證交所除息日沒有參考價，先當作那天沒漲跌，誤差由第二步用正式的還原價修正。"""
    n = len(rows)
    k = [1.0] * n
    if adjusted:
        f = 1.0
        for i in range(n - 1, 0, -1):
            k[i] = f
            prev, ref, close = rows[i - 1][5], rows[i][6], rows[i][5]
            base = close if ref is None else ref
            if abs(base - prev) > 1e-6:
                f *= base / prev
        k[0] = f
    s = {x: [r[j] * q for r, q in zip(rows, k)] for x, j in (("o", 2), ("h", 3), ("l", 4), ("c", 5))}
    s["v"] = [r[7] for r in rows]
    return s


def loose_hit(s, i, ind, rule):
    """比正式規則鬆一點的條件：寧可多挑幾檔讓第二步刷掉，也不要漏掉。"""
    if rule == "rebound":
        r = ind["rsi"]
        return r[i - 1] <= 34 and r[i] >= 27
    ma, c = ind["ma60"], s["c"][i]
    return (ma[i - 10] is not None and ind["hh"][i] is not None and ind["vr"][i] is not None
            and c > ma[i] * 0.98 and ma[i] > ma[i - 10] * 0.99 and c > ind["hh"][i] * 0.97 and ind["vr"][i] > 1.2)


def prefilter(data, latest, rules_on, look=RECENT_BARS + 1):
    """回傳 (候選代號, 符合成交金額門檻的檔數)。rules_on：最近每個交易日要看哪些規則。"""
    out, active = [], 0
    for code, rows in data.items():
        if len(rows) < sg.WARMUP + 5 or rows[-1][0] != latest:
            continue
        if sum(r[8] for r in rows[-20:]) / 20 < MIN_AMOUNT:
            continue
        active += 1
        variants = [_series(rows, False)]
        if any(abs((b[6] if b[6] is not None else b[5]) - a[5]) > 1e-6 for a, b in zip(rows[-90:], rows[-89:])):
            variants.append(_series(rows, True))
        n = len(rows)
        for s in variants:
            ind = sg.indicators(s)
            if any(loose_hit(s, i, ind, rule) for i in range(n - look, n) for rule in rules_on.get(rows[i][0], ("breakout", "rebound"))):
                out.append(code)
                break
    return out, active


def load_industries():
    """籌碼雷達的產業別（上市、上櫃都有）。沒有就回傳空的，網頁改用月營收資料裡的產業別。"""
    try:
        con = sqlite3.connect(f"{daily_store.RADAR_DB.as_uri()}?mode=ro", uri=True, timeout=5)
        try:
            return dict(con.execute("SELECT code, industry FROM industry"))
        finally:
            con.close()
    except sqlite3.Error:
        return {}


# ---------- 第二步：用個股頁那一套確認 ----------

def confirm(code, rows, latest, mkt_table):
    """回傳一列結果；沒有訊號回傳 None；資料對不上最新一天就丟例外，下次再試。"""
    s = sg.load_series(code, "1d")
    if not s:
        raise RuntimeError("沒有歷史資料")
    d = sg.analyze("1d", s, None, mkt_table)
    if "status" not in d:
        return None
    if time.strftime("%Y-%m-%d", time.gmtime(d["last_t"])) < latest:
        raise RuntimeError("歷史資料還沒更新到最新一天")
    st, last = d["status"], rows[-1]
    if st["state"] == "entry":
        group = "new"
    elif st["state"] in ("hold", "exit") and st["bars"] <= RECENT_BARS:
        group = "recent"
    else:
        return None
    base = last[6] if last[6] is not None else rows[-2][5]
    return {"code": code, "name": last[1], "group": group, "state": st["state"], "rule": st["rule"], "since": st["since"],
            "close": last[5], "chg": round((last[5] / base - 1) * 100, 2), "amount": round(sum(r[8] for r in rows[-20:]) / 20 / 1e8, 2),
            "limit_up": last[5] == last[3] and last[5] / base > 1.095,
            "entry": st["entry"], "stop": st["stop"], "target": st.get("target"),
            "risk": round((1 - st["stop"] / last[5]) * 100, 1), "pct": st.get("pct"), "trend": st["trend"],
            "record": {k: d["record"].get(k) for k in ("n", "win", "avg")}}


def run_scan(latest):
    data = daily_store.load_all()
    mkt = sg.load_market()
    table = sg.market_context(mkt) if mkt else {}
    if not table:
        raise RuntimeError("抓不到加權指數")
    dates = sorted({r[0] for rows in list(data.values())[:50] for r in rows})[-(RECENT_BARS + 1):]
    ups = sg.align([sg.day_number(d) for d in dates], table, False)
    rules_on = {d: ("breakout",) if up else ("rebound",) for d, up in zip(dates, ups)}
    codes, active = prefilter(data, latest, rules_on)
    rows, failed, done = [], [], 0

    def one(code):
        for wait in (0, 3):
            time.sleep(wait)
            try:
                return code, confirm(code, data[code], latest, table), None
            except Exception as e:
                err = e
        return code, None, err

    with ThreadPoolExecutor(max_workers=3) as pool:
        for code, row, err in pool.map(one, codes):
            done += 1
            _set(message=f"確認候選股票 {done}/{len(codes)}")
            if err is not None:
                failed.append(code)
            elif row:
                rows.append(row)
    if codes and len(failed) > len(codes) / 2:
        raise RuntimeError(f"歷史股價大多抓不到（{len(failed)}/{len(codes)}）")
    industries = load_industries()
    for r in rows:
        r["industry"] = industries.get(r["code"], "")
    rows.sort(key=lambda r: -r["amount"])
    return {"version": VERSION, "date": latest, "generated": time.time(), "market_up": bool(ups[-1]),
            "scanned": active, "candidates": len(codes), "failed": failed,
            "new": [r for r in rows if r["group"] == "new"], "recent": [r for r in rows if r["group"] == "recent"]}


# ---------- 背景執行 ----------

def refresh():
    """有新的收盤資料（或上次有股票沒確認到）才重掃。"""
    latest = daily_store.sync(lambda done, total: _set(message=f"準備全市場日K {done}/{total} 天"))
    cur = _state["result"]
    fresh = cur and cur["version"] == VERSION and cur["date"] == latest
    if fresh and not (cur["failed"] and time.time() - cur["generated"] > 1800):
        _set(status="ready", message="")
        return
    result = run_scan(latest)
    _set(status="ready", message="", result=result)
    atomic_write_json(RESULT_FILE, result)


def _loop():
    import signal_track  # 它要用這裡的初篩，放在最上面會互相 import
    while True:
        try:
            refresh()
        except Exception as e:
            print(f"[signal_scan] 這次沒有更新成功，稍後再試: {e}")
            _set(status="ready" if _state["result"] else "error", message=str(e))
        if _state["result"]:
            signal_track.safe_update(_state["result"])
        time.sleep(CHECK_EVERY)


def start():
    try:
        saved = json.loads(RESULT_FILE.read_text(encoding="utf-8"))
        if saved.get("version") == VERSION:
            _set(status="ready", result=saved)
    except (OSError, ValueError):
        pass
    threading.Thread(target=_loop, daemon=True, name="signal_scan").start()


def add_e50(scan, surge):
    """超跌反彈的股票標上「訊號出現時，是不是在 0050 低點爆量後 20 天內」。只是標示，不影響名單。
    surge：market_bottom 算好的結果；標示看的是訊號那天，也就是進場日的前一個交易日。"""
    windows = (surge or {}).get("windows") or []
    at = {w[0]: i for i, w in enumerate(windows)}
    for r in scan.get("new", []) + scan.get("recent", []):
        if r["rule"] != REBOUND:
            continue
        day = scan["date"] if r["group"] == "new" else time.strftime("%Y-%m-%d", time.gmtime(r["since"]))
        i = at.get(day, -1) - (r["group"] != "new")
        r["e50"] = windows[i][1] if i >= 0 else None
    if scan.get("date") in at:
        _, ok, last, ago = windows[at[scan["date"]]]
        scan["e50"] = {"ok": ok, "last": last, "ago": ago, "days": surge["window_days"]}


def get_scan():
    with _lock:
        out = {"status": _state["status"], "message": _state["message"]}
        result = _state["result"]
    if result:
        out.update({k: v for k, v in result.items() if k != "version"})
    out["rules"] = (sg.load_stats().get("rules") or {}).get("1d")
    return out
