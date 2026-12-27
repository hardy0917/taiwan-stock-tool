# 台股分析工具 — 程式碼架構說明

純 Python 標準庫 HTTP 伺服器（`server.py`）+ 純 Vanilla JS 前端（`static/`），主站不依賴任何第三方套件；
`radar/`（籌碼雷達）是獨立的子套件，需要 pandas／numpy／requests，沒裝時主站不受影響。
後端依功能拆成多個模組，`server.py` 只負責路由；資料抓取跟排程更新已經分離（見下方「架構重點」）。

---

## 後端模組

### `app_core.py` — 共用基礎設施
所有其他模組都從這裡 import，本身不依賴任何自訂模組（避免循環 import）。
- `fetch_json` / `fetch_text`：對外抓資料的唯一入口，內建三層保護：
  - **URL 快取**（`OrderedDict` + LRU 上限，避免長時間運行後無限長大）
  - **Single-flight**：同一個 URL 短時間內被多個請求同時查詢時，只有第一個真的去打，其他人排隊等結果，不會重複打上游
  - **全域流量閥**（`threading.Semaphore`，預設同時最多 10 個對外請求，可用環境變數 `TST_OUTBOUND_CONCURRENCY` 調）——防止公開給多人使用時把證交所/櫃買中心的 CDN 打到限流（已經實測會被擋 307/428）
- `cached_call`：跟上面同一套 single-flight 邏輯，但套用在「整包結果快取」的地方（例如選股篩選器的彙總結果），不是 URL 層級
- `atomic_write_json`：寫暫存檔再 rename，本機快取檔案的標準寫法，避免高併發寫壞
- `outbound_slot`：同一個流量閥，給 `radar/` 用 requests 連線時使用
- `throttled_urlopen`：給沒有走 `fetch_json` 的少數地方（例如 `daily_store`）直接接流量閥

### `scheduler.py` — 背景排程
固定頻率更新「全市場共用資料」（不管誰查結果都一樣的那種），寫進自己的記憶體字典，
API 路由只讀這裡、不會觸發即時對外請求——讓對外請求量只取決於排程頻率，不隨使用者數增加。
- `_JOBS`：18 項排程項目跟各自更新頻率（指數15秒、處置股/注意股30分鐘、大戶持股6小時…），對應各資料原本的更新頻率設計
- `start()`：先讀本機持久化檔（`scheduler_state.json`）warm-start，只有缺漏或過期的項目才同步重抓，抓完才開始接受連線；之後開一條背景 thread 依各自頻率持續更新
- 某一項資料更新失敗時保留上一次成功的結果繼續用，不會讓排程整條線掛掉
- `stale_job_names()`：哪些項目超過2倍更新頻率還沒成功更新，給 `/api/health` 顯示，方便發現排程卡住

### `market_data.py` — 市場原始資料
即時報價、四大指數、個股日線/分鐘K、當日分時、股票代碼目錄、全市場快照。純資料抓取與格式轉換，不含選股邏輯。
- `fetch_quotes_for_codes`：逐代碼快取（不是逐個查詢字串快取），不同使用者的觀察清單重疊時大幅提高命中率
- `fetch_stock_daily_rows_for_chart`：Yahoo Finance 為主，用證交所當月資料補上 Yahoo 還沒回補的最近交易日
- `fetch_txf_quote`：台指期和加權指數一起拿，附上目前交易日的夜盤、日盤時段（所以也知道下一個交易日是哪天）。期交所的報價網站會擋程式，改讀鉅亨網；漲跌的基準是前一天的結算價
- 個股資料一律先試 `.TW`（上市）再試 `.TWO`（上櫃）兩種 Yahoo 代碼後綴

### `indicators.py` — 技術指標計算
純計算函式，不含任何網路請求。
- `compute_ma20_series`：20日均線序列
- `compute_bollinger_now`：布林通道（上/中/下軌 + 目前位階）
- `compute_volume_bias`：用「上漲日成交量－下跌日成交量」估算的籌碼傾向代理指標（不是真正的分點進出）

