"""籌碼雷達的網頁層：掛在主站的 /radar/ 底下，由 server.py 轉進來。

- /radar/、/radar/*.html、/radar/stocks/*：radar/report/ 裡產生好的頁面
- /radar/static/*：主題（跟主站的深／淺色同步）
- /radar/api/status、update、stock、pair：頁面用相對路徑 api/... 呼叫
- /radar/api/quant：走勢圖「量化評估」用，資料在 radar/data/quant.json

這支檔案開頭不 import 第三方套件：沒裝 pandas/numpy/requests 時主站照常能用，
/radar/ 會顯示安裝說明。環境變數 TST_RADAR=0 可以整個關掉（公開架站時建議關掉，見 README）。
"""
import importlib.util
import json
import os
import re
import threading
import time
from urllib.parse import parse_qs

from app_core import BASE_DIR

ENABLED = os.environ.get("TST_RADAR", "1") != "0"
STATIC = BASE_DIR / "radar" / "static"
REQUIRED = ("pandas", "numpy", "requests")
UPDATE_DAYS = 150

_gen_lock = threading.Lock()    # 一次只算一件事，避免同時對券商網站發太多請求
_start_lock = threading.Lock()  # 保護「檢查是不是正在更新 → 開始更新」
_STATUS = dict(state="idle", step=0, total=0, message="", started=None, finished=None, error=None)

