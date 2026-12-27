"""籌碼雷達共用：路徑、SQLite、限速 HTTP、價格工具。"""
import math
import re
import sqlite3
import sys
import threading
import time
from pathlib import Path

import numpy as np
import requests

from app_core import outbound_slot

# 跟 app_core.BASE_DIR 同樣的規則：打包成 exe 時，radar/ 跟 static/ 一樣放在 exe 旁邊
HOME = (Path(sys.executable).resolve().parent / "radar" if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent)
ROOT = HOME / "templates"
DATA_DIR = HOME / "data"      # 資料庫和統計快取（.gitignore 排除）
REPORT_DIR = HOME / "report"  # 產生出來的頁面（.gitignore 排除）
DB_PATH = DATA_DIR / "cache.db"

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"

# MoneyDJ 系統的券商網站（資料相同），每個主機一個執行緒、各自限速
DJ_HOSTS = [
    "fubon-ebrokerdj.fbs.com.tw",
    "jdata.yuanta.com.tw",
    "concords.moneydj.com",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS days(
  date TEXT PRIMARY KEY, is_trading INTEGER, taiex REAL, taiex_pct REAL, checked_at REAL);
CREATE TABLE IF NOT EXISTS quotes(
  date TEXT, code TEXT, name TEXT, market TEXT,
  open REAL, high REAL, low REAL, close REAL, prev_close REAL,
  volume INTEGER, amount REAL, bid_vol INTEGER, ask_vol INTEGER,
  limit_price REAL, is_limit_up INTEGER,
  PRIMARY KEY(date, code));
CREATE INDEX IF NOT EXISTS quotes_lu ON quotes(is_limit_up, date);
CREATE TABLE IF NOT EXISTS zco(
  date TEXT, code TEXT, side TEXT, rank INTEGER,
  branch TEXT, branch_id TEXT, broker_id TEXT,
  buy INTEGER, sell INTEGER, net INTEGER, pct REAL,
  PRIMARY KEY(date, code, side, rank));
CREATE INDEX IF NOT EXISTS zco_branch ON zco(branch_id, date);
CREATE TABLE IF NOT EXISTS zco_fetched(
  date TEXT, code TEXT, n_buy INTEGER, n_sell INTEGER, fetched_at REAL,
  PRIMARY KEY(date, code));
CREATE TABLE IF NOT EXISTS zco0(
  code TEXT, branch_id TEXT, date TEXT, buy INTEGER, sell INTEGER, net INTEGER,
  PRIMARY KEY(code, branch_id, date));
CREATE TABLE IF NOT EXISTS margin(
  date TEXT, code TEXT, fin_buy INTEGER, fin_sell INTEGER, fin_repay INTEGER, fin_bal INTEGER, fin_limit INTEGER,
  sht_buy INTEGER, sht_sell INTEGER, sht_repay INTEGER, sht_bal INTEGER, sht_limit INTEGER, offset INTEGER, note TEXT,
  PRIMARY KEY(date, code));
CREATE TABLE IF NOT EXISTS margin_fetched(date TEXT PRIMARY KEY, n INTEGER);
CREATE TABLE IF NOT EXISTS inst(
  date TEXT, code TEXT, foreign_net INTEGER, trust_net INTEGER, dealer_net INTEGER, total_net INTEGER,
  PRIMARY KEY(date, code));
CREATE TABLE IF NOT EXISTS industry(
  code TEXT PRIMARY KEY, name TEXT, market TEXT, industry TEXT, updated_at REAL);
CREATE TABLE IF NOT EXISTS disposal(
  code TEXT, start TEXT, end TEXT, PRIMARY KEY(code, start));
CREATE TABLE IF NOT EXISTS revenue(
  ym TEXT, code TEXT, rev REAL, last_year REAL, PRIMARY KEY(ym, code));
CREATE TABLE IF NOT EXISTS revenue_fetched(
  ym TEXT, market TEXT, n INTEGER, fetched_at REAL, PRIMARY KEY(ym, market));
CREATE TABLE IF NOT EXISTS fut_inst(date TEXT PRIMARY KEY, net INTEGER);
CREATE TABLE IF NOT EXISTS taiex(
  date TEXT PRIMARY KEY, open REAL, high REAL, low REAL, close REAL);
CREATE TABLE IF NOT EXISTS zco0_fetched(
  code TEXT, branch_id TEXT, start TEXT, end TEXT, fetched_at REAL,
  PRIMARY KEY(code, branch_id, start, end));
"""


def db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=60, check_same_thread=False)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


class Throttled:
    """每個主機一個 session，兩次請求至少間隔 min_gap 秒，失敗自動重試。"""

    def __init__(self, min_gap):
        self.min_gap = min_gap
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA})
        self.last = 0.0
        self.lock = threading.Lock()

    def get(self, url, tries=4, timeout=30):
        err = None
        for i in range(tries):
            with self.lock:
                wait = self.last + self.min_gap - time.time()
                if wait > 0:
                    time.sleep(wait)
                self.last = time.time()
            try:
                with outbound_slot():  # 跟主站共用同一個對外流量上限
                    r = self.s.get(url, timeout=timeout)
                if r.status_code == 200:
                    return r
                err = f"HTTP {r.status_code}"
            except requests.RequestException as e:
                err = str(e)
            time.sleep(3 * (i + 1) ** 2)
        raise RuntimeError(f"GET failed {url}: {err}")


def num(x):
    """'1,234.5' -> 1234.5；'--'、空字串等 -> None"""
    if x is None:
        return None
    x = str(x).replace(",", "").strip()
    if re.fullmatch(r"[+-]?\d+(\.\d+)?", x):
        return float(x)
    return None


def clean(o, digits=6):
    """把 NaN／inf／numpy 型別轉成 JSON 可用的值；digits=None 不四捨五入。"""
    if isinstance(o, dict):
        return {k: clean(v, digits) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v, digits) for v in o]
    if isinstance(o, (np.bool_, bool)):
        return bool(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, (float, np.floating)):
        return None if not math.isfinite(o) else float(o) if digits is None else round(float(o), digits)
    return o


def tick(p):
    return 0.01 if p < 10 else 0.05 if p < 50 else 0.1 if p < 100 else 0.5 if p < 500 else 1 if p < 1000 else 5


def limit_up_price(prev):
    raw = prev * 1.1
    t = tick(raw)
    return round(math.floor(raw / t + 1e-9) * t, 2)


def is_common_stock(code):
    return bool(re.fullmatch(r"[1-9]\d{3}", code))
