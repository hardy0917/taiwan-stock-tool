"""
名單成績追蹤：把「今日進場訊號」每天的名單記下來，之後自動算每一檔賺還是賠。

- 記下來的名單不會再改，連出場規則也一起存。以後就算改了規則，舊名單還是照當初的規則結算。
- 進出場跟走勢圖同一套（signals.walk）：隔天開盤買進，照規則停損、停利，扣掉來回成本。
- 對照組「同期隨便買」：同一天開盤，把當時符合成交金額門檻的股票每檔都買一樣多，抱到同一天。
- 還沒出場的也用最新收盤算進平均。停損的通常比較早出場，只算已經出場的會比實際差。
- 隔天一開盤就鎖漲停、整天只有一個價位的，當作買不到，不算成績。
- 超跌反彈另外標上「訊號那天是不是在 0050 低點爆量後 20 天內」（e50），兩組成績分開算。只是分組，不影響名單和進出場。

分成兩組，不能混在一起看：
  live  開始追蹤那天以後。規則先定好才發生的行情，這才算驗證。中間網站沒開的日子，下次打開會補記。
  past  開始之前往回補 60 天，讓頁面一開始就有東西看；規則就是看過那段行情才定的，不能當證明。

存在 scan_data/track.json。quotes.db 刪掉可以重抓，這個檔刪掉就沒有了。
"""
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import daily_store
import market_bottom
import signal_scan
import signals as sg

FILE = daily_store.DATA_DIR / "track.json"
BACKFILL_DAYS = 60
UNIT = 10000            # 累計損益用「每檔買 1 萬元」來算
COST = sg.TIMEFRAMES["1d"]["cost"]
MIN_BARS = sg.WARMUP + 5
RETRY, MAX_TRIES = 1800, 5     # 有股票沒抓到時隔 30 分鐘再試，試 5 次就算了
SPAN = 30               # 同一段時間的訊號會一起漲跌，每 30 天併成一組（跟 signal_backtest.CLUSTER 一樣）
LABEL_DAYS = 5          # 標示在最近幾個交易日內還會更新（剛收盤時 0050 成交值可能還不完整），之後就固定
MIN_PICKS, MIN_SPANS = 30, 4   # 少於 30 筆、或還不到 4 組就不下結論

_lock = threading.Lock()
_state = {"message": "", "error": "", "report": None}
_retry = {"at": 0.0}


def _set(**kw):
    with _lock:
        _state.update(kw)


# ---------- 檔案 ----------

def load():
    """讀不到檔案是第一次使用；檔案壞掉要丟例外，不能當成空的然後蓋掉。"""
    if not FILE.exists():
        return None
    return json.loads(FILE.read_text(encoding="utf-8"))


def save(book):
    tmp = FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(book, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, FILE)


# ---------- 記名單 ----------

def _pick(day, code, name, industry, rule, recorded):
    return {"date": day, "code": code, "name": name, "industry": industry, "rule": rule["name"],
            "exit_rule": rule["exit"], "recorded": recorded, "state": "wait"}


def record(book, scan):
    """把掃描出來的新訊號記下來；已經有的不動。"""
    have = {(p["date"], p["code"]) for p in book["picks"]}
    rules = {r["name"]: r for r in sg.RULES["1d"]}
    book["days"].setdefault(scan["date"], scan["generated"])
    for r in scan["new"]:
        if (scan["date"], r["code"]) not in have:
            book["picks"].append(_pick(scan["date"], r["code"], r["name"], r.get("industry", ""), rules[r["rule"]], scan["generated"]))


def _active(rows, i):
    """第 i 天當時符不符合掃描範圍（跟 signal_scan.prefilter 同一個門檻）。"""
    return i >= MIN_BARS - 1 and sum(r[8] for r in rows[i - 19:i + 1]) / 20 >= signal_scan.MIN_AMOUNT


def loose_dates(rows, wanted, market):
    """用本機行情先挑出「可能有訊號」的日子，不用每一檔都去抓 5 年股價。"""
    idx = [i for i, r in enumerate(rows) if r[0] in wanted and _active(rows, i)]
    if not idx:
        return set()
    out = set()
    for adjusted in (False, True):
        s = signal_scan._series(rows, adjusted)
        ind = sg.indicators(s)
        out |= {rows[i][0] for i in idx if signal_scan.loose_hit(s, i, ind, "breakout" if market[rows[i][0]] else "rebound")}
    return out


def long_trades(s, ind, table):
    """整段歷史的做多訊號，跟走勢圖一樣：手上有部位時不會再進場。"""
    days = [sg._day(t) for t in s["t"]]
    conds = sg.build_conditions("1d", s, ind, None, sg.align(days, table, False))
    flags = {rid: sg.signal_flags(c) for rid, c in conds.items()}
    return sg.simulate(s, ind, flags, [r for r in sg.RULES["1d"] if r["side"] > 0])


