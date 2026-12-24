"""回補長期歷史（行情、三大法人、融資融券），給策略回測用。

用法：python -m radar.history 2023-01-01   → 存到 data/history.db，中斷可以續抓
跟網站每天用的 cache.db 分開：這份資料量大、只有重做回測時才需要。
"""
import datetime as dt
import re
import sqlite3
import sys
import threading
import time

from .common import DATA_DIR, DB_PATH, Throttled, is_common_stock, num
from . import fetch_data as F

HIST = DATA_DIR / "history.db"
SPLIT = dt.date(2025, 3, 31)  # 這天以後先抓（找策略用），之前的最後抓（驗收用）
SCHEMA = """
CREATE TABLE IF NOT EXISTS quotes(date TEXT, code TEXT, name TEXT, market TEXT, open REAL, high REAL, low REAL, close REAL,
  prev_close REAL, volume INTEGER, amount REAL, PRIMARY KEY(date, code));
CREATE TABLE IF NOT EXISTS inst(date TEXT, code TEXT, foreign_net INTEGER, trust_net INTEGER, dealer_net INTEGER, total_net INTEGER,
  PRIMARY KEY(date, code));
CREATE TABLE IF NOT EXISTS margin(date TEXT, code TEXT, fin_bal INTEGER, fin_limit INTEGER, sht_bal INTEGER, sht_limit INTEGER,
  PRIMARY KEY(date, code));
CREATE TABLE IF NOT EXISTS disposal(code TEXT, start TEXT, end TEXT, repeated INTEGER, PRIMARY KEY(code, start));
CREATE TABLE IF NOT EXISTS done(date TEXT, src TEXT, n INTEGER, PRIMARY KEY(date, src));
"""


def i(x):
    return int(num(x) or 0)


def twse_margin(d):
    j = F.twse.get(f"https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date={d:%Y%m%d}&selectType=ALL&response=json").json()
    if j.get("stat") != "OK":
        return None
    return [(r[0].strip(), i(r[6]), i(r[7]), i(r[12]), i(r[13])) for t in j.get("tables", [])
            if (t.get("fields") or [""])[0] == "代號" for r in t["data"] if is_common_stock(r[0].strip())]


def tpex_margin(d):
    j = F.tpex.get(f"https://www.tpex.org.tw/www/zh-tw/margin/balance?date={d:%Y}%2F{d:%m}%2F{d:%d}&response=json").json()
    t = (j.get("tables") or [{}])[0]
    if t.get("date") != f"{d.year - 1911}/{d:%m/%d}":
        return None
    return [(r[0].strip(), i(r[6]), i(r[9]), i(r[14]), i(r[17])) for r in t.get("data") or [] if is_common_stock(r[0].strip())]


def quotes_rows(rows):
    return [(r["code"], r["name"], r["market"], r["open"], r["high"], r["low"], r["close"], r["prev_close"], r["volume"], r["amount"])
            for r in rows]


def connect():
    con = sqlite3.connect(HIST, timeout=60)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def worker(phases, errors):
    """自己的連線，照順序抓完一組再抓下一組；每組是（來源, 資料表, 函式, 日期清單）。"""
    con = connect()
    for src, table, fn, days in phases:
        for k, d in enumerate(days):
            ds = d.isoformat()
            if con.execute("SELECT 1 FROM done WHERE date=? AND (src=? OR (src='twse_q' AND n=0))", (ds, src)).fetchone():
                continue  # 抓過了，或是休市
            try:
                rows = fn(d)
            except Exception as e:
                errors.append(f"{ds} {src}: {e}")
                print("ERR", errors[-1], flush=True)
                continue
            if not rows:
                if src == "twse_q" and d < dt.date.today() - dt.timedelta(days=1):
                    con.execute("INSERT OR REPLACE INTO done VALUES(?,?,0)", (ds, src))
                    con.commit()
                continue
            con.executemany(f"INSERT OR REPLACE INTO {table} VALUES({','.join('?' * (len(rows[0]) + 1))})", [(ds,) + r for r in rows])
            con.execute("INSERT OR REPLACE INTO done VALUES(?,?,?)", (ds, src, len(rows)))
            con.commit()
        print(time.strftime("%H:%M:%S"), src, "完成到", days[-1] if days else "-", flush=True)
    con.close()


