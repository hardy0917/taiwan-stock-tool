"""
重點新聞：從幾家財經媒體的標題裡，只留下真的會影響股價的消息。

做法（全部看標題判斷，不抓內文）：
1. 丟掉雜訊：生活、房市、商情業配、活動得獎、名人喊話、盤中速報、「今日最夯股」這類。
2. 留下來的一定要對得上一個主題：政策總經、大盤資金、財報營收、法人評等、訂單擴產、重大事件。
3. 同一件事好幾家都在報就合併成一則，「幾家在報」同時拿來當重要程度的依據。
4. 標出利多／利空／中性，和標題提到的股票。關鍵字判斷難免有錯，所以網頁上會附原文連結。
"""
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from app_core import fetch_text

SOURCES = {"ctee.com.tw": "工商時報", "money.udn.com": "經濟日報", "news.cnyes.com": "鉅亨網", "moneydj.com": "MoneyDJ"}
KEEP = 90           # 伺服器保留幾則（個股頁要從裡面挑）
SHOW = 24           # 重點新聞頁顯示幾則
PER_TOPIC = 7       # 同一個主題最多幾則，不要整頁都是同一類
STORY_DAYS = 2

# 主題：(名稱, 重要程度, 關鍵字)。由上往下比對，第一個對到的就是它的主題
TOPICS = [
    ("重大事件", 5, r"停工|爆炸|火災|強震|地震|裁員|違約|跳票|下市|停止交易|掏空|檢調|搜索|內線|駭客|網路攻擊|召回|開戰|停火|戰爭|空襲|封鎖"),
    ("政策總經", 5, r"央行|升息|降息|利率|聯準會|Fed\b|FOMC|鮑爾|CPI|PPI|PCE|非農|通膨|GDP|景氣燈號|外銷訂單|出口.{0,4}(年增|年減|創|暴|\d)"
                 r"|關稅|出口管制|管制|制裁|稀土|晶片法|晶片.{0,8}法案|MATCH ?法案|貿易.{0,4}(協議|休兵|休戰|戰|添|談判)|國安基金|金管會|信用評等|信評|殖利率|美債|匯率|新台幣.{0,6}(升|貶|兌)"),
    ("大盤資金", 4, r"三大法人|(外資|投信|自營商|法人).{0,8}(買超|賣超|回補|連.?買|連.?賣|提款|大買|大賣|加碼|減碼)|融資(餘額|減|增|維持率)|證券劃撥|斷頭"
                 r"|(台股|加權指數|大盤|台指期|櫃買|費半|道瓊|那斯達克|標普|美股).{0,16}(漲|跌|挫|彈|高|低|守|失|破|站|關)"),
    ("法人評等", 4, r"目標價|評等|降評|升評|(調升|調降|上修|下修).{0,10}(目標|評等|預估|預測|財測|獲利|EPS|營收|展望|出貨|資本支出)|(外資|大摩|小摩|高盛|美銀|花旗|瑞銀|里昂|野村|麥格理).{0,8}(看好|看壞|看旺|看淡|示警|喊|點名|按讚)"),
    ("財報營收", 4, r"營收|EPS|每股(盈餘|純益|賺|虧)|財報|財測|法說|毛利|獲利|純益|虧損|轉盈|轉虧|(股利|股息|配息|配發).{0,8}元|庫藏股|現金增資|減資"),
    ("訂單擴產", 4, r"訂單|接單|搶單|砍單|轉單|急單|大單|擴產|擴廠|建廠|設廠|新廠|資本支出|產能|量產|供貨|缺貨|供不應求|漲價|降價|報價|庫存"
                 r"|併購|收購|入股|合併|公開收購|標案|得標|奪.{0,16}(單|案)|現貨價|合約價|打入|供應鏈|出貨"),
    ("生技新藥", 3, r"藥證|解盲|三期|臨床|授權金|簽約金|授權協議|FDA"),
]
FOREIGN = re.compile(r"印度|加拿大|澳洲|英國|德國|法國|歐洲|歐盟|日銀|日本|日股|歐股|韓國|南韓|陸股|港股|中國央行|泰國|越南")  # 離台股比較遠，往後排

NOISE = re.compile(
    r"(?<!股、)房市|房價|豪宅|預售|建案|都更|裝潢|土城|"
    r"生活|旅遊|美食|餐|咖啡|飲品|優惠|買1送1|年菜|新品|連假|滑雪|展覽|藝術|文化|音樂|電影|演唱會|球賽|賽事|"
    r"商情|徵才|人才培育|校園|競賽|講座|論壇|研討會|高峰會|晚宴|公益|捐|認養|菩薩|ESG|永續|獎|入選|典禮|"
    r"專家|達人|老師|網紅|謝金河|名師|存股族|小資|退休|命理|星座|懶人包|大事回顧|一週回顧|一周回顧|一次看|秒懂|怎麼辦|怎麼走|怎麼買|"
    r"最夯|人氣|熱搜|排行|搶先看|速報|快報|盤前|盤中|盤後|夜盤行情|行情表|焦點股|強勢股|漲停股|漲停|周漲|周跌|本益比\d|這檔|這幾檔|[0-9一二三四五六七八九十]+檔|"
    r"ETF|0050|0056|高股息|權證|虛擬貨幣|比特幣|樂透|發票|信用卡|保單|壽險|產險|"
    r"習近平|婚外情|選舉|立委|總統府|兩岸一家|影音|圖輯|社論|專欄|名家|觀點|讀者|澄清|鉅亨號")

