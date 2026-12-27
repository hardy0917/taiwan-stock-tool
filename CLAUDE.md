# 台股分析工具：給 Claude 的速查表

純 Python 標準庫伺服器（`server.py`，port 8787）＋原生 JS 前端。`radar/` 是另外的子套件，需要 pandas。
回覆、畫面文字、文件都用**繁體中文台灣用語**，寫給不懂程式也不懂統計的人看。

## 省時間的讀法
- 先看下面的對照表找檔案，再用 grep 找函式，**不要整份讀**。細節查 `ARCHITECTURE.md`，只讀那一節：`grep -n "^### " ARCHITECTURE.md`。
- `static/index.html` 有 1,200 多行：前 770 行是 CSS，後面是 HTML。找 `id="…"` 或 class 就好。
- `ARCHITECTURE.md` 寫「為什麼這樣做」，`README.md` 給使用者看，`radar/README.md` 寫各方法的回測。改了功能三份都要跟著改。

## 指令
| 要做什麼 | 指令 |
|---|---|
| 改完先檢查（語法、id、每個 API） | `python tools/check.py` |
| 重開伺服器 | 改 `.py` 才需要；`static/` 重新整理頁面就好。做法見 skill `run` |
| 籌碼雷達全部重算（6 步，幾分鐘） | `curl "localhost:8787/radar/api/update?force=1"`，進度看 `/radar/api/status` |
| 合併、推送、更新介紹網站 | skill `stock-ship`（使用者說了才做） |
| 測新的進出場方法或預測 | skill `stock-backtest` |

## 哪個畫面在哪個檔案
前端檔名都在 `static/js/`。選單在 `index.html` 的 `#mainNav`，彈窗用 `openModal(標題, 節點, 打開時做什麼)`。

| 畫面 | 前端 | 後端 |
|---|---|---|
| 走勢圖、進出場訊號 | `02_chart` `02b_signals` | `market_data` `signals`（成績 `signal_stats.json`） |
| 全市場進場訊號、過去成績 | `11d_signal_scan` `11e_signal_track` | `signal_scan` `signal_track` |
| 大盤預測 | `11g_market_forecast` | `market_forecast` |
| 大盤底部訊號、壓力支撐 | `11c_market_bottom` `11f_market_levels` | `market_bottom` `market_levels` |
| 產業資金流向、熱力圖 | `11_sector_flow` `11b_sector_rotation` | `sector_flow` `sector_rotation` |
| 漲跌排行、注意股、處置股 | `08_market_table` `12_modal_nav_dispwatch` | `daily_store` `disposition` |
| 拉回低接、法人買超 | `09_screener` `10c_institutional_screener` | `screeners` |
| 基本面、籌碼、量化評估 | `07_fundamentals` `07b_chips` `12c_quant` | `fundamentals` `chips` `radar/quant` |
| 重點新聞 | `12a_key_news` | `key_news` |
| 明日進場清單、各選股方法、族群強度、隔日沖 | `12b_radar`（iframe） | `radar/`：`strategy` `methods` `sectors` `analyze` ＋ `templates/` |

共用工具：前端 `01_core.js`（`$`、`make`、`fmtNum`、`signed`、`cssVar`），後端 `app_core.py`（`fetch_json`、`cached_call`、`atomic_write_json`），定時更新 `scheduler.py` 的 `_JOBS`。

## 規矩
- 選單**一個選項開一個畫面**，畫面裡不放分頁或模式切換；次要內容用 `<details>`。
- 沒用的功能直接刪掉（選單、程式、文件一起），不要標「停用」留著。
- 成績照實寫：要有對照組、扣成本、找規則和驗證分開兩段時間。沒通過就寫沒通過。
- 個股進場規則（`signals.RULES`）沒有使用者同意不動；改了要重跑 `signal_backtest.py`，`signal_scan.VERSION` 加一。
- 公開的介紹網站不放股價、股票代號、名單、新聞。
- 沒說要提交、合併、推送、部署，就不要做。

## 踩過的坑
- 很多檔案是 CRLF。用腳本改檔要讀 bytes、換成 LF 比對、確認只出現一次、照原本的換行寫回去。
- `static/js/*.js` 依檔名順序接成**一個**函式，全部共用同一個範圍：名稱不能重複，用到的 `const` 要在前面的檔案先宣告。
- 證交所開放資料常常晚一天，而且只有上市；要當天、上市加上櫃就用 `daily_store.latest_day()`。
- 證交所報價 API 一批裡有一個不存在的代號，整批都會空的。Google 新聞四個來源要隔 2 秒，不然被擋。
- `scan_data/track.json` 是唯一不能重抓的資料，不要刪、不要重建。
- 畫面資料會先讀 `scheduler_state.json` 的舊結果；改了輸出格式卻沒變，多半是這個（刪掉那個 key 再重開）。
- 籌碼雷達的頁面是產生好的檔案，改 `radar/templates/` 要重跑更新才看得到。
