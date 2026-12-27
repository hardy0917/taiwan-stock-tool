---
name: stock-ship
description: 把台股分析工具的改動檢查、提交、合併到 master、推上 GitHub，並更新公開的介紹網站。使用者說「合併」「推上去」「更新網頁」「上線」時用；沒說就不要做。
---

# 合併與上線

1. **檢查**：`python tools/check.py` 要全部通過，並實際打開改過的畫面（桌機和手機寬度各看一次）。
2. **文件**：`README.md`（功能）、`ARCHITECTURE.md`（為什麼）、`CLAUDE.md`（對照表）有沒有跟上。選單有增減，`homepage/build.py` 的 `menu` 也要改。
3. **提交**：在 `feature/<主題>` 分支。`git status` 看清楚再加檔案；`scan_data/`、`radar/data/`、`radar/report/`、`*_snapshots.json` 都不進版控。訊息用英文一句話寫做了什麼。
4. **合併**：本機 git 就好，不需要 `gh`。先 `git fetch origin`，確認 `origin/master` 沒有別人的新東西。
   ```bash
   git checkout master && git merge --no-ff feature/<主題> && git push origin master
   ```
5. **介紹網站**：先 `python homepage/build.py`，打開 `homepage/dist/index.html` 看過，再 `python homepage/build.py --deploy`（推到 `gh-pages`，只推 master 不會更新網站）。
   等一兩分鐘，抓 https://hardy0917.github.io/taiwan-stock-tool/ 確認內容真的換了。

介紹網站只放功能、規則和彙總成績，**不放股價、股票代號、名單、新聞**（資料來源的條款不准轉載）。
