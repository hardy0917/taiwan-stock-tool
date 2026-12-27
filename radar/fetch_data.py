"""抓資料：證交所/櫃買每日行情 → 找漲停股 → 抓券商分點進出（MoneyDJ 主力進出頁）。

所有結果存在 data/cache.db，已抓過的不會重抓。
"""
import datetime as dt
import queue
import re
import threading
import time

from .common import (DJ_HOSTS, Throttled, db, is_common_stock, limit_up_price, num)

BIG_BUY_NTD = 30_000_000  # 買超 3,000 萬以上才算「大買」
FLIP_RATIO = 0.7          # 隔天賣掉 7 成以上

twse = Throttled(3.0)
tpex = Throttled(2.0)
mops = Throttled(3.0)
finmind = Throttled(3.0)
dj = {h: Throttled(0.7) for h in DJ_HOSTS}
db_lock = threading.Lock()


last_log = ""  # 最後一行進度，網頁第一次準備資料時會顯示


def log(*a):
    global last_log
    last_log = " ".join(map(str, a))
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------------------------------------------------------------- 每日行情

def _twse_day(d):
    url = f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={d:%Y%m%d}&type=ALLBUT0999&response=json"
    j = twse.get(url).json()
    if j.get("stat") != "OK":
        return None
    rows, taiex, taiex_pct = [], None, None
    for t in j.get("tables", []):
        fields = t.get("fields") or []
        for r in t.get("data", []):
            if r and r[0] == "發行量加權股價指數" and taiex is None:
                taiex = num(r[1])
                p = num(r[4])
                if p is not None:
                    taiex_pct = -abs(p) if "-" in r[2] else abs(p)
        if fields and fields[0] == "證券代號":
            for r in t["data"]:
                code = r[0].strip()
                if not is_common_stock(code):
                    continue
                close, chg = num(r[8]), num(r[10])
                sign = r[9]
                prev = None
                if close is not None and chg is not None and ("+" in sign or "-" in sign or chg == 0):
                    prev = round(close - chg if "+" in sign else close + chg if "-" in sign else close, 2)
                rows.append(dict(code=code, name=r[1].strip(), market="TWSE",
                                 open=num(r[5]), high=num(r[6]), low=num(r[7]), close=close, prev_close=prev,
                                 volume=int(num(r[2]) or 0), amount=num(r[4]) or 0,
                                 bid_vol=int(num(r[12]) or 0), ask_vol=int(num(r[14]) or 0)))
    return rows, taiex, taiex_pct


def _tpex_day(d):
    url = f"https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date={d:%Y}%2F{d:%m}%2F{d:%d}&type=EW&response=json"
    j = tpex.get(url).json()
    tabs = j.get("tables") or []
    if not tabs or not tabs[0].get("data"):
        return []
    roc = f"{d.year - 1911}/{d:%m/%d}"
    if tabs[0].get("date") != roc:
        raise RuntimeError(f"TPEx date mismatch {tabs[0].get('date')} != {roc}")
    rows = []
    for r in tabs[0]["data"]:
        code = r[0].strip()
        if not is_common_stock(code):
            continue
        close, chg = num(r[2]), num(r[3])
        prev = round(close - chg, 2) if close is not None and chg is not None else None
        rows.append(dict(code=code, name=r[1].strip(), market="TPEx",
                         open=num(r[4]), high=num(r[5]), low=num(r[6]), close=close, prev_close=prev,
                         volume=int(num(r[7]) or 0), amount=num(r[8]) or 0,
                         bid_vol=int(num(r[11]) or 0), ask_vol=int(num(r[13]) or 0)))
    return rows