def copy_cache(con):
    """網站已經有的行情、融資直接複製過來，不用重抓。"""
    con.execute("ATTACH DATABASE ? AS c", (str(DB_PATH),))
    con.execute("INSERT OR IGNORE INTO quotes SELECT date,code,name,market,open,high,low,close,prev_close,volume,amount FROM c.quotes")
    con.execute("INSERT OR IGNORE INTO margin SELECT date,code,fin_bal,fin_limit,sht_bal,sht_limit FROM c.margin")
    for src in ("twse_q", "tpex_q"):
        con.execute("INSERT OR IGNORE INTO done SELECT date,?,is_trading FROM c.days", (src,))
    for src in ("twse_m", "tpex_m"):
        con.execute("INSERT OR IGNORE INTO done SELECT date,?,n FROM c.margin_fetched", (src,))
    con.commit()
    con.execute("DETACH DATABASE c")


def save_disposal(start):
    """上市、上櫃處置股歷史（起訖日、是不是第二次以上的處置），一年查一次。"""
    con = connect()
    for y in range(start.year, dt.date.today().year + 1):
        rows = []
        j = F.twse.get(f"https://www.twse.com.tw/rwd/zh/announcement/punish?response=json&startDate={y}0101&endDate={y}1231").json()
        got = [(r[2], r[6], r[7]) for r in j.get("data") or []]
        j = F.tpex.get(f"https://www.tpex.org.tw/www/zh-tw/bulletin/disposal?startDate={y}%2F01%2F01&endDate={y}%2F12%2F31&response=json").json()
        got += [(r[2], r[5], r[7]) for r in (j.get("tables") or [{}])[0].get("data") or []]
        for code, period, step in got:
            code = str(code).strip()
            if is_common_stock(code):
                a, b = re.split(r"[～~]", str(period))[:2]
                rows.append((code, F._roc(a), F._roc(b), int("第一次" not in str(step))))
        con.executemany("INSERT OR REPLACE INTO disposal VALUES(?,?,?,?)", rows)
        con.commit()
        print("處置股", y, len(rows), flush=True)
    con.close()


def main(start):
    F.twse, F.tpex = Throttled(2.6), Throttled(2.0)
    con = connect()
    copy_cache(con)
    con.close()
    d0, d, days = dt.date.fromisoformat(start), dt.date.today(), []
    while d >= d0:
        if d.weekday() < 5:
            days.append(d)
        d -= dt.timedelta(days=1)

    def tq(d):
        got = F._twse_day(d)
        return quotes_rows(got[0]) if got else None

    recent, old = [x for x in days if x >= SPLIT], [x for x in days if x < SPLIT]
    tw = dict(q=("twse_q", "quotes", tq), i=("twse_i", "inst", F.twse_inst), m=("twse_m", "margin", twse_margin))
    tp = dict(q=("tpex_q", "quotes", lambda d: quotes_rows(F._tpex_day(d))), i=("tpex_i", "inst", F.tpex_inst), m=("tpex_m", "margin", tpex_margin))
    order = [("q", recent), ("i", recent), ("q", old), ("i", old), ("m", recent), ("m", old)]
    plan = lambda src, k, n: [src[a] + (ds[k::n],) for a, ds in order]
    errors = []
    save_disposal(d0)
    # 證交所回應慢，兩條執行緒輪流抓；請求間隔由 Throttled 統一控制，不會因此變密
    ts = [threading.Thread(target=worker, args=(ph, errors)) for ph in (plan(tw, 0, 2), plan(tw, 1, 2), plan(tp, 0, 1))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    print("完成", len(errors), "個錯誤", flush=True)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "2023-01-01")