### `patterns.py` — K棒型態辨識
純計算函式，不含網路請求。
- `detect_candlestick_patterns`：辨識常見K棒型態（吞噬、鎚子、流星等）
- `analyze_volume_trend`：近期量能趨勢統計

### `backtest.py` — 策略回測引擎
六種技術面策略的訊號產生、進出場模擬、即時訊號判斷、多策略比較、觀察清單掃描。
- 訊號都用「當根K棒收盤後算出，隔一根K棒開盤才進場/出場」模擬，避免 look-ahead bias
- `BACKTEST_STRATEGIES`：ma_cross / bollinger / breakout / macd / kd / rsi
- `run_live_signal`：日K會把「今天盤中還沒收盤」的即時報價併成臨時K棒，試算目前訊號
- `scan_backtest_buy_signals`：批次掃描一組代碼（通常是觀察清單），**使用者輸入、沒有上限**——`server.py` 有加 150 檔上限，這裡本身也加了 60-120秒短TTL的 single-flight 結果快取（風險最高的端點之一，見下方架構重點）

### `signals.py` — 個股進出場訊號
日K／60分K／5分K 三個週期的規則、模擬進出場、目前狀態，走勢圖上方的訊號面板就是它。
- `RULES`：每個週期的規則參數（進場、停損、出場）。**改了規則一定要重跑 `signal_backtest.py`**，頁面上的成績才會對
- 只用收完的K棒判斷、下一根開盤成交；價格先還原除權息再算指標，顯示時換回實際價格
- 時間一律「台灣時間當成 UTC」存成秒數，跟前端圖表的慣例一致
- `get_signals(code)`：單檔完整結果（60 秒快取）；`get_signal_briefs(codes)`：觀察清單小標籤用，`server.py` 限 40 檔

### `signal_backtest.py` — 訊號規則回測（開發時手動跑）
`python signal_backtest.py --cache <資料夾>`，拿全部上市櫃股票、前後兩段分開驗收，對照組是「同樣環境、同樣出場、隨機進場」。
結果寫進 `signal_stats.json`（進版控；打包 exe 時要跟 `static/` 一起放在同一層，不然頁面上不會有成績表）。三種結論：`pass`／`mixed`／`fail`，不要為了讓規則通過而去調參數或門檻。

股票池一定要用全部股票再依「當時」的成交金額過濾。早期版本只挑現在最熱的 300 檔，日K 突破的成績被灌水成 +5.8%，
換成全部股票是 +1.4%（現在熱門的股票，多半是後來漲很多的）。

### `daily_store.py` — 全市場每日收盤行情
`scan_data/quotes.db`（不進版控）。證交所 `MI_INDEX`、櫃買 `otc` 各一個請求就有當天全部股票，每天只要兩個請求。
籌碼雷達的資料庫裡有的日子直接複製。`latest_day` 給漲跌排行和注意股、處置股畫面用（`/api/latest_day`）。`signals.load_series` 也用它補 Yahoo 還沒更新的最新日K（上市、上櫃都有）。

### `signal_scan.py` — 全市場進場訊號
自己一條背景執行緒，每 15 分鐘看有沒有新的收盤資料，有才重掃（約 5 秒）；不放進 `scheduler`，因為第一次補資料要好幾分鐘，會卡住啟動。
- 先用本機資料、放寬條件初篩，再用 `signals.py` 逐檔確認，所以清單一定跟個股頁一致
- 改了 `RULES` 要檢查 `loose_hit` 有沒有跟著放寬，並把 `VERSION` 加一

