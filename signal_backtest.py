"""
個股進出場規則的回測：把 signals.py 裡的每一條規則，拿所有上市櫃股票從頭跑一遍，
結果寫進 signal_stats.json，網頁上的「這條規則過去表現」就是讀那個檔案。

怎麼判斷一條規則有沒有用：
1. 訊號在K棒收完後才成立，下一根開盤價成交，來回成本照扣。
2. 對照組：同一批股票、同樣的多空環境、同樣的出場方式，只是「隨便挑一天進場」。
   贏過對照組才代表進場訊號本身有用，不是剛好大盤在漲。
3. 資料切成前後兩段：規則是看前段挑的，後段只拿來驗證。兩段都要賺、都要贏過對照組才算通過。

4. 股票池是「全部上市櫃股票」，每一天只看當時 20 日均成交金額夠大的。不能用現在的成交量挑股票：
   現在熱門的多半是後來漲很多的，拿它們回頭測會灌水（實測：只挑現在最熱的 300 檔，日K 突破
   後段平均 +5.8%，沒挑進去的股票是 −1.0%）。已經下市的股票抓不到，所以成績仍然略偏樂觀。

執行方式（要連網，第一次會下載約 4,000 個檔案、1 GB，約 10 分鐘；之後改規則重跑只要一兩分鐘）：
    python signal_backtest.py --cache 某個資料夾
"""
import argparse
import json
import random
import time
import urllib.parse
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import market_bottom
import signals as sg
from app_core import atomic_write_json, fetch_json

RANGES = {"1d": "10y", "60m": "729d", "5m": "59d"}
MIN_AMOUNT = {"1d": 5e7, "60m": 1e8, "5m": 1e8}  # 當時 20 日均成交金額，太冷門的不算（買不到、滑價大）
SPLIT_1D = datetime(2023, 7, 1, tzinfo=timezone.utc).timestamp()
CLUSTER = {"1d": 30, "60m": 7, "5m": 1}  # 同一段時間的交易彼此相關，統計時以這麼多天為一組

# 每條規則的「環境」條件是第幾個（對照組只要求這些成立），其餘的是真正的進場觸發條件
ENV = {("1d", "breakout"): (0, 3), ("1d", "rebound"): (0,), ("1d", "breakdown"): (0,),
       ("60m", "breakout"): (0, 3, 4), ("60m", "breakdown"): (0, 2),
       ("5m", "breakout"): (0, 4), ("5m", "breakdown"): (0, 4)}


def download(cache):
    """日K 10 年、60分K 約 2 年、5分K 約 59 天（後兩個是 Yahoo 免費資料的上限）。
    分鐘K 只抓那段時間成交金額曾經夠大的股票，其他的本來就不會列入計算。"""
    uni_file = cache / "universe.json"
    if not uni_file.exists():
        import daily_store
        daily_store.sync()
        atomic_write_json(uni_file, sorted(daily_store.load_all()))
    codes = json.loads(uni_file.read_text(encoding="utf-8"))

    def one(job):
        code, tf = job
        f = cache / f"{code}_{tf}.json"
        if f.exists():
            return
        for sym in ([code] if code.startswith("^") else [code + ".TW", code + ".TWO"]):
            try:
                d = fetch_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}"
                               f"?interval={tf}&range={RANGES[tf]}", ttl=1)
                r = d["chart"]["result"][0]
                q = r["indicators"]["quote"][0]
                adj = (r["indicators"].get("adjclose") or [{}])[0].get("adjclose")
                atomic_write_json(f, {"t": r["timestamp"], "o": q["open"], "h": q["high"], "l": q["low"],
                                      "c": q["close"], "v": q["volume"], "a": adj})
                return
            except Exception:
                time.sleep(0.5)

    def was_active(code, tf, days):
        s = load(cache, code, "1d")
        amt = sg.sma([c * v for c, v in zip(s["c"], s["v"])], 20)[-days:] if s else []
        return any(a and a >= MIN_AMOUNT[tf] for a in amt)

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(one, [(c, "1d") for c in codes]))
        print("日K 下載完", flush=True)
        list(pool.map(one, [(c, tf) for tf, days in (("60m", 500), ("5m", 45)) for c in codes if was_active(c, tf, days)]))
        print("分鐘K 下載完", flush=True)
    if not (cache / "TWII_1d.json").exists():
        one(("^TWII", "1d"))
        (cache / "^TWII_1d.json").replace(cache / "TWII_1d.json")
    return codes


def load(cache, code, tf):
    f = Path(cache) / f"{code}_{tf}.json"
    if not f.exists():
        return None
    d = json.loads(f.read_text(encoding="utf-8"))
    s = sg.series_from_yahoo({"timestamp": d["t"], "indicators": {
        "quote": [{"open": d["o"], "high": d["h"], "low": d["l"], "close": d["c"], "volume": d["v"]}],
        "adjclose": [{"adjclose": d.get("a") or []}]}})
    return sg.drop_after_close(s) if tf != "1d" else s