def load_day(con, d):
    """抓一天的行情。回傳 True=交易日、False=休市、None=資料還沒出來。"""
    ds = d.isoformat()
    got = _twse_day(d)
    if got is None:
        if d >= dt.date.today() - dt.timedelta(days=1):
            return None  # 今天/昨天可能只是還沒收盤，不記成休市
        con.execute("INSERT OR REPLACE INTO days VALUES(?,?,?,?,?)", (ds, 0, None, None, time.time()))
        con.commit()
        return False
    rows, taiex, taiex_pct = got
    rows += _tpex_day(d)
    for r in rows:
        lp = limit_up_price(r["prev_close"]) if r["prev_close"] else None
        r["limit_price"] = lp
        r["is_limit_up"] = int(bool(lp and r["close"] and abs(r["close"] - lp) < 1e-6 and r["close"] > r["prev_close"]))
    con.executemany(
        "INSERT OR REPLACE INTO quotes VALUES(:date,:code,:name,:market,:open,:high,:low,:close,:prev_close,"
        ":volume,:amount,:bid_vol,:ask_vol,:limit_price,:is_limit_up)",
        [dict(r, date=ds) for r in rows])
    con.execute("INSERT OR REPLACE INTO days VALUES(?,?,?,?,?)", (ds, 1, taiex, taiex_pct, time.time()))
    con.commit()
    n_lu = sum(r["is_limit_up"] for r in rows)
    log(f"{ds} 行情 {len(rows)} 檔，漲停 {n_lu} 檔")
    return True


def ensure_days(con, n_trading):
    """確保最近 n_trading 個交易日的行情都在資料庫裡。"""
    known = dict(con.execute("SELECT date, is_trading FROM days"))
    d = dt.date.today()
    have = 0
    while have < n_trading:
        if d.weekday() < 5:
            ds = d.isoformat()
            if ds in known:
                ok = bool(known[ds])
            else:
                ok = load_day(con, d)
            if ok:
                have += 1
        d -= dt.timedelta(days=1)
    return trading_days(con)


def trading_days(con):
    return [r[0] for r in con.execute("SELECT date FROM days WHERE is_trading=1 ORDER BY date")]


# ---------------------------------------------------------------- 分點進出

ROW_RE = re.compile(r"<TR[^>]*>(.*?)</tr>", re.S | re.I)
TD_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)
A_RE = re.compile(r"zco0\.djhtm\?a=\w+&b=(\w+)&BHID=(\w+)\">([^<]+)</a>")


def parse_zco(html, ds):
    m = re.search(r"getYMD1 = '([^']+)'.*?getYMD2 = '([^']+)'", html, re.S)
    want = ds.replace("-", "/")
    if not m or m.group(1) != want or m.group(2) != want:
        raise RuntimeError(f"zco date mismatch: {m and m.groups()} != {want}")
    buys, sells = [], []
    for tr in ROW_RE.findall(html):
        tds = TD_RE.findall(tr)
        if len(tds) != 10:
            continue
        for side, cells, out in (("B", tds[:5], buys), ("S", tds[5:], sells)):
            a = A_RE.search(cells[0])
            if not a:
                continue
            out.append(dict(side=side, rank=len(out) + 1, branch=a.group(3).strip(),
                            branch_id=a.group(1), broker_id=a.group(2),
                            buy=int(num(re.sub("<[^>]+>", "", cells[1])) or 0),
                            sell=int(num(re.sub("<[^>]+>", "", cells[2])) or 0),
                            net=int(num(re.sub("<[^>]+>", "", cells[3])) or 0),
                            pct=num(re.sub("<[^>]+>|%", "", cells[4]))))
    return buys, sells


def parse_zco0(html):
    out = []
    for tr in ROW_RE.findall(html):
        tds = [re.sub("<[^>]+>", "", t).strip() for t in TD_RE.findall(tr)]
        if len(tds) == 5 and re.fullmatch(r"\d{4}/\d\d/\d\d", tds[0]):
            out.append(dict(date=tds[0].replace("/", "-"), buy=int(num(tds[1]) or 0),
                            sell=int(num(tds[2]) or 0), net=int(num(tds[4]) or 0)))
    return out


