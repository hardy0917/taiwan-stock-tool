"""
台股分析工具 - 本機伺服器
用純 Python 標準函式庫代理證交所 API（避開瀏覽器 CORS 限制），並提供前端網頁。
執行方式: python server.py
然後開啟瀏覽器: http://localhost:8787

程式碼依功能拆成多個模組（app_core / indicators / patterns / market_data /
backtest / holders / sector_flow / fundamentals / disposition / screeners），
這支檔案只負責 HTTP 路由與伺服器啟動。
"""
import json
import re
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app_core import PORT, STATIC_DIR, check_backend_health
from patterns import detect_candlestick_patterns, analyze_volume_trend
from market_data import (
    fetch_quotes_for_codes,
    fetch_index_daily_rows,
    fetch_stock_daily_rows_for_chart,
    fetch_intraday,
    fetch_intraday_pattern,
)
from backtest import (
    _backtest_params_from_qs,
    run_backtest,
    compare_backtest_strategies,
    run_live_signal,
    scan_backtest_buy_signals,
    optimize_strategy,
)
from sector_flow import build_sector_flow_heatmap, fetch_sector_stocks
from sector_rotation import get_rotation
from signals import get_signals, get_signal_briefs
import daily_store
import signal_scan
import signal_track
from key_news import top_items, items_for_stock
from fundamentals import fetch_fundamentals
from screeners import run_screener, run_institutional_screener
from chips import fetch_stock_institutional_and_margin_history, fetch_margin_detail, analyze_chip_divergence
import scheduler
from radar import web as radar_web

CODE = re.compile(r"[0-9A-Z]{4,7}")
MAX_SIGNAL_BRIEF_CODES = 40  # 觀察清單的訊號標籤，一檔要抓三個週期
MAX_BACKTEST_SCAN_CODES = 150  # 使用者輸入、沒有上限的話是最容易被濫用來打爆上游的端點

# 組好的 JS bundle 快取在記憶體裡，key 是所有原始檔案裡最新的修改時間——正式環境
# 檔案不會變，每個請求都是直接回傳快取，不用再重讀+串接13-14支檔案；本機開發時
# 改了任何一支 js 檔案，mtime 會變，下一個請求自動重新組一次，不用額外的 dev/prod
# 開關，也不會忘記切換。
_js_bundle_cache = {"mtime": None, "body": b""}
_js_bundle_lock = threading.Lock()


