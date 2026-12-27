"""改完程式先跑這支：python tools/check.py。只印有問題的地方，最後一行是總結。

檢查：Python 語法、前端語法、JS 用到的 #id 在 index.html 找得到、每個 API 和籌碼雷達頁面有回應。
API 的部分要先把伺服器開著（port 8787）；沒開就只做前面三項。"""
import json
import pathlib
import py_compile
import re
import subprocess
import sys
import tempfile
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parent.parent
BASE = "http://localhost:8787"
# 路徑 → 回傳的 JSON 裡一定要有內容的欄位（None＝只要是 200 就好）
APIS = {"/api/indices": None, "/api/day_all": "data", "/api/latest_day": "data", "/api/stock_directory": "data", "/api/history?code=2330": "rows",
        "/api/signals?code=2330": None, "/api/signal_scan": None, "/api/signal_track": None, "/api/market_bottom": "levels", "/api/market_forecast": None,
        "/api/sector_flow": "data", "/api/sector_rotation": None, "/api/disposition": "data", "/api/attention": None, "/api/disposition_watch": None,
        "/api/news": None, "/api/institutional_screener": None, "/api/screener": None, "/api/fundamentals?code=2330": None, "/api/holders?code=2330": None,
        "/radar/api/status": None, "/radar/api/today": None, "/radar/api/quant?code=2330": None}
PAGES = ["index", "sectors", "strategy"]
bad, n = [], 0


def test(name, fn):
    global n
    n += 1
    try:
        msg = fn()
    except Exception as e:
        msg = str(e)[:200]
    if msg:
        bad.append(f"✗ {name}：{msg}")


def node_check():
    with tempfile.TemporaryDirectory() as d:
        f = pathlib.Path(d) / "app.js"
        f.write_text("\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / "static/js").glob("*.js"))), encoding="utf-8")
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True, encoding="utf-8")
        return r.stderr[-400:] if r.returncode else None


def missing_ids():
    js = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "static/js").glob("*.js"))
    have = set(re.findall(r'\bid="([\w-]+)"', (ROOT / "static/index.html").read_text(encoding="utf-8") + js)) | set(re.findall(r'\.id = "([\w-]+)"', js))
    lost = sorted(set(re.findall(r'\$\("#([\w-]+)"\)', js)) - have)
    return "index.html 沒有這些 id：" + "、".join(lost) if lost else None


def get(path, field=None):
    with urllib.request.urlopen(BASE + path, timeout=90) as r:
        text = r.read().decode("utf-8")
    if field is None:
        return None
    body = json.loads(text)
    return None if body.get(field) else f"{field} 是空的 {str(body)[:120]}"


for p in [*ROOT.glob("*.py"), *ROOT.glob("radar/*.py"), *ROOT.glob("homepage/*.py"), *ROOT.glob("tools/*.py")]:
    test(p.relative_to(ROOT), lambda: py_compile.compile(str(p), doraise=True) and None)
test("前端語法", node_check)
test("前端 id", missing_ids)
try:
    urllib.request.urlopen(BASE + "/api/health", timeout=5)
    for path, field in APIS.items():
        test(path, lambda: get(path, field))
    for page in PAGES:
        test(f"/radar/{page}.html", lambda: get(f"/radar/{page}.html"))
except OSError:
    print("伺服器沒開，跳過 API 檢查")
print("\n".join(bad) if bad else f"全部通過（{n} 項）")
sys.exit(bool(bad))