def _run_jobs(con, jobs, do_one, label):
    """把工作分給每個 MoneyDJ 主機一個執行緒。"""
    if not jobs:
        return
    q = queue.Queue()
    for j in jobs:
        q.put(j)
    done = [0]
    errors = []
    t0 = time.time()

    def worker(host):
        while True:
            try:
                job = q.get_nowait()
            except queue.Empty:
                return
            try:
                result = do_one(host, job)
                with db_lock:
                    result(con)
                    con.commit()
            except Exception as e:  # 單一失敗不中斷，下次執行會補抓
                errors.append((job, str(e)[:200]))
            with db_lock:
                done[0] += 1
                n = done[0]
            if n % 50 == 0 or n == len(jobs):
                el = time.time() - t0
                eta = el / n * (len(jobs) - n)
                log(f"{label} {n}/{len(jobs)}  剩約 {eta/60:.1f} 分鐘  失敗 {len(errors)}")

    ths = [threading.Thread(target=worker, args=(h,)) for h in DJ_HOSTS]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    for job, e in errors[:10]:
        log("失敗:", job, e)


def fetch_zco_one(host, job):
    ds, code = job
    url = f"https://{host}/z/zc/zco/zco.djhtm?a={code}&e={ds}&f={ds}"
    html = dj[host].get(url).content.decode("big5", "replace")
    buys, sells = parse_zco(html, ds)

    def save(con):
        con.execute("DELETE FROM zco WHERE date=? AND code=?", (ds, code))
        con.executemany("INSERT INTO zco VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        [(ds, code, r["side"], r["rank"], r["branch"], r["branch_id"], r["broker_id"],
                          r["buy"], r["sell"], r["net"], r["pct"]) for r in buys + sells])
        con.execute("INSERT OR REPLACE INTO zco_fetched VALUES(?,?,?,?,?)",
                    (ds, code, len(buys), len(sells), time.time()))
    return save


def fetch_zco0_one(host, job):
    code, branch_id, broker_id, start, end = job
    s = dt.date.fromisoformat(start)
    e = dt.date.fromisoformat(end)
    url = (f"https://{host}/z/zc/zco/zco0/zco0.djhtm?A={code}&BHID={broker_id}&b={branch_id}"
           f"&C=1&D={s.year}-{s.month}-{s.day}&E={e.year}-{e.month}-{e.day}&ver=V3")
    rows = parse_zco0(dj[host].get(url).content.decode("big5", "replace"))

    def save(con):
        con.executemany("INSERT OR REPLACE INTO zco0 VALUES(?,?,?,?,?,?)",
                        [(code, branch_id, r["date"], r["buy"], r["sell"], r["net"]) for r in rows])
        con.execute("INSERT OR REPLACE INTO zco0_fetched VALUES(?,?,?,?,?)",
                    (code, branch_id, start, end, time.time()))
    return save


def ensure_zco(con, days):
    """漲停當天 + 隔天的分點進出。新的日期先抓。"""
    nxt = {days[i]: days[i + 1] for i in range(len(days) - 1)}
    lu = con.execute(
        f"SELECT date, code FROM quotes WHERE is_limit_up=1 AND date IN ({','.join('?' * len(days))})",
        days).fetchall()
    need = set()
    for ds, code in lu:
        need.add((ds, code))
        if ds in nxt:
            need.add((nxt[ds], code))
    have = set(con.execute("SELECT date, code FROM zco_fetched"))
    jobs = sorted(need - have, reverse=True)
    log(f"分點進出：需要 {len(need)} 筆，已有 {len(need) - len(jobs)}，要抓 {len(jobs)}")
    _run_jobs(con, jobs, fetch_zco_one, "分點進出")


