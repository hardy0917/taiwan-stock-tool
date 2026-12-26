"""
全市場每日收盤行情的本機資料庫（scan_data/quotes.db，不進版控），給「今日進場訊號」掃描用。

證交所、櫃買中心各有一個「某一天全部股票收盤行情」的端點，所以不管有幾檔股票，每天只要
兩個請求就能更新。第一次使用要往回補 120 個交易日：籌碼雷達的資料庫裡有就直接複製，
沒有才一天一天抓（大約 10 分鐘，中途關掉沒關係，下次接著抓）。

參考價（ref）是算漲跌的基準。除權息、減資那天它跟前一天收盤價不一樣，可以拿來還原股價；
但證交所除權息當天不給參考價，那幾天的 ref 會是 None，要精準的還原價請用 signals.load_series。

只用標準函式庫。
"""
import datetime as dt
import json
import sqlite3
import threading
import time
import urllib.request

from app_core import BASE_DIR, HEADERS, throttled_urlopen

DATA_DIR = BASE_DIR / "scan_data"
DB_FILE = DATA_DIR / "quotes.db"
RADAR_DB = BASE_DIR / "radar" / "data" / "cache.db"
NEED_DAYS = 120   # 季線要 60 天、再加上判斷季線方向和 RSI 暖機
KEEP_DAYS = 170
READY_HOUR = 14   # 當天的收盤行情大約 14 點以後才會公布
PAUSE = 3.0       # 證交所對連續請求很敏感，兩天之間停一下

SCHEMA = """
CREATE TABLE IF NOT EXISTS quotes(code TEXT, date TEXT, name TEXT, open REAL, high REAL, low REAL, close REAL,
  ref REAL, volume INTEGER, amount REAL, PRIMARY KEY(code, date)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS quotes_date ON quotes(date);
CREATE TABLE IF NOT EXISTS days(date TEXT PRIMARY KEY, trading INTEGER);
"""
_write_lock = threading.Lock()


def connect():
    DATA_DIR.mkdir(exist_ok=True)
    con = sqlite3.connect(DB_FILE, timeout=20)
    con.executescript(SCHEMA)
    return con


def taipei_now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(hours=8)


def is_stock(code):
    return len(code) == 4 and code.isdigit() and code[0] != "0"  # 只要普通股，不含 ETF、權證、特別股


def _num(x):
    try:
        return float(str(x).replace(",", ""))
    except ValueError:
        return None