def _build_js_bundle():
    """前端拆成 static/js/ 底下多個檔案方便維護，瀏覽器拿到的是照檔名順序接起來的一支 app.js
    （這些檔案本來就是同一個大函式的片段）。"""
    js_dir = STATIC_DIR / "js"
    files = sorted(js_dir.glob("*.js"))
    latest_mtime = max((p.stat().st_mtime for p in files), default=0)
    with _js_bundle_lock:
        if _js_bundle_cache["mtime"] == latest_mtime and _js_bundle_cache["body"]:
            return _js_bundle_cache["body"]
    # 每個檔案本身已經以換行結尾，直接相接就好，不用再插入換行
    parts = [p.read_text(encoding="utf-8") for p in files]
    body = "".join(parts).encode("utf-8")
    with _js_bundle_lock:
        _js_bundle_cache["mtime"] = latest_mtime
        _js_bundle_cache["body"] = body
    return body


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # 安靜一點，不要洗控制台

    def _send(self, body, content_type, status=200, cache=False):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")  # 不讓瀏覽器把 JSON 猜成 HTML
        if not cache:  # 改了前端檔案，重新整理就要看到新的
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj, status=200):
        self._send(json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8", status, cache=True)

    def _send_file(self, path, content_type):
        self._send(path.read_bytes(), content_type)

    def _send_html(self, html):
        self._send(html, "text/html; charset=utf-8")

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        try:
            if url.path in ("/", "/index.html"):
                self._send_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
            elif url.path == "/app.js":
                self._send(_build_js_bundle(), "application/javascript; charset=utf-8")
            elif url.path == "/radar" or url.path.startswith("/radar/"):
                radar_web.handle(self, url.path, url.query)
            elif url.path in ROUTES:
                self._send_json(ROUTES[url.path](Query(url.query)))
            else:
                self._send_json({"error": "not found"}, 404)
        except ApiError as e:
            self._send_json(e.body, e.status)
        except Exception as e:
            self._send_json({"error": str(e)}, 500)


# ---------- API ----------
# 每個 API 是一個函式：收 Query（網址參數），回傳要送出去的資料；參數不對就 raise ApiError。
# 新增 API 只要加上 @route，不用動 do_GET。

ROUTES = {}


def route(path):
    def add(fn):
        ROUTES[path] = fn
        return fn
    return add


class ApiError(Exception):
    def __init__(self, body, status=400):
        super().__init__(body)
        self.body = body if isinstance(body, dict) else {"error": body}
        self.status = status


class Query:
    def __init__(self, raw):
        self.qs = urllib.parse.parse_qs(raw)

    def text(self, name, default=""):
        return self.qs.get(name, [default])[0].strip()

    def int(self, name, default):
        return int(self.qs.get(name, [default])[0])

    def float(self, name, default):
        return float(self.qs.get(name, [default])[0])

    def flag(self, name, default="0"):
        return self.qs.get(name, [default])[0] == "1"

    def need(self, name):
        value = self.text(name)
        if not value:
            raise ApiError(f"missing {name}")
        return value

    def codes(self):
        codes = [c.strip() for c in self.text("codes").split(",") if c.strip()]
        if not codes:
            raise ApiError("missing codes")
        return codes


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _from_scheduler(path, name, default):
    """排程已經算好、直接送出去的資料。"""
    ROUTES[path] = lambda q: {"data": scheduler.get(name, default)}


_from_scheduler("/api/day_all", "day_all", [])
_from_scheduler("/api/stock_directory", "stock_directory", [])
_from_scheduler("/api/attention", "attention", [])
ROUTES["/api/indices"] = lambda q: scheduler.get("indices", {})
ROUTES["/api/market_bottom"] = lambda q: scheduler.get("market_bottom") or {"error": "大盤資料還沒準備好"}
ROUTES["/api/market_forecast"] = lambda q: scheduler.get("market_forecast") or {"error": "大盤資料還沒準備好"}
ROUTES["/api/latest_day"] = lambda q: daily_store.latest_day() or {"date": None, "data": []}
ROUTES["/api/sector_flow"] = lambda q: {"data": scheduler.get("sector_flow", []), "generated_at": _now()}
ROUTES["/api/sector_flow_history"] = lambda q: build_sector_flow_heatmap()
ROUTES["/api/sector_rotation"] = lambda q: get_rotation()
ROUTES["/api/signal_track"] = lambda q: signal_track.get_report()
ROUTES["/api/disposition"] = lambda q: {"data": [{"code": c, **v} for c, v in scheduler.get("disposition", {}).items()]}
ROUTES["/api/disposition_watch"] = lambda q: {"data": scheduler.get("disposition_watch", []), "generated_at": _now()}


@route("/api/health")
def _health(q):
    return {"ok": check_backend_health(), "checked_at": _now(), "stale_jobs": scheduler.stale_job_names()}


@route("/api/quote")
def _quote(q):
    # 證交所的批次報價只要有一個代號不存在，整批都會查不到（rtcode 9999），所以先用代號目錄濾掉
    codes, known = q.codes(), {row["code"] for row in scheduler.get("stock_directory", [])}
    return {"quotes": fetch_quotes_for_codes([c for c in codes if c in known] if known else codes)}


@route("/api/index_history")
def _index_history(q):
    key = q.text("key")
    name, rows = fetch_index_daily_rows(key, months=q.int("months", 3))
    if name is None:
        raise ApiError("unknown index key")
    return {"key": key, "name": name, "rows": rows}


@route("/api/history")
def _history(q):
    code = q.need("code")
    return {"code": code, "rows": fetch_stock_daily_rows_for_chart(code, months=q.int("months", 3))}


@route("/api/pattern_analysis")
def _pattern_analysis(q):
    if q.text("key"):
        rows = fetch_index_daily_rows(q.text("key"), months=3)[1]
    elif q.text("code"):
        rows = fetch_stock_daily_rows_for_chart(q.text("code"), months=3)
    else:
        raise ApiError("missing code or key")
    return {"patterns": detect_candlestick_patterns(rows), "volume": analyze_volume_trend(rows)}


def _span(q):
    return {"timeframe": q.text("timeframe", "daily"), "months": q.int("months", 24), "days": q.int("days", 30)}


def _money(q):
    return {"initial_capital": q.float("initial_capital", 100000), "include_fee": q.flag("include_fee", "1")}


def _checked(result):
    if "error" in result:
        raise ApiError(result)
    return result


@route("/api/backtest")
def _backtest(q):
    return _checked(run_backtest(q.need("code"), strategy=q.text("strategy", "ma_cross"),
                                 params=_backtest_params_from_qs(q.qs), **_span(q), **_money(q)))


@route("/api/backtest_compare")
def _backtest_compare(q):
    return _checked(compare_backtest_strategies(q.need("code"), **_span(q), **_money(q)))


@route("/api/backtest_live")
def _backtest_live(q):
    return _checked(run_live_signal(q.need("code"), strategy=q.text("strategy", "ma_cross"),
                                    params=_backtest_params_from_qs(q.qs), **_span(q)))


@route("/api/backtest_optimize")
def _backtest_optimize(q):
    return _checked(optimize_strategy(q.need("code"), q.text("strategy", "ma_cross"),
                                      train_ratio=q.float("train_ratio", 0.7), **_span(q), **_money(q)))


@route("/api/backtest_scan")
def _backtest_scan(q):
    codes = q.codes()
    if len(codes) > MAX_BACKTEST_SCAN_CODES:
        raise ApiError(f"最多一次掃描 {MAX_BACKTEST_SCAN_CODES} 檔，請減少代碼數量")
    return {"results": scan_backtest_buy_signals(codes, strategy=q.text("strategy", "ma_cross"), params=_backtest_params_from_qs(q.qs),
                                                 min_volume_lots=q.float("min_volume_lots", 1000), **_span(q))}


@route("/api/intraday")
def _intraday(q):
    code = q.need("code")
    data = fetch_intraday(code)
    return {"code": code, **data} if data is not None else {"code": code, "points": [], "error": "not found"}


@route("/api/intraday_pattern")
def _intraday_pattern(q):
    code = q.need("code")
    data = fetch_intraday_pattern(code)
    if data is None:
        raise ApiError({"code": code, "error": "not found"}, 404)
    return {"code": code, **data}


# 兩個篩選器：用預設條件時排程已經先算好，直接給；預設值要跟 scheduler._JOBS 和頁面表單一致
@route("/api/screener")
def _screener(q):
    want = dict(boll_level_threshold=q.float("boll_level_threshold", 5), trend_days=q.int("trend_days", 10), long_term=q.flag("long_term"),
                min_trade_value=q.float("min_trade_value_wan", 3000) * 10000, institutional_lookback_days=q.int("institutional_lookback_days", 20))
    default = dict(boll_level_threshold=5, trend_days=10, long_term=False, min_trade_value=30_000_000, institutional_lookback_days=20)
    return (want == default and scheduler.get("screener_default")) or run_screener(**want)


@route("/api/institutional_screener")
def _institutional_screener(q):
    want = dict(min_streak_days=q.int("min_streak_days", 3), max_pe=q.float("max_pe", 20), min_trade_value=q.float("min_trade_value_wan", 1000) * 10000)
    default = dict(min_streak_days=3, max_pe=20, min_trade_value=10_000_000)
    return (want == default and scheduler.get("institutional_default")) or run_institutional_screener(**want)


@route("/api/signal_scan")
def _signal_scan(q):
    scan = signal_scan.get_scan()
    revenue, watched = scheduler.get("monthly_revenue") or {}, scheduler.get("disposition") or {}
    for group in ("new", "recent"):  # 產業、處置股是別的排程在更新，送出去時才貼上
        scan[group] = [r | {"industry": r.get("industry") or (revenue.get(r["code"]) or {}).get("industry", ""),
                            "disposed": r["code"] in watched} for r in scan.get(group, [])]
    signal_scan.add_e50(scan, (scheduler.get("market_bottom") or {}).get("surge"))
    groups = signal_track.get_report().get("groups") or {}
    scan["track"] = {k: {x: g[x] for x in ("from", "to", "days", "rules")} for k, g in groups.items()}
    return scan


@route("/api/signals")
def _signals(q):
    code = q.text("code").upper()
    if not CODE.fullmatch(code):
        raise ApiError("代號格式不對")
    return get_signals(code)


@route("/api/signal_briefs")
def _signal_briefs(q):
    codes = [c.strip().upper() for c in q.text("codes").split(",")]
    return {"data": get_signal_briefs([c for c in codes if CODE.fullmatch(c)][:MAX_SIGNAL_BRIEF_CODES])}


@route("/api/sector_stocks")
def _sector_stocks(q):
    industry = q.need("industry")
    return {"industry": industry, "data": fetch_sector_stocks(industry)}


@route("/api/news")
def _news(q):
    news, code = scheduler.get("key_news") or {}, q.text("code")
    if code:  # 個股頁：提到這檔股票的重點新聞＋公司自己發的重大訊息
        return {"items": items_for_stock(news, code)[:6], "material": (scheduler.get("material_info") or {}).get(code, [])[:5]}
    return {**{k: news.get(k) for k in ("scanned", "noise", "generated", "missing")}, "items": top_items(news)}


@route("/api/fundamentals")
def _fundamentals(q):
    return fetch_fundamentals(q.need("code"), months=q.int("months", 24))


@route("/api/chips")
def _chips(q):
    code, days = q.need("code"), max(3, min(q.int("days", 20), 120))
    history, margin_history = fetch_stock_institutional_and_margin_history(code, days=days)
    return {"code": code, "history": history, "margin": fetch_margin_detail(code), "margin_history": margin_history,
            "divergence": analyze_chip_divergence(code, days=days, history=history)}


@route("/api/holders")
def _holders(q):
    code = q.need("code")
    held = scheduler.get("holders", {}).get(code)
    return {"code": code, **held} if held is not None else {"code": code, "error": "not found"}


def main():
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        print(f"啟動失敗：連接埠 {PORT} 已被佔用（可能已經有一個伺服器在跑了）。")
        print(f"請直接開啟瀏覽器連到 http://localhost:{PORT} ，或關閉舊的視窗後再試一次。")
        input("按 Enter 鍵關閉視窗...")
        return
    print("正在預熱背景資料快取…")
    scheduler.start()
    signal_scan.start()
    url = f"http://localhost:{PORT}"
    print(f"台股分析工具已啟動: {url}")
    print("按 Ctrl+C 停止伺服器（關閉這個視窗也會停止）")
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    server.serve_forever()


if __name__ == "__main__":
    main()