def run_stock(args):
    """一檔股票、所有週期、所有規則 → [(週期, 規則, 是不是對照組, 進場時間, 報酬, 抱幾根, 代號, 訊號時間), …]"""
    cache, code = args
    out, daily = [], load(cache, code, "1d")
    if not daily or len(daily["c"]) < 300:
        return out
    day_dir = sg.daily_context(daily)
    mkt = sg.market_context(load(cache, "TWII", "1d"))
    avg_amt = sg.sma([c * v for c, v in zip(daily["c"], daily["v"])], 20)
    amt = {sg._day(t): a for t, a in zip(daily["t"], avg_amt) if a}
    rnd = random.Random(int(code))
    for tf, rules in sg.RULES.items():
        s = daily if tf == "1d" else load(cache, code, tf)
        if not s or len(s["c"]) < 300:
            continue
        intraday, days = tf != "1d", [sg._day(t) for t in s["t"]]
        ind = sg.indicators(s)
        conds = sg.build_conditions(tf, s, ind, sg.align(days, day_dir, True), sg.align(days, mkt, intraday))
        ok = [(a or 0) >= MIN_AMOUNT[tf] for a in sg.align(days, amt, intraday)]
        for rule in rules:
            cs = conds[rule["id"]]
            flags = [a and b for a, b in zip(sg.signal_flags(cs), ok)]
            env = [a and b for a, b in zip(sg.signal_flags([cs[k] for k in ENV[tf, rule["id"]]]), ok)]
            n_env = sum(env)
            if not n_env:
                continue
            rate = {"1d": 0.08, "60m": 0.05, "5m": 0.05}[tf]
            ctrl = [e and rnd.random() < rate for e in env]
            for is_ctrl, f in ((0, flags), (1, ctrl)):
                for t in sg.simulate(s, ind, {rule["id"]: f}, [rule], flat_same_day=tf == "5m"):
                    if t["exit"] is not None:
                        g = rule["side"] * (t["exit_px"] / t["px"] - 1) - sg.TIMEFRAMES[tf]["cost"]
                        out.append((tf, rule["id"], is_ctrl, s["t"][t["entry"]], g, t["exit"] - t["entry"] + 1, code, s["t"][t["sig"]]))
    return out


def mean(a):
    return sum(a) / len(a) if a else 0.0


def summarize(rows, ctrl, tf):
    g = [r[4] for r in rows]
    if not g:
        return None
    win, loss = sum(x for x in g if x > 0), -sum(x for x in g if x <= 0)
    size = CLUSTER[tf] * 86400
    groups = {}
    for part, src in ((0, rows), (1, ctrl)):
        for r in src:
            groups.setdefault(r[3] // size, ([], []))[part].append(r[4])
    diff = [mean(a) - mean(b) for a, b in groups.values() if a and b]
    sd = (sum((x - mean(diff)) ** 2 for x in diff) / (len(diff) - 1)) ** 0.5 if len(diff) > 2 else 0
    return {"n": len(g), "win": round(100 * sum(x > 0 for x in g) / len(g), 1), "avg": round(mean(g) * 100, 2),
            "pf": round(win / loss, 2) if loss else None, "random": round(mean([r[4] for r in ctrl]) * 100, 2),
            "t": round(mean(diff) / (sd / len(diff) ** 0.5), 1) if sd else None, "bars": round(mean([r[5] for r in rows]), 1)}


def verdict(a, b):
    """pass：前後兩段都賺、都贏過對照組，而且差距大到不像運氣；mixed：後段還是賺也贏對照組，但不夠穩；fail：其他。"""
    if not a or not b:
        return "fail"
    beats = [x["avg"] > 0 and x["avg"] > x["random"] for x in (a, b)]
    if all(beats) and (a["t"] or 0) > 1.5 and (b["t"] or 0) > 1.5:
        return "pass"
    return "mixed" if beats[1] else "fail"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", required=True, help="放下載資料的資料夾")
    cache = Path(ap.parse_args().cache)
    cache.mkdir(parents=True, exist_ok=True)
    codes = download(cache)
    with ProcessPoolExecutor() as pool:
        rows = [r for part in pool.map(run_stock, [(str(cache), c) for c in codes], chunksize=4) for r in part]
    fmt = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t))
    windows = market_bottom.get_surge_windows()
    out = {"generated": time.strftime("%Y-%m-%d"), "rules": {}}
    for tf, rules in sg.RULES.items():
        mine = [r for r in rows if r[0] == tf]
        times = sorted(r[3] for r in mine)
        split = SPLIT_1D if tf == "1d" else times[int(len(times) * 0.6)]
        out["rules"][tf] = {}
        for rule in rules:
            part, split_e50 = {}, {"yes": {}, "no": {}}
            for name, test in (("a", lambda t: t < split), ("b", lambda t: t >= split)):
                sel = [r for r in mine if r[1] == rule["id"] and test(r[3])]
                part[name] = summarize([r for r in sel if not r[2]], [r for r in sel if r[2]], tf)
                for key, want in (("yes", True), ("no", False)):  # 訊號那天是不是在 0050 低點爆量後 20 天內，只給超跌反彈分組參考
                    if (tf, rule["id"]) == ("1d", "rebound"):
                        g = [r for r in sel if windows.get(fmt(r[7]), (None,))[0] is want]
                        split_e50[key][name] = summarize([r for r in g if not r[2]], [r for r in g if r[2]], tf)
            v = verdict(part["a"], part["b"])
            out["rules"][tf][rule["id"]] = {"name": rule["name"], "side": rule["side"], **part, "verdict": v}
            if split_e50["yes"]:
                out["rules"][tf][rule["id"]]["e50"] = split_e50
            print(tf, rule["id"], v, "\n   前段", part["a"], "\n   後段", part["b"])
        out["rules"][tf]["_range"] = [fmt(times[0]), fmt(split), fmt(times[-1])]
        out["rules"][tf]["_stocks"] = len({r[6] for r in mine if not r[2]})
    atomic_write_json(sg.STATS_FILE, out)
    print("寫好了", sg.STATS_FILE)


if __name__ == "__main__":
    main()