### `signal_track.py` — 訊號的過去成績
`signal_scan` 每次檢查完會呼叫 `safe_update(scan)`；有新的收盤資料才重算（約 100 檔、十幾秒），第一次往回補 60 天約 1 分鐘。
- `scan_data/track.json` 是唯一不能重抓的資料：名單和當時的出場規則一起存，之後只更新損益，不改名單；檔案讀不懂時會丟例外，不會蓋掉
- `live`（開始追蹤以後）和 `past`（往回補算）分開統計。規則是看過 `past` 那段行情才定的，不能拿來證明規則有效
- 平均一定要把還沒出場的也算進去（停損的先出場，只算已出場會偏差）；對照組「同期隨便買」用 `quotes.db` 算
- 網站沒開的日子用同一套規則補記，結果跟當天掃描一樣，但會標「補記」
- 超跌反彈的每一筆多存一個 `e50`（true／false，還沒有資料時沒有這一欄），成績表分兩組算。最近 5 個交易日的標示還會更新，之後固定；舊紀錄缺的會自動補上，其他欄位不動
- 名單上的標示由 `/api/signal_scan` 送出時才貼上（`signal_scan.add_e50`），不存進 `result.json`；兩組的回測成績在 `signal_stats.json` 的 `rebound.e50`

### `market_bottom.py` — 大盤底部訊號
加權指數 5 個步驟（跌深、不再破底、帶量反攻、站回月線、站回季線）和歷史每次訊號之後的表現。
- 對照組是「同樣在大跌中的任何一天」，不能只跟任何一天比（大跌之後本來就容易反彈，會高估）。`past_confirms` 是反攻之後第一次同時站回月線和季線
- 低點要是真正創 60 天新低的那天；60 天的窗往前滾、舊低點掉出去時會冒出假的低點，`features` 有擋掉
籌碼旁證讀 `radar/data/cache.db`（唯讀），沒有資料庫就不顯示。
- 「0050 低點爆量」是獨立的訊號，不是步驟之一（大約一半的大底沒有爆量）。條件：近 20 天曾從高點跌超過 10%、當天或前一天剛創 60 天新低、0050 成交值 ≥ 前 60 個交易日平均的 2.5 倍
- `e50_money.csv`（進版控）是 2003-06 到 2026-12-24 的 0050 成交金額。Yahoo 有些日子的量差很多，會改變統計結果，所以歷史用這份；之後的日子用 Yahoo 補，最近三個月再用證交所的蓋過去。打包 exe 時要跟 `signal_stats.json` 放在同一層，少了它統計只剩最近 5 年
- 對照組「沒爆量」排除了爆量後 20 天內的日子，不然同一次大跌會兩邊都算到
- 個股進場規則沒有用到這個訊號，只拿來標示：訊號那天在爆量後 20 個交易日內（`surge_windows`）的超跌反彈標「0050 符合」，其他標「0050 不符合」

### `market_forecast.py` — 大盤預測
預估漲跌 ＝ 係數 × 台指期漲跌 ＋ 常數。係數、過去成績、信心分級都在 `forecast_model.json`，畫面只讀這裡，不要寫死數字。
- 三個時間點：`us` 美股收盤（只在期貨報價抓不到時用）、`night` 夜盤、`open` 08:45 日盤開盤。夜盤進行中會先給暫時的數字（`live`），畫面不寫準確率
- 「最近 10 天」每次都用 FinMind 的期貨日資料重算，不用另外存檔，關機幾天也不會缺
- 時間切法：2018/7～2024/6 和 2024/7～2025/6 用來挑，2025/7～2026/12 定案後只考一次。每 20 天只用當時已知的資料重算一次係數
- 試過沒有更好的：樹模型、加入更多美股、昨天走勢、日韓開盤、9:00 大盤開盤（一樣準但晚 15 分鐘）
- 前一晚（夜盤開始前）只看台股自己的 K 線，猜不贏「每天都猜漲」
- 為什麼不能賺：從期貨 08:45 開盤買賣到收盤，照清晨預測做平均每天 −0.01%～−0.03%，還沒扣成本
- 5／10／20 天只給範圍：近 1、5、20、60 天波動加 VIX 估會動多大。目標是八成，實際落在裡面約 74～77%
- 研究程式和原始結果在 repo 外面的 `../taiwan-stock-research/kronos/`；重跑 `final.py`、`ranges.py`、`export.py` 會產生新的 `forecast_model.json`