def ensure_zco0(con, days):
    """隔天不在前 15 大買賣超、又無法確定有沒有賣到 7 成的，抓單一分點明細補齊。"""
    nxt = {days[i]: days[i + 1] for i in range(len(days) - 1)}
    rows = con.execute("""
        SELECT z.date, z.code, z.branch_id, z.broker_id, z.net, q.close
        FROM zco z JOIN quotes q ON q.date=z.date AND q.code=z.code
        WHERE z.side='B' AND q.is_limit_up=1 AND z.net*q.close*1000 >= ?""", (BIG_BUY_NTD,)).fetchall()
    fetched = {(r[0], r[1]) for r in con.execute("SELECT date, code FROM zco_fetched")}
    have0 = {(r[0], r[1], r[2]) for r in con.execute("SELECT code, branch_id, date FROM zco0")}
    have0 |= {(r[0], r[1], r[2]) for r in con.execute("SELECT code, branch_id, end FROM zco0_fetched")}
    jobs = []
    for ds, code, bid, brk, net, close in rows:
        d1 = nxt.get(ds)
        if not d1 or (d1, code) not in fetched or (code, bid, d1) in have0:
            continue
        lst = con.execute("SELECT side, rank, branch_id, net FROM zco WHERE date=? AND code=?", (d1, code)).fetchall()
        if any(r[2] == bid for r in lst):
            continue
        sells = sorted([r for r in lst if r[0] == "S"], key=lambda r: r[1])
        if len(sells) < 15:
            continue  # 賣超名單沒滿 15 家 → 這個分點沒有淨賣，確定
        if sells[-1][3] < FLIP_RATIO * net:
            continue  # 第 15 名賣超都不到 7 成 → 確定沒賣到 7 成
        jobs.append((code, bid, brk, ds, d1))
    log(f"單一分點補查：{len(jobs)} 筆")
    _run_jobs(con, jobs, fetch_zco0_one, "單一分點")


def ensure_taiex(con):
    """加權指數每日開高低收（證交所每月一頁），給選股方法判斷大盤在月線、季線的上面還是下面。"""
    have = {r[0] for r in con.execute("SELECT DISTINCT substr(date,1,7) FROM taiex")}
    # 月中抓過一次、之後隔了一段時間才再更新，那個月後半會缺，有缺交易日的月份要重抓
    have -= {r[0] for r in con.execute("SELECT DISTINCT substr(date,1,7) FROM days WHERE is_trading=1 AND date NOT IN (SELECT date FROM taiex)")}
    today = dt.date.today()
    first = con.execute("SELECT MIN(date) FROM days").fetchone()[0]
    months = []
    y, m = (int(first[:4]) if first else today.year) - 1, 1   # 多抓一年，資料庫第一天就算得出季線
    while (y, m) <= (today.year, today.month):
        ym = f"{y}-{m:02d}"
        if ym not in have or (y, m) >= ((today - dt.timedelta(days=7)).year, (today - dt.timedelta(days=7)).month):
            months.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    if len(months) > 3:
        log(f"加權指數歷史：要抓 {len(months)} 個月（約 {len(months) * 3 // 60 + 1} 分鐘）")
    for i, (y, m) in enumerate(months):
        j = twse.get(f"https://www.twse.com.tw/indicesReport/MI_5MINS_HIST?response=json&date={y}{m:02d}01").json()
        rows = []
        for r in j.get("data") or []:
            p = r[0].strip().split("/")
            d = f"{int(p[0]) + 1911}-{p[1]}-{p[2]}"
            rows.append((d, num(r[1]), num(r[2]), num(r[3]), num(r[4])))
        con.executemany("INSERT OR REPLACE INTO taiex VALUES(?,?,?,?,?)", rows)
        con.commit()
        if (i + 1) % 24 == 0:
            log(f"加權指數 {i + 1}/{len(months)}")


