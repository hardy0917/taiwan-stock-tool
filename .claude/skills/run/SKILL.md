---
name: run
description: 啟動或重開台股分析工具的本機伺服器（server.py，127.0.0.1:8787），並確認跑的是最新的程式。改了 .py 檔、畫面沒更新、或使用者說「打開工具」時用。
---

# 啟動／重開

改 `static/` 不用重開，重新整理頁面就好。改 `.py` 才要重開。

1. **用 Claude 桌面 App**：`preview_start`，名稱 `taiwan-stock-tool`。要重開就先用 `preview_list` 找 serverId，`preview_stop` 再 `preview_start`。
   名稱不存在時，在工作資料夾的 `.claude/launch.json` 加一筆：`python -u -X utf8 <這個 repo>/server.py`，port 8787。
2. **沒有預覽工具**：在這個資料夾跑 `python server.py`（背景執行）。
3. **確認是新程式**：`python tools/check.py`，或打一個剛改過的 API。

第一次啟動要先抓一輪資料，約半分鐘到一分鐘後才會開始回應。

## 8787 被佔用
多半是舊的伺服器還開著，畫面會一直是舊的。先看是誰，再決定要不要關：
```powershell
Get-NetTCPConnection -LocalPort 8787 -State Listen | ForEach-Object { Get-CimInstance Win32_Process -Filter "ProcessId=$($_.OwningProcess)" } | Select-Object ProcessId, CreationDate, CommandLine
```
只關自己開的，或使用者說可以關的；用 `Stop-Process -Id <那個號碼>`，不要用名稱整批關 python。

## 畫面怪怪的
- 看瀏覽器的錯誤訊息和 `preview_logs`，不要用猜的。
- 走勢圖要等容器有寬度才會畫，視窗剛打開時是 0；用 `requestAnimationFrame` 再畫。