GOOD = re.compile(
    r"調升|上修|升評|創.{0,4}新高|新高|年增|月增|季增|大增|倍增|翻倍|成長|買超|回補|連.?買|大買|看好|看旺|樂觀|優於預期|超預期|按讚|受惠|沾光|受益"
    r"|漲價|供不應求|缺貨|擴產|擴廠|大單|接單|搶單|轉單|訂單.{0,6}(滿|湧|到手|旺|回溫)|奪.{0,16}(單|案)|得標|轉盈|喊.{0,8}\d元|復甦|回溫|降息|停火|休兵|大漲|勁揚|反彈|站上|重返|庫藏股|量產|(?<!獲)利多|衝高")
BAD = re.compile(
    r"調降|下修|降評|腰斬|衰退|年減|月減|季減|大減|放緩|轉差|賣超|連.?賣|大賣|提款|看壞|看淡|示警|警報|隱憂|不如預期|低於預期|砍單|虧損|轉虧|降價|庫存.{0,4}(高|升|壓力)"
    r"|關稅|管制|制裁|封鎖|禁止|反制|升息|通膨|停工|爆炸|火災|裁員|違約|跳票|下市|掏空|檢調|搜索|內線|網路攻擊|召回|開戰|空襲|跌破|失守|重挫|大跌|暴跌|崩|(?<!獲)利空|斷頭|散場")

# 名稱剛好也是常用詞（或外國公司）的股票，只有標題寫出代號才算數
AMBIGUOUS = {"三星", "世界", "全新", "大量", "第一", "統一", "精英", "國產", "新產", "大成", "中工", "力士", "中華",
             "合一", "震動", "精確", "系統", "創新", "永續", "健康", "先進", "華視", "全球", "合機", "大東", "和大"}

_SUFFIX = re.compile(r"\s*[-－|｜]\s*[^-－|｜]{1,14}\s*$")


def clean_title(title):
    """拿掉「| 市場焦點 | 證券 - 經濟日報」這種尾巴，回傳 (標題, 尾巴文字)。尾巴裡的「商情」「生活」也是判斷雜訊的線索。"""
    tail = []
    for _ in range(4):
        m = _SUFFIX.search(title)
        if not m or m.start() < 8:
            break
        tail.append(m.group(0))
        title = title[:m.start()]
    return re.sub(r"\s+", " ", title).strip(), " ".join(tail)


def classify(title, tail=""):
    """回傳 (主題, 重要程度)；雜訊或對不上主題回傳 None。"""
    if len(title) < 9 or NOISE.search(title) or re.search(r"商情|生活|房市|藝文|影音|鉅亨號", tail):
        return None
    for name, weight, pattern in TOPICS:
        if re.search(pattern, title):
            return name, weight
    return None


_DEFUSED = re.compile(r"[^，。！？：\s]{0,14}(也不怕|不受影響|影響有限|無重大影響|無須擔憂|不用擔心|可望落幕)")


def tone(title):
    title = _DEFUSED.sub("", title)  # 「資本支出下修也不怕」講的不是壞消息
    if re.search(r"(調降|下修).*(重申|維持)|(重申|維持).*(調降|下修)", title):
        return 0  # 「下修需求預測、重申目標價」好壞都有
    good, bad = len(GOOD.findall(title)), len(BAD.findall(title))
    return 1 if good > bad else -1 if bad > good else 0


def _same_words(title):
    return title.replace("美中", "中美").replace("休戰", "休兵").replace("聯準會", "Fed")


# 大事件各家標題寫法差很多，字面重疊不夠；同一組關鍵字都有就當同一件事
EVENTS = [("中美", "休兵"), ("中美", "關稅"), ("Fed", "降息"), ("Fed", "升息"), ("央行", "升息"), ("央行", "降息"), ("晶片", "管制"), ("稀土",)]


def _event(title):
    t = _same_words(title)
    return next((e for e in EVENTS if all(w in t for w in e)), None)


def _grams(title):
    t = _same_words(title)
    t = re.sub(r"[^\w]|\d+", "", t)
    return {t[i:i + 2] for i in range(len(t) - 1)}


def same_story(a, b):
    """兩個標題的雙字組重疊夠多，或提到同一檔股票、同一個主題而且重疊過得去，就當同一件事。"""
    inter = len(a["grams"] & b["grams"])
    small = min(len(a["grams"]), len(b["grams"])) or 1
    share = inter / small
    codes = {s["code"] for s in a["stocks"]} & {s["code"] for s in b["stocks"]}
    if a["event"] and a["event"] == b["event"] and a["topic"] == b["topic"]:
        return True
    return share >= 0.45 or (codes and a["topic"] == b["topic"] and share >= 0.22)