def _margin_day(d):
    """一天的融資融券餘額（上市 + 上櫃），單位：張。"""
    i = lambda x: int(num(x) or 0)
    rows = []
    j = twse.get(f"https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date={d:%Y%m%d}&selectType=ALL&response=json").json()
    if j.get("stat") != "OK":
        return None
    for t in j.get("tables", []):
        if (t.get("fields") or [""])[0] != "代號":
            continue
        for r in t["data"]:
            code = r[0].strip()
            if is_common_stock(code):
                # 融資：買進 賣出 現金償還 前日 今日 限額；融券：買進 賣出 現券償還 前日 今日 限額；資券互抵；註記
                rows.append((code, i(r[2]), i(r[3]), i(r[4]), i(r[6]), i(r[7]),
                             i(r[8]), i(r[9]), i(r[10]), i(r[12]), i(r[13]), i(r[14]), r[15].strip()))
    j = tpex.get(f"https://www.tpex.org.tw/www/zh-tw/margin/balance?date={d:%Y}%2F{d:%m}%2F{d:%d}&response=json").json()
    tabs = j.get("tables") or []
    if tabs and tabs[0].get("date") == f"{d.year - 1911}/{d:%m/%d}":
        for r in tabs[0].get("data") or []:
            code = r[0].strip()
            if is_common_stock(code):
                # 前資 資買 資賣 現償 資餘額 資屬證金 資使用率 資限額 前券 券賣 券買 券償 券餘額 券屬證金 券使用率 券限額 資券相抵 備註
                rows.append((code, i(r[3]), i(r[4]), i(r[5]), i(r[6]), i(r[9]),
                             i(r[12]), i(r[11]), i(r[13]), i(r[14]), i(r[17]), i(r[18]), str(r[19]).strip()))
    return rows