# ---------- 算賺賠 ----------

def _iso(t):
    return time.strftime("%Y-%m-%d", time.gmtime(t))


def load_prices(code, latest, traded):
    """某檔到 latest 為止、已經收完的日K。traded：那天有沒有成交（停牌就不要求最新一天要有資料）。"""
    s = sg.load_series(code, "1d", cached=False)
    if not s:
        raise RuntimeError("沒有歷史資料")
    end = sg.day_number(latest)
    n = min(sg.confirmed_count(s, "1d"), sum(sg._day(t) <= end for t in s["t"]))
    if not n or (traded and sg._day(s["t"][n - 1]) < end):
        raise RuntimeError("歷史資料還沒更新到最新一天")
    return {k: a[:n] for k, a in s.items()}


def settle(p, s, ind):
    """照進場當時存下來的規則，把這一筆走到最新一天。"""
    day = sg.day_number(p["date"])
    i = next((j for j in range(len(s["t"]) - 1, -1, -1) if sg._day(s["t"][j]) == day), None)
    if i is None:
        raise RuntimeError("找不到訊號那天的股價")
    t = sg.walk(s, ind, i, 1, p["exit_rule"])
    e, n, c, k = t["entry"], len(s["c"]), s["c"], s["k"]
    if e >= n:
        return
    p["entry_date"] = _iso(s["t"][e])
    if s["h"][e] == s["l"][e] and s["o"][e] / c[i] > 1.09:
        p.update(state="nofill", path=[])
        return
    end = t["exit"] if t["exit"] is not None else n - 1
    net = lambda price: round((price / t["px"] - 1 - COST) * 100, 2)
    path = [[_iso(s["t"][j]), net(c[j])] for j in range(e, end + 1)]
    p["entry"] = round(t["px"] / k[e], 2)
    if t["exit"] is not None:
        path[-1][1] = net(t["exit_px"])
        p.update(state="done", exit_date=path[-1][0], price=round(t["exit_px"] / k[end], 2), why=t["why"])
    else:
        p.update(state="open", price=round(c[end] / k[end], 2), why=t["pending"], stop=sg.round_tick(t["stop"]))
    p["pct"], p["bars"] = path[-1][1], end - e + 1
    old = {x[0]: x[2] for x in p.get("path", [])}
    p["path"] = [x + [old.get(x[0])] for x in path]


def add_baseline(picks, data):
    """每一筆配上「同期隨便買」：path 的第三格。"""
    need = {}
    for p in picks:
        if p["state"] in ("open", "done"):
            need.setdefault((p["date"], p["entry_date"]), []).append(p)
    sums = {key: {} for key in need}
    for rows in data.values():
        at = {r[0]: i for i, r in enumerate(rows)}
        s = None
        for (day, entry), acc in sums.items():
            i, e = at.get(day), at.get(entry)
            if i is None or e is None or not _active(rows, i):
                continue
            s = s or signal_scan._series(rows, True)
            for j in range(e, len(rows)):
                a = acc.setdefault(rows[j][0], [0.0, 0])
                a[0] += s["c"][j] / s["o"][e] - 1
                a[1] += 1
    for key, group in need.items():
        avg = {d: round((a / n - COST) * 100, 2) for d, (a, n) in sums[key].items() if n >= 30}
        for p in group:
            for x in p["path"]:
                x[2] = avg.get(x[0], x[2])
            if p["state"] == "done" and p["why"] == "跌破月線" and len(p["path"]) > 1:
                p["path"][-1][2] = p["path"][-2][2]  # 開盤就賣掉了，對照組也只算到前一天收盤
            p["base"] = p["path"][-1][2]


def label(book):
    """標上 e50：True 符合、False 不符合、None 還不知道。回傳有沒有改到。"""
    recent = set(sorted(book["days"])[-LABEL_DAYS:])
    todo = [p for p in book["picks"] if p["rule"] == signal_scan.REBOUND and (p.get("e50") is None or p["date"] in recent)]
    if not todo:
        return False
    try:
        windows = market_bottom.get_surge_windows()
    except Exception as e:
        print(f"[signal_track] 0050 標示稍後再補: {e}")
        return False
    changed = False
    for p in todo:
        ok = windows.get(p["date"], (None,))[0]
        if ok is not None and p.get("e50") != ok:
            p["e50"] = ok
            changed = True
    return changed


# ---------- 成績 ----------

def _mean(a):
    return sum(a) / len(a) if a else None


def _r(x):
    return None if x is None else round(x, 2)