def tag_stocks(title, names):
    """標題提到哪些股票。names：[(名稱, 代號)]，長的排前面，避免「台積電」被「台積」這種短名稱搶走。"""
    found, rest = [], title
    for name, code in names:
        hit = (name in rest and name not in AMBIGUOUS) or re.search(rf"[(（]{code}[)）-]", rest)  # 光寫四個數字可能是年份
        if hit:
            found.append({"code": code, "name": name})
            rest = rest.replace(name, "　")
            if len(found) >= 4:
                break
    return found


def fetch_source(site, days=STORY_DAYS):
    q = f"site:{site} when:{days}d"
    url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(q) + "&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
    root = ET.fromstring(fetch_text(url, ttl=840))
    out = []
    for item in root.findall(".//item"):
        try:
            ts = parsedate_to_datetime(item.findtext("pubDate") or "").timestamp()
        except (TypeError, ValueError):
            continue
        title, link = (item.findtext("title") or "").strip(), (item.findtext("link") or "").strip()
        if title and link.startswith("https://"):
            out.append({"raw": title, "link": link, "ts": ts, "source": SOURCES[site]})
    return out


def build(raw_items, names, big_codes=frozenset(), now=None):
    """raw_items → {items: 重點新聞, scanned: 看了幾則, dropped: 濾掉幾則}"""
    now = now or time.time()
    stories, dropped = [], 0
    for r in sorted(raw_items, key=lambda x: x["ts"]):  # 舊的先進，合併時保留最早那則的時間、換成最新標題
        title, tail = clean_title(r["raw"])
        hit = classify(title, tail)
        if hit is None:
            dropped += 1
            continue
        x = {"title": title, "link": r["link"], "ts": r["ts"], "source": r["source"], "topic": hit[0], "weight": hit[1],
             "tone": tone(title), "stocks": tag_stocks(title, names), "grams": _grams(title), "event": _event(title)}
        twin = next((s for s in stories if any(same_story(x, y) for y in s)), None)
        if twin is not None:
            twin.append(x)
        else:
            stories.append([x])
    items = []
    for s in stories:
        # 代表標題挑跟其他則重疊最多的那一則（最多家這樣寫），一樣多才挑最新的
        lead = max(s, key=lambda x: (len(x["stocks"]) > 0, sum(len(x["grams"] & y["grams"]) for y in s if y is not x), x["ts"]))
        sources = sorted({x["source"] for x in s})
        big = any(st["code"] in big_codes for x in s for st in x["stocks"])
        age = (now - max(x["ts"] for x in s)) / 3600
        score = lead["weight"] + 1.5 * (len(sources) - 1) + min(len(s) - 1, 3) * 0.5 + (2 if big else 0) \
            + (0.5 if lead["tone"] else 0) - age / 16 - (2.5 if FOREIGN.search(lead["title"]) and not big else 0)
        items.append({k: lead[k] for k in ("title", "link", "source", "topic", "tone", "stocks")}
                     | {"ts": max(x["ts"] for x in s), "sources": sources, "count": len(s), "score": round(score, 2)})
    items.sort(key=lambda x: -x["score"])
    return {"items": items[:KEEP], "scanned": len(raw_items), "noise": dropped, "generated": now}


def top_items(payload, limit=SHOW):
    """重點新聞頁要顯示的：依重要程度取，每個主題有上限。"""
    used, out = {}, []
    for x in payload.get("items", []):
        if used.get(x["topic"], 0) < PER_TOPIC:
            used[x["topic"]] = used.get(x["topic"], 0) + 1
            out.append(x)
    return out[:limit]


def items_for_stock(payload, code):
    return [x for x in payload.get("items", []) if any(st["code"] == code for st in x["stocks"])]


def fetch_key_news(directory, day_all):
    """scheduler 每 15 分鐘呼叫一次。四個來源分開慢慢抓（一次全抓會被 Google 擋），
    全部失敗就丟例外，讓 scheduler 沿用上一次的結果。"""
    raw, errors = [], []
    for site in SOURCES:
        try:
            raw += fetch_source(site)
        except Exception as e:
            errors.append(f"{SOURCES[site]}: {e}")
        time.sleep(2)
    if not raw:
        raise RuntimeError("; ".join(errors) or "沒有抓到任何新聞")
    names = sorted(((r["name"], r["code"]) for r in directory if re.fullmatch(r"[1-9]\d{3}", r["code"]) and len(r["name"]) >= 2),
                   key=lambda x: -len(x[0]))
    top = sorted((r for r in day_all if re.fullmatch(r"[1-9]\d{3}", r.get("Code", ""))),
                 key=lambda r: -float(r.get("TradeValue") or 0))[:60]
    out = build(raw, names, {r["Code"] for r in top})
    out["missing"] = [e.split(":")[0] for e in errors]
    return out
