"""
處置股／注意股公告，以及處置股回檔觀察名單（回檔到布林中線以下的清單，
給想接刀／搶反彈的人做參考觀察，不是進場建議）。
"""
from concurrent.futures import ThreadPoolExecutor, as_completed

from app_core import fetch_json, safe_float
from indicators import compute_bollinger_now
from market_data import fetch_stock_daily_rows


def _tpex(name):
    """櫃買中心開放資料。抓不到就當作沒有，不要讓上市的名單也跟著看不到。"""
    try:
        return fetch_json(f"https://www.tpex.org.tw/openapi/v1/{name}", ttl=1800)
    except Exception:
        return []


def fetch_disposition():
    """公布處置股票：上市＋上櫃"""
    url = "https://openapi.twse.com.tw/v1/announcement/punish"
    data = fetch_json(url, ttl=1800)
    out = {}
    for row in data:
        code = row.get("Code", "")
        if not code:
            continue
        out[code] = {
            "name": row.get("Name", ""),
            "reason": row.get("ReasonsOfDisposition", ""),
            "period": row.get("DispositionPeriod", ""),
        }
    for row in sorted(_tpex("tpex_disposal_information"), key=lambda r: r.get("DispositionPeriod", "")):  # 同一檔有兩筆時留較晚的
        code, period = row.get("SecuritiesCompanyCode", ""), row.get("DispositionPeriod", "").split("~")
        if code and len(period) == 2:   # 1151224~1151231 → 115/12/24～115/12/31，跟上市的寫法一樣
            out[code] = {
                "name": row.get("CompanyName", ""),
                "reason": row.get("DispositionReasons", ""),
                "period": "～".join(f"{x[:-4]}/{x[-4:-2]}/{x[-2:]}" for x in period),
            }
    return out


def fetch_disposition_pullback_watch(level_threshold=5.0):
    """處置股回檔觀察：處置股裡，股價已經回檔到布林通道中線（位階5）以下的清單，
    給想接刀／搶反彈的人做參考觀察名單，不是進場建議。"""
    disposition_map = fetch_disposition()
    if not disposition_map:
        return []

    def check_one(code, info):
        rows = fetch_stock_daily_rows(code, months=3)
        boll = compute_bollinger_now(rows)
        if not boll or boll["level"] > level_threshold:
            return None
        return {
            "code": code,
            "name": info.get("name", ""),
            "close": boll["close"],
            "boll_upper": boll["upper"],
            "boll_middle": boll["middle"],
            "boll_lower": boll["lower"],
            "boll_level": boll["level"],
            "disposition_reason": info.get("reason", ""),
            "disposition_period": info.get("period", ""),
        }

    results = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(check_one, code, info) for code, info in disposition_map.items()]
        for fut in as_completed(futures):
            try:
                r = fut.result()
            except Exception:
                r = None
            if r:
                results.append(r)
    results.sort(key=lambda r: r["boll_level"])
    return results


def fetch_attention():
    """當日公布注意股票：上市＋上櫃"""
    url = "https://openapi.twse.com.tw/v1/announcement/notice"
    data = fetch_json(url, ttl=1800)
    out = set()
    for row in data:
        code = row.get("Code", "")
        if code:
            out.add(code)
    out.update(row["SecuritiesCompanyCode"] for row in _tpex("tpex_trading_warning_information") if row.get("SecuritiesCompanyCode"))
    return out