def _get(url):
    with throttled_urlopen(urllib.request.Request(url, headers=HEADERS), timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def parse_twse(j):
    """MI_INDEX → [(代號, 名稱, 開, 高, 低, 收, 參考價, 股數, 金額)]；休市或還沒公布回傳 None。"""
    if j.get("stat") != "OK":
        return None
    rows = []
    for t in j.get("tables", []):
        if (t.get("fields") or [""])[0] != "證券代號":
            continue
        for r in t["data"]:
            code = r[0].strip()
            if not is_stock(code):
                continue
            close, chg, sign = _num(r[8]), _num(r[10]), r[9]
            ref = None
            if close is not None and chg is not None and "X" not in sign.upper():
                ref = round(close - chg if "+" in sign else close + chg if "-" in sign else close, 2)
            rows.append((code, r[1].strip(), _num(r[5]), _num(r[6]), _num(r[7]), close, ref, int(_num(r[2]) or 0), _num(r[4]) or 0))
    return rows


def parse_tpex(j, day):
    tables = j.get("tables") or []
    if not tables or not tables[0].get("data") or tables[0].get("date") != f"{day.year - 1911}/{day:%m/%d}":
        return None
    rows = []
    for r in tables[0]["data"]:
        code = r[0].strip()
        if is_stock(code):
            close, chg = _num(r[2]), _num(r[3])
            ref = round(close - chg, 2) if close is not None and chg is not None else None
            rows.append((code, r[1].strip(), _num(r[4]), _num(r[5]), _num(r[6]), close, ref, int(_num(r[7]) or 0), _num(r[8]) or 0))
    return rows


def _save(con, day, rows):
    with _write_lock, con:
        con.executemany("INSERT OR REPLACE INTO quotes(code,name,open,high,low,close,ref,volume,amount,date) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        [r + (day,) for r in rows])
        con.execute("INSERT OR REPLACE INTO days VALUES(?,1)", (day,))


def _fetch_day(con, day):
    """抓一天。True 交易日、False 休市、None 還沒公布（上市、上櫃都齊了才算數，不存半套）。"""
    recent = day >= taipei_now().date() - dt.timedelta(days=1)
    twse = parse_twse(_get(f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={day:%Y%m%d}&type=ALLBUT0999&response=json"))
    if twse is None:
        if not recent:
            with _write_lock, con:
                con.execute("INSERT OR REPLACE INTO days VALUES(?,0)", (day.isoformat(),))
        return None if recent else False
    tpex = parse_tpex(_get(f"https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date={day:%Y}%2F{day:%m}%2F{day:%d}&type=EW&response=json"), day)
    if len(twse) < 500 or not tpex or len(tpex) < 300:
        if recent:
            return None
        raise RuntimeError(f"{day} 的行情不完整")
    _save(con, day.isoformat(), twse + tpex)
    return True


def _copy_from_radar(con):
    """籌碼雷達抓過的日子直接拿來用，不用重抓。"""
    if not RADAR_DB.exists():
        return
    known = {r[0] for r in con.execute("SELECT date FROM days")}
    try:
        src = sqlite3.connect(f"{RADAR_DB.as_uri()}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return
    try:
        days = src.execute("SELECT date, is_trading FROM days ORDER BY date DESC LIMIT ?", (KEEP_DAYS + 20,)).fetchall()
        for day, trading in days:
            if day in known:
                continue
            if not trading:
                with _write_lock, con:
                    con.execute("INSERT OR REPLACE INTO days VALUES(?,0)", (day,))
                continue
            rows = src.execute("SELECT code,name,open,high,low,close,prev_close,volume,amount FROM quotes WHERE date=?", (day,)).fetchall()
            rows = [r for r in rows if is_stock(r[0])]
            if len(rows) > 800:
                _save(con, day, rows)
    except sqlite3.Error:
        pass  # 籌碼雷達正在更新或版本不同，就改用網路抓
    finally:
        src.close()


def sync(progress=lambda done, total: None):
    """補齊最近 NEED_DAYS 個交易日，回傳最新的交易日（YYYY-MM-DD）。"""
    con = connect()
    try:
        _copy_from_radar(con)
        known = dict(con.execute("SELECT date, trading FROM days"))
        now, have, fetched = taipei_now(), 0, 0
        day = now.date() if now.hour >= READY_HOUR else now.date() - dt.timedelta(days=1)
        while have < NEED_DAYS:
            if day.weekday() < 5:
                ok = known.get(day.isoformat())
                if ok is None:
                    if fetched:
                        time.sleep(PAUSE)
                    ok = _fetch_day(con, day)
                    fetched += 1
                if ok:
                    have += 1
                    progress(have, NEED_DAYS)
            day -= dt.timedelta(days=1)
        old = con.execute("SELECT date FROM days WHERE trading=1 ORDER BY date DESC LIMIT 1 OFFSET ?", (KEEP_DAYS,)).fetchone()
        if old:
            with _write_lock, con:
                con.execute("DELETE FROM quotes WHERE date<=?", old)
                con.execute("DELETE FROM days WHERE date<=?", old)
        return con.execute("SELECT max(date) FROM days WHERE trading=1").fetchone()[0]
    finally:
        con.close()


def load_all():
    """{代號: [(date, name, open, high, low, close, ref, volume, amount), …]}，日期由舊到新，沒成交的日子跳過。"""
    con = connect()
    try:
        out = {}
        for r in con.execute("SELECT code,date,name,open,high,low,close,ref,volume,amount FROM quotes "
                             "WHERE close>0 AND open>0 AND high>=low AND low>0 ORDER BY code, date"):
            out.setdefault(r[0], []).append(r[1:])
        return out
    finally:
        con.close()


def latest_day():
    """最近一個交易日的全部普通股（上市＋上櫃），給漲跌排行用。還沒有資料回傳 None。除權息當天證交所不給參考價，pct 是 None。"""
    if not DB_FILE.exists():
        return None
    con = connect()
    try:
        day = con.execute("SELECT max(date) FROM days WHERE trading=1").fetchone()[0]
        rows = con.execute("SELECT code, name, close, ref, volume FROM quotes WHERE date=? AND close>0", (day,)).fetchall() if day else []
    finally:
        con.close()
    return {"date": day, "data": [{"code": c, "name": n, "close": p, "pct": round((p / ref - 1) * 100, 2) if ref else None, "volume": v}
                                  for c, n, p, ref, v in rows]} if rows else None


def trading_days():
    """資料庫裡的交易日，由舊到新。"""
    con = connect()
    try:
        return [r[0] for r in con.execute("SELECT date FROM days WHERE trading=1 ORDER BY date")]
    finally:
        con.close()


def rows_after(code, day):
    """某檔股票在 day 之後的官方日K（Yahoo 還沒更新到最新一天時用來補）。
    回傳 (資料庫的最新交易日, [(date, open, high, low, close, volume), …])；還沒有資料庫時是 (None, [])。"""
    if not DB_FILE.exists():
        return None, []
    try:
        con = sqlite3.connect(f"{DB_FILE.as_uri()}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return None, []
    try:
        last = con.execute("SELECT max(date) FROM days WHERE trading=1").fetchone()[0]
        rows = con.execute("SELECT date,open,high,low,close,volume FROM quotes WHERE code=? AND date>? "
                           "AND close>0 AND open>0 AND low>0 ORDER BY date", (code, day)).fetchall()
        return last, rows
    except sqlite3.Error:
        return None, []
    finally:
        con.close()