def verdict(rows):
    """few 還太早、beat 明顯贏、maybe 贏但可能是運氣、lose 沒有贏。
    不能一筆一筆當獨立的算，要每 SPAN 天併成一組再比。"""
    spans = {}
    for p in rows:
        spans.setdefault(sg.day_number(p["date"]) // SPAN, []).append(p["pct"] - p["base"])
    diff = [_mean(a) for a in spans.values()]
    if len(rows) < MIN_PICKS or len(diff) < MIN_SPANS:
        return "few"
    m = _mean([p["pct"] - p["base"] for p in rows])
    if m <= 0 or _mean([p["pct"] for p in rows]) <= 0:
        return "lose"
    sd = (sum((x - _mean(diff)) ** 2 for x in diff) / (len(diff) - 1)) ** 0.5
    return "beat" if sd and _mean(diff) / (sd / len(diff) ** 0.5) > 2 else "maybe"


def summarize(picks):
    rows = [p for p in picks if p["state"] in ("open", "done") and p.get("base") is not None]
    done, still = [p for p in rows if p["state"] == "done"], [p for p in rows if p["state"] == "open"]
    avg = lambda a, k: _r(_mean([p[k] for p in a]))
    return {"n": len(rows), "done": len(done), "open": len(still),
            "wait": sum(p["state"] == "wait" for p in picks), "nofill": sum(p["state"] == "nofill" for p in picks),
            "win": round(100 * sum(p["pct"] > 0 for p in done) / len(done)) if done else None,
            "avg": avg(rows, "pct"), "base": avg(rows, "base"), "avg_done": avg(done, "pct"), "avg_open": avg(still, "pct"),
            "bars": _r(_mean([p["bars"] for p in done])), "days": len({p["date"] for p in rows}),
            "verdict": verdict(rows) if rows else "few"}


def curve(picks):
    """每檔買 1 萬元，到每一天為止的累計損益（含還沒出場的）：[日期, 名單, 同期隨便買, 買過幾檔]。"""
    rows = [p for p in picks if p["state"] in ("open", "done") and p.get("base") is not None]
    dates = sorted({x[0] for p in rows for x in p["path"]})
    total = {d: [0.0, 0.0, 0] for d in dates}
    for p in rows:
        at, cur = {x[0]: x for x in p["path"]}, None
        for d in dates:
            cur = at.get(d, cur)
            if cur:
                t = total[d]
                t[0] += cur[1]
                t[1] += cur[2] if cur[2] is not None else p["base"]
                t[2] += 1
    return [[d, round(a * UNIT / 100), round(b * UNIT / 100), n] for d, (a, b, n) in total.items()]


def by_rule(picks):
    """每條規則的成績；超跌反彈再分成符合、不符合 0050 條件兩組。"""
    out = []
    for name in sorted({p["rule"] for p in picks}):
        mine = [p for p in picks if p["rule"] == name]
        row = {"name": name, **summarize(mine)}
        if name == signal_scan.REBOUND:
            row["split"] = [{"e50": ok, **summarize([p for p in mine if p.get("e50") is ok])} for ok in (True, False)]
        out.append(row)
    return out


def build_report(book):
    out = {"start": book["start"], "updated": book["updated"], "unit": UNIT, "failed": len(book["failed"]), "skipped": len(book["skipped"]), "groups": {}}
    trading = sorted(book["days"])
    following = dict(zip(trading, trading[1:]))
    for name, keep in (("live", lambda d: d >= book["start"]), ("past", lambda d: d < book["start"])):
        picks = [p for p in book["picks"] if keep(p["date"])]
        rows = []
        for p in sorted(picks, key=lambda p: (p["date"], p["state"] == "done", p.get("pct") or 0), reverse=True):
            row = {k: p.get(k) for k in ("date", "code", "name", "industry", "rule", "state", "entry_date", "entry", "exit_date",
                                         "price", "stop", "why", "pct", "base", "bars", "e50")}
            row["why"] = sg.exit_label(p.get("why"), p.get("pct"))
            nxt = following.get(p["date"])
            # 隔天開盤後才記下來的：那天網站沒開，當下其實看不到這份名單
            row["late"] = bool(name == "live" and nxt and p["recorded"] + 8 * 3600 > sg.day_number(nxt) * 86400 + 9 * 3600)
            rows.append(row)
        out["groups"][name] = {"from": min((d for d in trading if keep(d)), default=None),
                               "to": max((d for d in trading if keep(d)), default=None),
                               "days": sum(keep(d) for d in trading), "summary": summarize(picks), "curve": curve(picks), "picks": rows,
                               "rules": by_rule(picks)}
    return out


# ---------- 每天更新 ----------

def find_missing(book, latest, data, table):
    """網站沒開的日子（第一次使用是往回 60 天）沒有名單，把可能有訊號的股票放進 book["check"] 等著確認。"""
    dates = daily_store.trading_days()
    first = min(book["days"]) if book["backfilled"] else dates[-BACKFILL_DAYS - 1:][0]
    missing = [d for d in dates if first <= d <= latest and d not in book["days"]]
    if missing:
        market = dict(zip(missing, sg.align([sg.day_number(d) for d in missing], table, False)))
        for code, rows in data.items():
            if loose_dates(rows, set(missing), market):
                days = {r[0] for i, r in enumerate(rows) if r[0] in market and _active(rows, i)}
                book["check"][code] = sorted(days | set(book["check"].get(code, [])))
    now = time.time()
    book["days"].update({d: now for d in missing})
    book["backfilled"] = True


def _run(book, latest, only=None):
    """確認漏掉的日子有哪些訊號，再把還沒出場的往前走到最新一天。only：只重試上次沒抓到的股票。"""
    data = daily_store.load_all()
    table = sg.market_context(sg.load_market() or {"t": [], "c": []})
    if not table:
        raise RuntimeError("抓不到加權指數")
    if only is None:
        find_missing(book, latest, data, table)
    todo = {}
    for p in book["picks"]:
        if p["state"] in ("wait", "open"):
            todo.setdefault(p["code"], []).append(p)
    codes = sorted(c for c in set(todo) | set(book["check"]) if only is None or c in only)
    have = {(p["date"], p["code"]) for p in book["picks"]}
    industries, now = signal_scan.load_industries(), time.time()
    rules = {r["id"]: r for r in sg.RULES["1d"]}

    def one(code):
        rows = data.get(code) or []
        wanted = set(book["check"].get(code, []))
        for wait in (0, 3):
            time.sleep(wait)
            try:
                s = load_prices(code, latest, bool(rows) and rows[-1][0] == latest)
                ind = sg.indicators(s)
                found = [_pick(_iso(s["t"][t["sig"]]), code, rows[-1][1], industries.get(code, ""), rules[t["rule"]], now)
                         for t in (long_trades(s, ind, table) if wanted else []) if _iso(s["t"][t["sig"]]) in wanted]
                found = [p for p in found if (p["date"], code) not in have]
                for p in todo.get(code, []) + found:
                    settle(p, s, ind)
                return code, found, None
            except Exception as e:
                err = e
        return code, [], err

    changed, failed = [], {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i, (code, found, err) in enumerate(pool.map(one, codes), 1):
            _set(message=f"計算名單成績 {i}/{len(codes)}")
            if err is not None:
                failed[code] = book["failed"].get(code, 0) + 1
                if failed[code] >= MAX_TRIES and book["check"].pop(code, None):
                    book["skipped"].append(code)  # 多半是已經下市、Yahoo 沒有資料的
                continue
            book["check"].pop(code, None)
            book["picks"] += found
            changed += todo.get(code, []) + found
    if len(codes) > 10 and len(failed) > len(codes) / 2:
        raise RuntimeError(f"歷史股價大多抓不到（{len(failed)}/{len(codes)}）")
    add_baseline(changed, data)
    book.update(updated=latest, failed=failed)


def update(scan):
    """signal_scan 每次檢查完都會呼叫；沒有新的收盤資料就不用重算。"""
    book = load() or {"version": 1, "start": scan["date"], "updated": None, "backfilled": False,
                      "days": {}, "picks": [], "check": {}, "failed": {}, "skipped": []}
    before = len(book["picks"]), len(book["days"])
    record(book, scan)
    changed = before != (len(book["picks"]), len(book["days"]))
    if changed:
        save(book)  # 名單先存起來，後面就算抓股價失敗也不會漏記
    if book["updated"] != scan["date"] or not book["backfilled"]:
        only = None
    else:
        only = {c for c, n in book["failed"].items() if n < MAX_TRIES}
        if time.time() - _retry["at"] < RETRY:
            only = set()
    if only is None or only:
        _retry["at"] = time.time()
        _run(book, scan["date"], only)
        save(book)
        changed = True
    if label(book):
        save(book)
        changed = True
    if changed or not _state["report"]:
        _set(report=build_report(book))
    _set(message="", error="")


def safe_update(scan):
    """成績算不出來不能影響每天的掃描，留下訊息、下次再試。"""
    try:
        update(scan)
    except Exception as e:
        print(f"[signal_track] 名單成績沒有更新成功，稍後再試: {e}")
        _set(message="", error=str(e))


def get_report():
    with _lock:
        out = {"message": _state["message"], "error": _state["error"]}
        report = _state["report"]
    if report:
        out.update(report)
    out["rules"] = (sg.load_stats().get("rules") or {}).get("1d")
    return out