#### Kronos（看 K 線的 AI 模型）為什麼沒有用
[Kronos](https://github.com/shiyu-coder/Kronos)（MIT 授權）的訓練資料到 2024/6，所以 2024/7 以後才算公平的考題。猜對大盤方向的比例，括號是每天都猜漲：

| 往後 | 原版 2021/1～2024/6 | 原版 2024/7～2025/6 | 原版 2025/7～2026/12 | 台股再訓練 2025/7～2026/12 |
|---|---|---|---|---|
| 1 天 | 49.9%（54.5%） | 56.4%（53.5%） | 46.0%（56.5%） | 52.6%（56.5%） |
| 5 天 | 51.3%（57.3%） | 63.5%（52.7%） | 38.7%（63.5%） | 58.5%（63.5%） |
| 10 天 | 48.6%（59.5%） | 66.4%（52.7%） | 33.6%（65.5%） | 65.8%（65.5%） |
| 20 天 | 45.2%（58.5%） | 70.1%（56.0%） | 22.1%（75.6%） | 65.4%（75.6%） |

- 48 種設定（三種大小、看 64～480 天、有沒有成交量、兩種溫度）猜 5／10／20 天，沒有一組在兩段都贏「每天都猜漲」；猜隔天只有 3 組贏，差距很小
- 再訓練只用 2020 年底以前的台股；兩個版本（只學個股、加學指數）都沒有贏。第三個加倍訓練量的版本沒跑完
- 當成額外的輸入加進台指期算法，準確率沒有變好；拿來估波動大小，跟「近期波動＋VIX」差不多
- 挑個股（成交最大的 300 檔，看預測名次和實際名次像不像）：2024/7～2025/6 有一點用（20 天 RankIC +0.088），2025/7 以後消失（−0.014），最看好的 30 檔 20 天後平均比同一批少賺 2.2%
- 要跑它得裝 PyTorch 和好幾百 MB 的模型，沒有好處，所以沒有放進來

### `market_levels.py` — 大盤壓力支撐
純計算，`market_bottom.index_levels` 呼叫，跟底部訊號一起由 `/api/market_bottom` 送出（`levels`）。
- 候選價位分 7 類（均線、前高前低、缺口、斐波那契、布林、成交密集區、整數關卡），相近的合併成一區，`strength` 是落在同一區的種類數
- 回測過：碰到後守住的比例跟隨便畫的線差不多（`HOLD`），重疊越多也沒有比較會守。畫面上不要寫「有撐」或給勝率
- 只算離現價半個平均波動以上、20% 以內的；近 60 天的最高、最低點一定會列（在 20% 以內時）

### `sector_rotation.py` — 產業資金輪動
從 `radar/data/cache.db` 算每個產業近 5 日法人買賣超、漲跌、成交值，40 個交易日的影格給泡泡圖播放；沒有資料庫回傳空清單。

### `holders.py` — 大戶持股
集保股權分散表，每週五更新。本機累積快照，跟上一週比較增減。
- `fetch_tdcc_holders`：抓當週 TDCC 公開資料
- `get_holder_data`：跟上一次快照比較，算出人數增減（剛開始用還沒跨過一次週報更新時，增減是 None）

### `sector_flow.py` — 產業資金流向
今日各產業成交值加權漲跌幅排行，以及本機累積快照做出的近期熱力圖（首頁那個 treemap）。
- `fetch_sector_flow`：依「月營收彙總表」的產業別分類，逐股加權漲跌幅
- `fetch_sector_stocks`：查某產業的所有成分股（首頁熱力圖點格子用）
- `build_sector_flow_heatmap`：最近 20 天每天的漲跌。從 `scan_data/quotes.db` 算，已有快照的日子用快照；沒有行情庫時只有快照

### `fundamentals.py` — 個股基本面
月營收、單季EPS、本益比/殖利率/股價淨值比、本益比河流圖（合理價格帶）、重大訊息公告。
- `fetch_stock_pe_history`：逐月請求本益比資料（ThreadPoolExecutor，約24個請求，每個快取24小時）
- `compute_pe_band`：算出本益比河流圖的合理價格帶（低/中/高）

### `disposition.py` — 處置股/注意股
- `fetch_disposition_pullback_watch`：處置股裡，股價已經回檔到布林中線以下的清單（逐股掃描，已排進 scheduler）

### `screeners.py` — 選股篩選器
兩個篩選器，各自的彙總結果都用 `app_core.cached_call` 做「single-flight + TTL 快取」，
避免快取過期瞬間被多個併發請求同時重算：
- `run_screener`：拉回低接（布林下軌拉回 + 月線走平或上揚 / 處置回檔低接），最多掃 300 檔候選
- `run_institutional_screener`：法人／投信連續買超＋本益比不高
- 兩個函式都拆成 `run_X()`（快取包裝層）+ `_run_X_impl()`（實際運算），方便套用共用的快取邏輯
- 頁面打開就會用預設條件查，排程已經先算好（`scheduler` 的 `screener_default`、`institutional_default`）；改表單預設值時，`server.py` 和 `scheduler.py` 要一起改

### `key_news.py` — 重點新聞
四家媒體的 Google 新聞 RSS → 濾雜訊（`NOISE`）→ 對主題（`TOPICS`，對不到就丟）→ 標利多利空、相關股票 → 同一件事合併 → 依重要程度排序。
四個來源之間要停 2 秒，一次全抓會被 Google 擋（429）。

### `news.py` — 單一來源新聞
工商時報官網有反爬蟲擋掉直接抓取，改走 Google 新聞 RSS（`site:ctee.com.tw` 過濾），格式穩定。現在只有籌碼雷達的個股頁在用。

### `chips.py` — 個股籌碼分析
三大法人買賣超歷史、融資融券每日增減、價籌背離判斷。這支是全專案裡上游請求量最大、
also最容易被限流擋掉的模組，因此有額外的保護機制：
- 三大法人/融資融券的**歷史**資料，證交所官方 OpenAPI 不支援查歷史日期，改用證交所/櫃買中心
  網站自己在用的舊式端點（`www.twse.com.tw/rwd/...`、`www.tpex.org.tw/www/...`），逐日查詢
- 上市（TWSE）跟上櫃（TPEx）是兩個不同資料來源、欄位也不同，先猜上市，第一批完全撲空才整批改查上櫃
- `_fetch_batch`：平行抓一批交易日（`max_workers=4`，刻意壓低，避免觸發限流）
- 本機小型快取檔（`institutional_snapshots.json`、`margin_history_snapshots.json`）只存「使用者實際查過的股票」那一列，不是整天全市場都存，檔案才不會養太大；重開伺服器也不用重查
- `_fetch_json_with_retry`：307/428 限流時重試幾次，避免誤判成「這天沒資料」
- `analyze_chip_divergence`：判斷期間內「股價方向」跟「三大法人籌碼方向」是否一致，判斷門檻依觀察天數開根號縮放（短線/長線都適用同一套邏輯，不會因為天數不同就變得太鬆或太緊）

### `radar/` — 籌碼雷達（子套件）
收盤後批次分析，跟主站「即時查詢」的性質不同，所以有自己的 SQLite（`radar/data/cache.db`）和產生好的頁面（`radar/report/`）。
- `web.py`：掛在 `/radar/` 的路由。開頭不 import 第三方套件，缺套件時顯示安裝說明；`TST_RADAR=0` 整區關閉。
  靜態檔只送得出白名單檔名。`run_update` 依序跑下面 6 步，資料沒變就不重算
- `common.py`：路徑、資料表、`Throttled`（每個網站各自的最小間隔，再加上主站的全域流量閥）
- `fetch_data.py`：增量抓行情、分點、處置股、產業別、融資、月營收（公開資訊觀測站）、外資台指期未平倉（FinMind）。後兩項失敗不會擋住其他頁
- `analyze.py` 隔日沖分點與當沖名單、`sectors.py` 族群強度前 5、
  `stock.py`／`chips.py` 個股分點籌碼（注意跟主站的 `chips.py` 不同支）
- `strategy.py`：選股方法的規則、模擬進出場、每日名單，產生 `strategy.html`（`?view=` 決定顯示哪一個方法，沒帶就是明日進場清單）和首頁用的 `today.json`；`LIVE` 是頁面會列的規則，沒通過驗收的只留在回測裡對照；`strategy_backtest.py` 讀 `data/history.db` 算成績，
  寫進 `strategy_stats.json`（進版控，頁面上的勝率從這裡來，每日更新不會重算）；`history.py` 回補 2022 年以來的歷史（可中斷續抓）
- `compare_backtest.py`：常見線型在日K／60分K／5分K 的回測，寫進 `compare_stats.json`（進版控，「哪種方法比較準」頁面用；其中 `combos` 是另外一批大量組合的結果，這支不會重算）
- `methods.py`：三個方法（處置股做多、一多一空、營收強勢股），每日名單和回測共用；`methods_backtest.py` 用外部的長期資料算成績，
  寫進 `methods_stats.json`（進版控）
- `quant.py`：全市場因子排名＋風險＋波動區間，連同驗證結果寫成 `quant.json`；估值和月營收在查詢時才從 `scheduler` 拿
- `templates/`：各頁範本，資料以 JSON 塞進 `/*__DATA__*/null`；`static/theme.css`、`theme.js` 讓配色跟主站的深／淺色一致，`theme.js` 也負責每頁的「檢查更新」（頁面放 `<span id="upd">` 就會出現）

### `homepage/` — 公開的介紹網站（GitHub Pages，`gh-pages` 分支）
- `python homepage/build.py` 讀回測結果檔產生 `homepage/dist/index.html`，加 `--deploy` 會推到 `gh-pages`；只推 `master` 不會更新網站。重跑回測後要再部署一次
- **只放規則和彙總統計，不放股價、個股代號、名單或新聞**：證交所、Yahoo 等來源的條款不准未經同意轉載。工具本身也不要直接架成公開網站

### `server.py` — HTTP 路由與啟動
- `ROUTES`：路徑 → 函式的對照表。新增 API 只要寫一個函式、上面加 `@route("/api/…")`；參數用 `Query`（`q.text`、`q.int`、`q.codes`…），參數不對就丟 `ApiError`
- 所有 `/api/*` 路由，Class A（全市場共用）資料改讀 `scheduler.get(...)`，
  Class B（任意股票代碼）資料維持 on-demand 抓取（但底層都有 single-flight + 流量閥保護）
- `_build_js_bundle`：前端 JS bundle 組好後快取在記憶體，key 是所有原始檔案裡最新的修改時間，
  改了檔案自動重組，沒改就直接回傳快取
- `/api/quote`：查詢前先過濾掉不在股票代碼目錄裡的代碼——證交所 MIS 批次報價 API 有個地雷，
  整批代碼裡只要有一個不存在，會讓整批都查不到，不是只有那一個查不到
- `/radar/*`：整段交給 `radar.web.handle`
- `main()`：啟動前先跑 `scheduler.start()`（同步預熱），確保伺服器開始接受連線前資料已經是熱的

---

## 前端

`static/index.html` + `static/js/01_*.js` ~ `13_*.js`（+ `02b_`、`07b_` 這類補插的檔案）。
選單一個選項只開一個畫面，畫面裡不放分頁；次要的內容放在 `<details>` 裡。
這些 JS 檔案**不是獨立模組**——是同一個大 IIFE 拆開來方便維護，`01_core.js` 開頭 `(() => {`，
`13_init.js` 結尾 `})()`，靠檔名字母排序串接回單一執行環境。
`server.py` 的 `_build_js_bundle()` 在請求時把它們照順序串接成單一 `/app.js` 回應給瀏覽器。

| 檔案 | 內容 |
|---|---|
| `01_core.js` | 共用工具（`$`、`make`、`fmtNum`、`loadInto`、`onStockButton`、`baseChart`…）、觀察清單、代碼自動完成、深淺色主題切換 |
| `02_chart.js` | 走勢圖繪製、`selectStock`（選股票的統一入口） |
| `02b_signals.js` | 進出場訊號：面板、K線上的箭頭與價位線、60分K／5分K 畫圖、觀察清單小標籤 |
| `03_intraday_pattern.js` | 日內模式分析 |
| `04_kline_pattern.js` | K棒型態分析面板 |
| `05_backtest.js` | 策略回測面板 |
| `06_longscan.js` | 今日做多訊號掃描（觀察清單批次掃描） |
| `07_fundamentals.js` | 基本面分析面板 |
| `07b_chips.js` | 籌碼分析面板（含天數選擇器） |
| `08_market_table.js` | 漲跌排行、注意股與處置股 |
| `09_screener.js` | 拉回低接選股篩選面板 |
| `10c_institutional_screener.js` | 法人買超 |
| `11_sector_flow.js` | 產業資金流向、產業熱力圖（treemap 演算法也在這） |
| `11b_sector_rotation.js` | 資金輪動泡泡圖（`mountRotation`，首頁和彈窗共用）、首頁輪動／熱力圖切換 |
| `11c_market_bottom.js` | 大盤底部訊號：首頁卡片與詳細彈窗 |
| `11d_signal_scan.js` | 全市場進場訊號：首頁橫條與清單彈窗 |
| `11e_signal_track.js` | 訊號的過去成績 |
| `11f_market_levels.js` | 大盤壓力支撐：首頁卡片上的兩個價位與彈窗 |
| `11g_market_forecast.js` | 大盤預測：首頁那一行與彈窗 |
| `12_modal_nav_dispwatch.js` | 彈窗系統核心（`openModal`/`closeModal`/`modalStack`）、主選單各選項的動作、處置股回檔觀察 |
| `12a_key_news.js` | 重點新聞：首頁清單與彈窗 |
| `12b_radar.js` | 籌碼雷達：首頁的明日進場清單、選單裡的 `[data-radar]` 選項、走勢圖的「分點籌碼」，用 iframe 把 `/radar/` 的頁面放進彈窗 |
| `12c_quant.js` | 走勢圖的「量化評估」面板 |
| `12d_main_nav.js` | 主選單 5 個分類的開合與鍵盤操作、右上角搜尋框（建議清單共用 `01_core.js` 的 `attachStockSearch`） |
| `13_init.js` | 頁面初始化（排在最後，因為要等其他檔案的函式都定義好） |

彈窗系統用 `modalHomes`（記住 DOM 節點原本位置）+ `modalStack`（支援巢狀彈窗，例如走勢圖裡開策略回測）。

---

## 架構重點（為什麼這樣設計）

1. **資料抓取跟請求服務分離**：原本是「使用者每次操作都直接打上游」，改成「排程固定頻率更新 + 使用者只讀快取」。
   這是把工具從「一人本機用」擴充成「可公開給多人用」時最關鍵的調整，細節見 git log 裡
   `Scale for public multi-user hosting` 那個 commit。
2. **Class A vs Class B 資料**：全市場共用資料（指數、篩選器結果…）可以排程預抓；任意股票代碼的資料
   （個股走勢圖、籌碼分析）沒辦法整批預抓 2000+ 檔，維持 on-demand，但靠 single-flight + 全域流量閥
   避免熱門股票被同時查詢時打爆上游。
3. **上游資料源分兩類**：證交所正式 OpenAPI（`openapi.twse.com.tw`，有文件、格式穩定）跟證交所/櫃買
   中心網站自己在用的舊式端點（`www.twse.com.tw/rwd/...`、`www.tpex.org.tw/www/...`，沒文件但格式穩定，
   用在需要查「歷史日期」的地方，因為正式 OpenAPI 大多只回傳最新一天）。兩者都不需要 API Key。
4. **券商分點進出**：沒有公開 JSON API，只能逐頁抓券商網站，格式可能忽然改變。原本主站刻意不做，
   合併籌碼雷達後改成隔離在 `radar/`：收盤後批次抓、存進本機資料庫，抓不到時只影響那一區，不會拖累主站的即時功能。
5. **本機快取檔案**都是 JSON、`.gitignore` 排除（`*_snapshots.json`、`scheduler_state.json`），
   重開機/重新部署不用重新累積，但也不會被誤 commit 進版控。