def ensure_margin(con, days):
    have = {r[0] for r in con.execute("SELECT date FROM margin_fetched")}
    todo = [x for x in days if x not in have]
    if len(todo) > 3:
        log(f"融資融券：要抓 {len(todo)} 天（約 {len(todo) * 5 // 60 + 1} 分鐘）")
    for k, ds in enumerate(sorted(todo, reverse=True)):
        rows = _margin_day(dt.date.fromisoformat(ds))
        if rows is None:
            continue
        con.execute("DELETE FROM margin WHERE date=?", (ds,))
        con.executemany("INSERT INTO margin VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [(ds,) + r for r in rows])
        con.execute("INSERT OR REPLACE INTO margin_fetched VALUES(?,?)", (ds, len(rows)))
        con.commit()
        if (k + 1) % 20 == 0:
            log(f"融資融券 {k + 1}/{len(todo)}")


def _int(x):
    return int(num(x) or 0)


def twse_inst(d):
    """上市三大法人買賣超（張）：外資不含外資自營商、投信、自營商合計、三大法人合計。"""
    j = twse.get(f"https://www.twse.com.tw/rwd/zh/fund/T86?response=json&date={d:%Y%m%d}&selectType=ALL").json()
    if j.get("stat") != "OK":
        return None
    if len(j["fields"]) != 19 or "投信買賣超" not in j["fields"][10] or "三大法人" not in j["fields"][18]:
        raise RuntimeError(f"T86 欄位變了：{j['fields']}")
    return [(r[0].strip(), _int(r[4]) // 1000, _int(r[10]) // 1000, _int(r[11]) // 1000, _int(r[18]) // 1000)
            for r in j["data"] if is_common_stock(r[0].strip())]


def tpex_inst(d):
    """上櫃三大法人買賣超（張）。"""
    j = tpex.get(f"https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Daily&sect=EW"
                   f"&date={d:%Y}%2F{d:%m}%2F{d:%d}&id=&response=json").json()
    t = (j.get("tables") or [{}])[0]
    if not t.get("data"):
        return None
    if t.get("date") != f"{d.year - 1911}/{d:%m/%d}":
        raise RuntimeError(f"櫃買日期不符 {t.get('date')} != {d}")
    return [(r[0].strip(), _int(r[4]) // 1000, _int(r[13]) // 1000, _int(r[22]) // 1000, _int(r[23]) // 1000)
            for r in t["data"] if is_common_stock(r[0].strip())]


INST_DAYS = 90  # 策略選股要看 20 天買賣超，再往回追蹤 45 天的訊號


def ensure_inst(con, days):
    """最近幾天的三大法人買賣超（張）。上市、上櫃都有資料才記成抓過，不然下次重抓。"""
    have = {r[0] for r in con.execute("SELECT DISTINCT date FROM inst")}
    todo = [x for x in days[-INST_DAYS:] if x not in have]
    if len(todo) > 3:
        log(f"三大法人：要抓 {len(todo)} 天（約 {len(todo) * 5 // 60 + 1} 分鐘）")
    for ds in sorted(todo, reverse=True):
        d = dt.date.fromisoformat(ds)
        a, b = twse_inst(d), tpex_inst(d)
        if not a or not b:
            log(f"{ds} 三大法人還沒公布")
            continue
        con.executemany("INSERT OR REPLACE INTO inst VALUES(?,?,?,?,?,?)", [(ds,) + r for r in a + b])
        con.commit()


def ensure_industry(con, max_age_days=7):
    """上市、上櫃普通股的產業別（證交所 ISIN 頁），一週更新一次。"""
    last = con.execute("SELECT MAX(updated_at) FROM industry").fetchone()[0]
    if last and time.time() - last < max_age_days * 86400:
        return
    rows = []
    for mode in (2, 4):
        html = twse.get(f"https://isin.twse.com.tw/isin/C_public.jsp?strMode={mode}", timeout=120).content.decode("cp950", "replace")
        for tr in re.findall(r"<tr>(.*?)</tr>", html, re.S):
            tds = [re.sub("<[^>]+>", "", t).strip() for t in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            if len(tds) >= 7 and tds[5].startswith("ES") and tds[4]:
                code, _, name = tds[0].partition("　")
                if is_common_stock(code.strip()):
                    rows.append((code.strip(), name.strip(), tds[3], tds[4], time.time()))
    con.executemany("INSERT OR REPLACE INTO industry VALUES(?,?,?,?,?)", rows)
    con.commit()
    log(f"產業別：{len(rows)} 檔")


def _roc(s):
    y, m, d = s.strip().split("/")
    return f"{int(y) + 1911}-{int(m):02d}-{int(d):02d}"


def ensure_disposal(con, start):
    """上市、上櫃處置股名單（處置期間不能一般當沖）。"""
    have = con.execute("SELECT COUNT(*) FROM disposal").fetchone()[0]
    s = dt.date.fromisoformat(start) if not have else dt.date.today() - dt.timedelta(days=40)
    e = dt.date.today()
    rows = []
    j = twse.get(f"https://www.twse.com.tw/rwd/zh/announcement/punish?response=json&startDate={s:%Y%m%d}&endDate={e:%Y%m%d}").json()
    for r in j.get("data") or []:
        code, period = str(r[2]).strip(), str(r[6])
        if is_common_stock(code):
            a, b = re.split(r"[～~]", period)[:2]
            rows.append((code, _roc(a), _roc(b)))
    # 上櫃：日期區間查歷史；不帶日期是「目前」名單，含今天公告、明天開始處置的
    for url in (f"https://www.tpex.org.tw/www/zh-tw/bulletin/disposal?startDate={s:%Y}%2F{s:%m}%2F{s:%d}"
                f"&endDate={e:%Y}%2F{e:%m}%2F{e:%d}&response=json",
                "https://www.tpex.org.tw/www/zh-tw/bulletin/disposal?response=json"):
        j = tpex.get(url).json()
        for r in (j.get("tables") or [{}])[0].get("data") or []:
            code, period = str(r[2]).strip(), str(r[5])
            if is_common_stock(code):
                a, b = re.split(r"[～~]", period)[:2]
                rows.append((code, _roc(a), _roc(b)))
    con.executemany("INSERT OR REPLACE INTO disposal VALUES(?,?,?)", rows)
    con.commit()
    log(f"處置股名單：{len(rows)} 筆")


REVENUE_MONTHS = 16  # 創 12 個月新高要 12 個月，再加上往回追蹤的幾個月


def parse_revenue(html):
    """公開資訊觀測站的每月營收彙總頁 → [(代號, 當月營收, 去年當月營收)]，單位千元。"""
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S | re.I):
        td = [re.sub(r"<[^>]+>|&nbsp;", "", x).strip() for x in TD_RE.findall(tr)]
        if len(td) >= 10 and is_common_stock(td[0]):
            rows.append((td[0], num(td[2]) or 0, num(td[4]) or 0))
    return rows


def ensure_revenue(con):
    """上市、上櫃每月營收（不含 KY 股，回測也沒有）。次月 15 日以前公司還會陸續公布，每半天重抓一次；之後就不再抓。"""
    today, now = dt.date.today(), time.time()
    have = {(r[0], r[1]): r[2] for r in con.execute("SELECT ym, market, fetched_at FROM revenue_fetched")}
    y, m = today.year, today.month
    todo = []
    for _ in range(REVENUE_MONTHS):
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        ym = f"{y}-{m:02d}"
        closed = time.mktime(((y + m // 12), m % 12 + 1, 16, 0, 0, 0, 0, 0, -1))
        for market in ("sii", "otc"):
            at = have.get((ym, market))
            if at is None or (at < closed and now - at > 12 * 3600):
                todo.append((ym, market, y, m))
    if len(todo) > 3:
        log(f"月營收：要抓 {len(todo)} 頁（約 {len(todo) * 4 // 60 + 1} 分鐘）")
    for ym, market, y, m in todo:
        r = mops.get(f"https://mopsov.twse.com.tw/nas/t21/{market}/t21sc03_{y - 1911}_{m}_0.html", tries=2, timeout=60)
        rows = parse_revenue(r.content.decode("cp950", "replace"))
        if not rows:
            log(f"{ym} 月營收還沒有資料（{market}）")
            continue
        con.executemany("INSERT OR REPLACE INTO revenue VALUES(?,?,?,?)", [(ym,) + r for r in rows])
        con.execute("INSERT OR REPLACE INTO revenue_fetched VALUES(?,?,?,?)", (ym, market, len(rows), now))
        con.commit()


def ensure_futures(con, days):
    """外資台指期淨未平倉（口）。期交所網站擋自動下載，用 FinMind 整理的公開資料。"""
    last = con.execute("SELECT MAX(date) FROM fut_inst").fetchone()[0]
    if last and last >= days[-1]:
        return
    start = (dt.date.fromisoformat(last) - dt.timedelta(days=10)) if last else dt.date.fromisoformat(days[0]) - dt.timedelta(days=100)
    j = finmind.get("https://api.finmindtrade.com/api/v4/data?dataset=TaiwanFuturesInstitutionalInvestors"
                    f"&data_id=TX&start_date={start.isoformat()}", tries=2).json()
    rows = [(r["date"], r["long_open_interest_balance_volume"] - r["short_open_interest_balance_volume"])
            for r in j.get("data") or [] if r["institutional_investors"] == "外資"]
    con.executemany("INSERT OR REPLACE INTO fut_inst VALUES(?,?)", rows)
    con.commit()
    log(f"外資台指期未平倉：更新到 {max(r[0] for r in rows)}" if rows else "外資台指期未平倉：沒有新資料")


def update(n_days=140):
    con = db()
    log(f"更新最近 {n_days} 個交易日")
    ensure_taiex(con)
    days = ensure_days(con, n_days)
    days = days[-n_days:]
    ensure_zco(con, days)
    ensure_zco0(con, days)
    ensure_disposal(con, days[0])
    ensure_industry(con)
    ensure_margin(con, days)
    ensure_inst(con, days)
    for name, fn in (("月營收", lambda: ensure_revenue(con)), ("外資台指期未平倉", lambda: ensure_futures(con, days))):
        try:  # 只有「營收強勢股」用到，抓不到時其他頁照常更新
            fn()
        except Exception as e:
            log(f"{name}抓取失敗，先用上次的資料：{str(e)[:150]}")
    s = con.execute("SELECT COUNT(*) FROM zco_fetched").fetchone()[0]
    log(f"完成。資料庫共有 {len(trading_days(con))} 個交易日、{s} 筆分點進出")
    con.close()


if __name__ == "__main__":
    import sys
    update(int(sys.argv[1]) if len(sys.argv) > 1 else 140)