PAGE = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><title>籌碼雷達</title>
<style>:root{--bg:#0d0d0d;--text:#fff;--muted:#898781;--accent:#3987e5;--panel2:#26261f}
body{background:var(--bg);color:var(--text);font:15px/1.7 system-ui,"Microsoft JhengHei",sans-serif;padding:32px;max-width:720px;margin:0 auto}
button{background:var(--accent);color:#fff;border:0;border-radius:7px;padding:8px 18px;font:inherit;cursor:pointer}
code{background:var(--panel2);padding:2px 8px;border-radius:5px} .m{color:var(--muted);font-size:13px}</style>
<link rel="stylesheet" href="/radar/static/theme.css"><script src="/radar/static/theme.js"></script></head><body>%s</body></html>"""

NEED_PACKAGES = """<h2>籌碼雷達需要多裝幾個套件</h2>
<p>主站其他功能不受影響。要用這一區，請在專案資料夾執行下面這行，再重新啟動伺服器：</p>
<p><code>python -m pip install -r radar/requirements.txt</code></p><p class="m">缺少：%s</p>"""

FIRST_RUN = """<h2>籌碼雷達：還沒有資料</h2>
<p>第一次要回補約 150 個交易日的行情、券商分點和融資資料，大約 1 小時；之後每天只要幾分鐘。
中途關掉沒關係，抓過的不會重抓。</p>
<p><button id="go">開始準備資料</button></p><p id="m"></p><p class="m" id="d"></p>
<script>
const $ = id => document.getElementById(id);
let mine = false;
const tick = () => fetch('/radar/api/status').then(r => r.json()).then(s => {
  const busy = s.state === 'updating';
  mine = mine || busy;
  $('go').hidden = busy;
  $('m').textContent = busy ? `(${s.step}/${s.total}) ${s.message}…` : s.state === 'error' ? '失敗：' + s.error : '';
  $('d').textContent = busy ? s.detail || '' : '';
  if (mine && s.state === 'idle' && s.finished) location.reload();
}).catch(() => {});
$('go').onclick = () => fetch('/radar/api/update').then(tick);
tick(); setInterval(tick, 3000);
</script>"""


def missing_packages():
    return [m for m in REQUIRED if importlib.util.find_spec(m) is None]


def status():
    out = dict(_STATUS, enabled=ENABLED, missing=missing_packages())
    if not out["missing"]:
        from . import fetch_data
        from .common import REPORT_DIR
        out["detail"] = fetch_data.last_log
        out["ready"] = (REPORT_DIR / "index.html").exists()
    else:
        out["ready"] = False
    return out


# ---------------------------------------------------------------- 每日更新（背景執行緒，網頁可以看進度）

def _signature():
    from .common import db
    con = db()
    try:
        return [con.execute("SELECT MAX(date) FROM days WHERE is_trading=1").fetchone()[0],
                con.execute("SELECT COUNT(*) FROM zco_fetched").fetchone()[0],
                con.execute("SELECT COUNT(*) FROM disposal").fetchone()[0],
                con.execute("SELECT COUNT(*) FROM margin_fetched").fetchone()[0],
                con.execute("SELECT MAX(date) FROM inst").fetchone()[0],
                con.execute("SELECT COUNT(*) FROM revenue").fetchone()[0],
                con.execute("SELECT MAX(date) FROM fut_inst").fetchone()[0]]
    finally:
        con.close()


def run_update(force=False):
    """抓新資料 → 有變才重算所有頁面。"""
    from . import analyze, bottom, fetch_data, pairs, quant, sectors, stock, strategy
    from .common import DATA_DIR, REPORT_DIR
    state_path = DATA_DIR / "build_state.json"
    steps = [("抓最新行情與分點資料", lambda: fetch_data.update(UPDATE_DAYS)),
             ("分析隔日沖分點、當沖觀察名單", analyze.main),
             ("抄底雷達", bottom.main),
             ("同族群配對", pairs.main),
             ("族群強度排行", sectors.main),
             ("個股量化評估", quant.main),
             ("策略選股", strategy.main),
             ("今天觀察名單的個股頁", lambda: stock.run(auto=True))]
    _STATUS.update(total=len(steps))
    with _gen_lock:
        for i, (name, fn) in enumerate(steps, 1):
            _STATUS.update(step=i, message=name)
            fetch_data.log(f"[{i}/{len(steps)}] {name}")
            fn()
            if i == 1:
                sig = _signature()
                old = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
                if not force and old.get("sig") == sig and (REPORT_DIR / "index.html").exists() and quant.OUT.exists():
                    fetch_data.log("資料沒有變，不用重算")
                    _STATUS.update(message="已是最新資料")
                    return
        state_path.write_text(json.dumps(dict(sig=sig, at=time.time())), encoding="utf-8")


def _update_thread(force):
    try:
        run_update(force)
        _STATUS.update(state="idle", finished=time.time())
        print("[radar] 更新完成", flush=True)
    except (Exception, SystemExit) as e:  # 資料不足時分析程式會丟 SystemExit
        print(f"[radar] 更新失敗：{e}", flush=True)
        _STATUS.update(state="error", error=str(e), finished=time.time())


def start_update(force=False):
    with _start_lock:
        if _STATUS["state"] == "updating":
            return False
        _STATUS.update(state="updating", step=0, message="準備中", error=None, started=time.time(), finished=None)
    threading.Thread(target=_update_thread, args=(force,), daemon=True, name="radar-update").start()
    return True


# ---------------------------------------------------------------- 個股頁、任選兩檔

def _not_found(q):
    return 404, dict(ok=False, error=f"找不到「{q}」：請輸入上市櫃普通股的代號或名稱")


def make_stock(q):
    from . import stock as S
    from .common import db
    from .fetch_data import log, trading_days
    with _gen_lock:
        con = db()
        try:
            r = S.resolve(con, q)
            if not r:
                return _not_found(q)
            code, name = r
            last = trading_days(con)[-1]
            ok = dict(ok=True, code=code, name=name, url=f"stocks/{code}.html", date=last)
            # 今天已經用目前版本的程式產生過，就直接開，不重抓
            e = S.page_index().get(code)
            if e and e.get("date") == last and e.get("v") == S.PAGE_VERSION and (S.STOCK_DIR / f"{code}.html").exists():
                return 200, ok
            log(f"產生個股分析 {code} {name}")
            S.write_page(S.analyze_stock(con, code, 60, S.load_class(), S.market_stats(con, last)))
            return 200, ok
        finally:
            con.close()


def make_pair(qa, qb, window):
    """任選兩檔的股價比值（第一次查的股票要抓分點資料，算主力 5 日集中度）。"""
    from . import ratio, stock as S
    from .common import db
    with _gen_lock:
        con = db()
        try:
            ra, rb = S.resolve(con, qa), S.resolve(con, qb)
            for q, r in ((qa, ra), (qb, rb)):
                if not r:
                    return _not_found(q)
            if ra[0] == rb[0]:
                return 400, dict(ok=False, error="請選兩檔不同的股票")
            data = ratio.pair_ratio(con, ra[0], rb[0], window)
            ind = dict(con.execute("SELECT code, industry FROM industry WHERE code IN (?, ?)", (ra[0], rb[0])).fetchall())
            data.update(ok=True, name_a=ra[1], name_b=rb[1], ind_a=ind.get(ra[0], ""), ind_b=ind.get(rb[0], ""))
            return 200, S.clean(data)
        finally:
            con.close()


def quant_view(code):
    """個股量化評估。只讀算好的檔案，不對外連線，更新中也能查。"""
    from . import quant
    import scheduler  # 估值、月營收用主站排程已經抓好的
    if not quant.OUT.exists():
        return 409, dict(ok=False, error="量化評估還沒算過：請到選單「籌碼 → 隔日沖分點」，按頁面上的「檢查更新」")
    out = quant.stock_view(code, scheduler.get("valuation", {}), scheduler.get("monthly_revenue", {}))
    if not out:
        return 404, dict(ok=False, error=f"{code} 沒有量化資料（只支援上市櫃普通股，而且最新一個交易日要有成交）")
    return 200, dict(out, ok=True)


def stock_news(code):
    """策略選股名單上的個股新聞標題：只當參考，不列入規則（沒有免費的歷史新聞可以回測）。"""
    import news
    from .common import db
    con = db()
    try:
        r = con.execute("SELECT name FROM quotes WHERE code=? ORDER BY date DESC LIMIT 1", (code,)).fetchone()
    finally:
        con.close()
    if not r:
        return 404, dict(ok=False, error="找不到這檔股票")
    return 200, dict(ok=True, name=r[0], data=news.fetch_ctee_news(limit=5, keyword=r[0], days=14))


# ---------------------------------------------------------------- 路由

def _api(name, qs, query):
    if name == "status":
        return 200, status()
    missing = missing_packages()
    if missing:
        return 503, dict(ok=False, error="籌碼雷達缺少套件：" + "、".join(missing) + "（python -m pip install -r radar/requirements.txt）")
    if name == "update":
        started = start_update(force="force" in query)
        return 200, dict(status(), ok=started)
    if name == "quant":
        try:
            return quant_view((qs.get("code") or [""])[0].strip())
        except Exception as e:
            return 500, dict(ok=False, error=f"計算失敗：{e}")
    if name == "news":
        return stock_news((qs.get("code") or [""])[0].strip())
    if name not in ("stock", "pair"):
        return 404, dict(ok=False, error="not found")
    if _STATUS["state"] == "updating":
        return 409, dict(ok=False, error="籌碼雷達資料更新中，請等更新完成再查")
    if not status()["ready"]:
        return 409, dict(ok=False, error="籌碼雷達還沒有資料，請先到選單「籌碼 → 隔日沖分點」準備資料")

    def arg(k, d=""):
        return (qs.get(k) or [d])[0].strip()

    try:
        if name == "stock":
            return make_stock(arg("q")) if arg("q") else (400, dict(ok=False, error="請輸入代號"))
        if not (arg("a") and arg("b")):
            return 400, dict(ok=False, error="請輸入兩檔股票")
        w = arg("w", "60")
        return make_pair(arg("a"), arg("b"), min(max(int(w) if w.isdigit() else 60, 20), 250))
    except (Exception, SystemExit) as e:  # 讓網頁看得到錯誤
        return 500, dict(ok=False, error=f"計算失敗：{e}")


_FILES = re.compile(r"(?:[a-z]+\.html|stocks/(?:\d{4}\.html|index\.js))")  # 只送得出這些檔名
_TYPES = {".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}


def handle(h, path, query):
    """h：server.py 的 Handler。path 以 /radar 開頭。"""
    if not ENABLED:
        h._send_json({"enabled": False, "error": "籌碼雷達已關閉（TST_RADAR=0）"}, 200 if path == "/radar/api/status" else 404)
        return
    if path == "/radar":
        h.send_response(301)
        h.send_header("Location", "/radar/")
        h.send_header("Content-Length", "0")
        h.end_headers()
        return
    rel = path[len("/radar/"):] or "index.html"
    if rel.startswith("api/"):
        code, body = _api(rel[4:], parse_qs(query), query)
        h._send_json(body, code)
        return
    if rel in ("static/theme.css", "static/theme.js"):
        f = STATIC / rel[7:]
        h._send_file(f, _TYPES[f.suffix])
        return
    missing = missing_packages()
    if missing:
        h._send_html(PAGE % (NEED_PACKAGES % "、".join(missing)))
        return
    from .common import REPORT_DIR
    f = REPORT_DIR / rel
    if _FILES.fullmatch(rel) and f.is_file():
        h._send_file(f, _TYPES[f.suffix])
    elif _FILES.fullmatch(rel) and not rel.startswith("stocks/") and not (REPORT_DIR / "index.html").exists():
        h._send_html(PAGE % FIRST_RUN)
    else:
        h._send_json({"error": "not found"}, 404)
