  // ---------- 連線狀態監控（本機伺服器連不到證交所時顯示維護畫面） ----------
  const maintenanceOverlay = $("#maintenanceOverlay");
  const maintenanceRetryNote = $("#maintenanceRetryNote");
  let isDown = false;

  async function checkHealth() {
    try {
      const res = await fetch("/api/health", { cache: "no-store" });
      const data = await res.json();
      return !!data.ok;
    } catch {
      return false;
    }
  }

  function reloadAllData() {
    refreshQuotes();
    if (state.selectedCode) {
      loadSignals(state.selectedCode);
      showChartView();
    }
  }

  async function monitorHealth() {
    const ok = await checkHealth();
    const now = new Date().toLocaleTimeString("zh-TW", { hour12: false });
    if (!ok) {
      isDown = true;
      maintenanceOverlay.style.display = "flex";
      maintenanceRetryNote.textContent = `上次檢查 ${now}・連線中斷`;
    } else if (isDown) {
      isDown = false;
      maintenanceOverlay.style.display = "none";
      reloadAllData();
    }
  }

  // ---------- 展開查看：置中彈出視窗，取代原本要往下滑才看得到的內嵌展開 ----------
  // 支援「彈窗疊彈窗」：現在很多區塊本身就是彈窗內容（例如觀察清單／走勢圖），
  // 裡面又有按鈕會開另一個彈窗（例如策略回測、今日做多訊號掃描）。用一個堆疊
  // 記住上一層，關閉時先退回上一層，疊到底才真的關掉、把內容放回原本頁面位置。
  const modalOverlay = $("#modalOverlay");
  const modalTitle = $("#modalTitle");
  const modalBody = $("#modalBody");
  const modalHomes = new Map(); // contentEl -> 原本所在位置，回到頁面上時要放回去
  const modalStack = []; // 疊在下面、還沒關閉的上幾層 {title, contentEl}
  // 疊在下面的內容先藏在這裡，不要整個移出頁面：走勢圖還在載入時就點開別的視窗，
  // 載完要畫圖卻用 $("#chart") 找不到容器，退回來會是一張空白的圖
  const modalParking = document.createElement("div");
  modalParking.hidden = true;
  document.body.appendChild(modalParking);

  function openModal(title, contentEl, onFirstOpen) {
    if (!modalHomes.has(contentEl)) {
      modalHomes.set(contentEl, { parent: contentEl.parentNode, next: contentEl.nextSibling });
    }
    if (modalOverlay.classList.contains("open") && modalBody.firstElementChild
        && modalBody.firstElementChild !== contentEl) {
      modalStack.push({ title: modalTitle.textContent, contentEl: modalBody.firstElementChild, scroll: modalBody.scrollTop });
      modalParking.appendChild(modalBody.firstElementChild);
    }
    modalTitle.textContent = title;
    modalBody.innerHTML = "";
    modalBody.appendChild(contentEl);
    contentEl.style.display = "block";
    modalOverlay.classList.add("open");
    document.body.style.overflow = "hidden"; // 彈窗開著時鎖住背景捲動，避免背景跟著滑動
    if (onFirstOpen) onFirstOpen();
  }

  function closeModal() {
    if (!modalOverlay.classList.contains("open")) return;
    const contentEl = modalBody.firstElementChild;
    if (contentEl) contentEl.style.display = "none";
    modalBody.innerHTML = "";

    // 關掉的這一層先放回頁面原位，再決定要不要退回上一層。以前只有最後一層才放回去，
    // 疊在上面的區塊（例如從產業成分股點進走勢圖）會留在頁面外，之後 $("#chartCard")
    // 找不到，走勢圖就打不開，要重新整理才會好。同一個區塊還疊在下面時先不放，等最後一次關閉。
    if (contentEl && modalHomes.has(contentEl) && !modalStack.some((m) => m.contentEl === contentEl)) {
      const home = modalHomes.get(contentEl);
      if (home.parent) {
        const next = home.next && home.next.parentNode === home.parent ? home.next : null;
        home.parent.insertBefore(contentEl, next);
      }
      modalHomes.delete(contentEl);
    }

    if (modalStack.length) {
      // 底下還疊著上一層彈窗，退回去顯示上一層，不整個關掉
      const prev = modalStack.pop();
      modalTitle.textContent = prev.title;
      modalBody.appendChild(prev.contentEl);
      prev.contentEl.style.display = "block";
      modalBody.scrollTop = prev.scroll; // 回到剛才看的位置
      return;
    }

    modalOverlay.classList.remove("open");
    document.body.style.overflow = "";
  }

  $("#modalCloseBtn").addEventListener("click", closeModal);
  modalOverlay.addEventListener("click", (e) => { if (e.target === modalOverlay) closeModal(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModal(); });

  // ---------- 主選單的選項：彈窗叫出對應區塊，不用滑滾輪找（選單開合在 12d_main_nav.js） ----------
  function openWatchlistModal() {
    openModal("觀察清單", $("#watchlistCard"), loadSignalBriefs);
  }
  function openChartModal() {
    openModal("走勢圖", $("#chartCard"));
  }
  // 兩個篩選器打開就直接跑預設條件（伺服器每 30 分鐘會先算好），要改條件的在頁面最下面
  function openScreenerModal() {
    openModal("拉回低接篩選", $("#screenerCard"), () => { if (!screenerResults.length) runScreener(); });
  }
  let institutionalLoaded = false;
  function openInstitutionalScreenerModal() {
    openModal("法人買超", $("#institutionalScreenerCard"), () => {
      if (!institutionalLoaded) { institutionalLoaded = true; runInstitutionalScreener(); }
    });
  }
  $("#navWatchlistBtn").addEventListener("click", openWatchlistModal);
  $("#navScreenerBtn").addEventListener("click", openScreenerModal);
  $("#navInstitutionalScreenerBtn").addEventListener("click", openInstitutionalScreenerModal);

  // ---------- 主選單：美元/日圓、美元/台幣快速叫出走勢圖並直接帶入匯率 ----------
  function jumpToFxChart(key, name) {
    openChartModal();
    loadIndexChart(key, name);
  }
  $("#navUsdJpyBtn").addEventListener("click", () => jumpToFxChart("usdjpy", "美元／日圓"));
  $("#navUsdTwdBtn").addEventListener("click", () => jumpToFxChart("usdtwd", "美元／新台幣"));

  // ---------- 處置股回檔觀察 ----------
  async function loadDispWatch() {
    const status = $("#dispWatchStatus");
    const table = $("#dispWatchTable");
    const body = $("#dispWatchBody");
    status.textContent = "載入中…";
    status.style.display = "block";
    table.style.display = "none";
    try {
      const res = await fetch("/api/disposition_watch");
      const data = await res.json();
      const rows = data.data || [];
      if (!rows.length) {
        status.textContent = "目前沒有處置股回檔到布林中線以下";
        return;
      }
      body.innerHTML = "";
      for (const r of rows) {
        const tr = document.createElement("tr");
        const textCell = (text, alignLeft) => {
          const td = document.createElement("td");
          if (alignLeft) td.style.textAlign = "left";
          td.textContent = text;
          return td;
        };
        tr.appendChild(textCell(r.code, true));
        tr.appendChild(textCell(r.name, true));
        tr.appendChild(textCell(fmtNum(r.close)));
        tr.appendChild(textCell(fmtNum(r.boll_upper)));
        tr.appendChild(textCell(fmtNum(r.boll_middle)));
        tr.appendChild(textCell(fmtNum(r.boll_lower)));
        const levelTd = document.createElement("td");
        levelTd.style.fontWeight = "700";
        levelTd.textContent = r.boll_level;
        tr.appendChild(levelTd);
        tr.appendChild(textCell(r.disposition_reason, true));
        tr.appendChild(textCell(r.disposition_period, true));
        tr.addEventListener("click", () => {
          state.showBollinger = true;
          $("#bollingerToggle").checked = true;
          selectStock(r.code, r.name);
        });
        body.appendChild(tr);
      }
      status.style.display = "none";
      table.style.display = "table";
    } catch (err) {
      status.textContent = "載入失敗";
      console.error(err);
    }
  }

  let dispWatchLoaded = false;
  function openDispWatchModal() {
    openModal("處置股回檔觀察", $("#dispWatchCard"), () => {
      if (!dispWatchLoaded) { dispWatchLoaded = true; loadDispWatch(); }
    });
  }
  $("#navDispWatchBtn").addEventListener("click", openDispWatchModal);

  // ---------- 產業成分股（點熱力圖格子跳出該產業所有股票，可選擇性掃描做多／做空訊號） ----------
  const sectorStocksStatus = $("#sectorStocksStatus");
  const sectorStocksBody = $("#sectorStocksBody");
  const sectorSignalNote = $("#sectorSignalNote");
  const SECTOR_SIGNAL_SCAN_LIMIT = 30; // 成分股可能上百檔，逐檔即時判斷很慢，只掃成交值前30大

  let sectorStocksRows = [];

  function sectorSignalCell() {
    const td = document.createElement("td");
    td.dataset.signalCell = "1";
    td.textContent = "-";
    return td;
  }

  async function loadSectorStocks(industry) {
    sectorStocksStatus.textContent = "載入中…";
    sectorStocksStatus.style.display = "block";
    sectorStocksBody.innerHTML = "";
    sectorSignalNote.textContent = "";
    sectorStocksRows = [];
    try {
      const res = await fetch("/api/sector_stocks?industry=" + encodeURIComponent(industry));
      const data = await res.json();
      const rows = data.data || [];
      if (!rows.length) {
        sectorStocksStatus.textContent = "查無資料";
        return;
      }
      sectorStocksStatus.style.display = "none";
      sectorStocksRows = rows;
      for (const r of rows) {
        const tr = document.createElement("tr");
        tr.dataset.code = r.code;
        const codeTd = document.createElement("td");
        codeTd.style.textAlign = "left";
        codeTd.textContent = r.code;
        const nameTd = document.createElement("td");
        nameTd.style.textAlign = "left";
        nameTd.textContent = r.name;
        const closeTd = document.createElement("td");
        closeTd.textContent = fmtNum(r.close);
        const pctTd = document.createElement("td");
        pctTd.className = directionClass(r.change_pct);
        pctTd.textContent = `${directionArrow(r.change_pct)} ${fmtNum(Math.abs(r.change_pct))}%`;
        const valueTd = document.createElement("td");
        valueTd.textContent = fmtNum(r.value_billion, 2);
        tr.append(codeTd, nameTd, closeTd, pctTd, valueTd, sectorSignalCell());
        tr.addEventListener("click", () => selectStock(r.code, r.name));
        sectorStocksBody.appendChild(tr);
      }
    } catch (err) {
      sectorStocksStatus.textContent = "載入失敗";
      sectorStocksStatus.style.display = "block";
      console.error(err);
    }
  }

  async function scanSectorSignals() {
    if (!sectorStocksRows.length) return;
    const strategy = $("#sectorSignalStrategy").value;
    const timeframe = $("#sectorSignalTimeframe").value;
    const targets = sectorStocksRows.slice(0, SECTOR_SIGNAL_SCAN_LIMIT);
    const codes = targets.map((r) => r.code);

    sectorSignalNote.textContent = `掃描中…（即時判斷前 ${codes.length} 檔，依成交值排序，稍等一下）`;
    for (const r of targets) {
      const cell = sectorStocksBody.querySelector(`tr[data-code="${r.code}"] td[data-signal-cell]`);
      if (cell) cell.textContent = "…";
    }
    try {
      const params = new URLSearchParams({ codes: codes.join(","), strategy, timeframe, min_volume_lots: "1000" });
      const res = await fetch(`/api/backtest_scan?${params.toString()}`);
      const data = await res.json();
      const results = data.results || [];
      for (const r of results) {
        const cell = sectorStocksBody.querySelector(`tr[data-code="${r.code}"] td[data-signal-cell]`);
        if (!cell) continue;
        cell.className = "";
        if (r.error) { cell.textContent = "-"; continue; }
        if (r.actionable_buy) { cell.textContent = "🟢 做多"; cell.className = "up"; }
        else if (r.pending_signal === "sell" && r.will_execute) { cell.textContent = "🔴 做空"; cell.className = "down"; }
        else if (r.pending_signal === "buy") { cell.textContent = "偏多（已持有）"; }
        else { cell.textContent = "-"; }
      }
      const restCount = sectorStocksRows.length - targets.length;
      const strategyName = (results.find((r) => r.strategy_name) || {}).strategy_name || strategy;
      sectorSignalNote.textContent = `策略：${strategyName}・即時試算，正式訊號要等K棒收盤才算數，不構成投資建議` +
        (restCount > 0 ? `・僅掃描成交值前 ${targets.length} 大，其餘 ${restCount} 檔未掃描` : "");
    } catch (err) {
      sectorSignalNote.textContent = "掃描失敗，請稍後再試";
      console.error(err);
    }
  }

  $("#sectorSignalScanBtn").addEventListener("click", scanSectorSignals);

  function openSectorStocksModal(industry) {
    $("#sectorStocksTitle").textContent = `產業成分股：${industry}`;
    openModal(`產業成分股：${industry}`, $("#sectorStocksCard"), () => loadSectorStocks(industry));
  }
