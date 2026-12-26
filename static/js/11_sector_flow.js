  // ---------- 產業熱力圖：今天的漲跌和成交值，下面接最近 20 天 ----------
  // 這份資料要到隔天才會換成新的一天，所以標出實際是哪一天的收盤
  function showSectorDate(rows) {
    const d = rows.length ? rows[0].date : null;
    document.querySelectorAll(".sector-date").forEach((el) => {
      el.textContent = d ? `（${Number(d.slice(5, 7))}/${Number(d.slice(8, 10))} 收盤）` : "";
    });
  }

  async function loadSectorFlow() {
    sectorTreemapStatus.textContent = "載入中…";
    sectorTreemapStatus.style.display = "block";
    try {
      const rows = (await (await fetch("/api/sector_flow")).json()).data || [];
      showSectorDate(rows);
      renderSectorTreemapInto(rows, sectorTreemapWrap, sectorTreemapLegend, sectorTreemapStatus);
    } catch (err) {
      sectorTreemapStatus.textContent = "載入失敗，請關掉再打開一次";
      console.error(err);
    }
  }

  // ---------- 最近 20 天每天的漲跌 ----------
  const sectorHeatmapStatus = $("#sectorHeatmapStatus");
  const sectorHeatmapScroll = $("#sectorHeatmapScroll");

  function heatCellStyle(pct, maxAbs) {
    if (pct === null || pct === undefined) return "";
    const alpha = maxAbs > 0 ? Math.min(1, Math.abs(pct) / maxAbs) * 0.8 + 0.08 : 0.08;
    const rgb = pct >= 0 ? "208,59,59" : "12,163,12";
    return `background: rgba(${rgb}, ${alpha.toFixed(2)});`;
  }

  function renderSectorHeatmap(data) {
    const { dates, rows } = data;
    if (!dates.length || !rows.length) {
      sectorHeatmapStatus.textContent = "目前還沒有累積到任何快照，稍後（或明天）再回來看看";
      sectorHeatmapStatus.style.display = "block";
      sectorHeatmapScroll.innerHTML = "";
      return;
    }
    sectorHeatmapStatus.style.display = "none";

    const allChanges = rows.flatMap((r) => r.changes).filter((v) => v !== null && v !== undefined);
    const maxAbs = Math.max(...allChanges.map(Math.abs), 1);

    const table = document.createElement("table");
    table.className = "heatmap-table";
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    headRow.innerHTML = `<th class="heatmap-industry">產業別</th>` +
      dates.map((d) => `<th>${escapeHtml(d.split("/").slice(1).join("/"))}</th>`).join("");
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    for (const r of rows) {
      const tr = document.createElement("tr");
      const nameTd = document.createElement("td");
      nameTd.className = "heatmap-industry";
      nameTd.textContent = r.industry;
      nameTd.addEventListener("click", () => openSectorStocksModal(r.industry));
      tr.appendChild(nameTd);
      r.changes.forEach((pct) => {
        const td = document.createElement("td");
        td.className = "heatmap-cell" + (pct === null || pct === undefined ? " empty-cell" : "");
        td.setAttribute("style", heatCellStyle(pct, maxAbs));
        td.textContent = pct === null || pct === undefined ? "-" : `${pct > 0 ? "+" : ""}${pct.toFixed(1)}%`;
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    sectorHeatmapScroll.innerHTML = "";
    sectorHeatmapScroll.appendChild(table);
  }

  async function loadSectorHeatmap() {
    sectorHeatmapStatus.textContent = "載入中…";
    sectorHeatmapStatus.style.display = "block";
    try {
      const res = await fetch("/api/sector_flow_history");
      const data = await res.json();
      renderSectorHeatmap(data);
    } catch (err) {
      sectorHeatmapStatus.textContent = "載入失敗";
      console.error(err);
    }
  }

  // ---------- 產業資金流向：今日熱力圖（面積=成交值、顏色=漲跌幅，類似股市大盤熱力圖）----------
  const sectorTreemapStatus = $("#sectorTreemapStatus");
  const sectorTreemapLegend = $("#sectorTreemapLegend");
  const sectorTreemapWrap = $("#sectorTreemapWrap");

  // 簡化版樹狀圖（binary treemap）：每次把目前這組項目依累計值切成盡量對半的
  // 兩組，沿著長邊切一刀分配對應比例的寬/高，兩組各自遞迴——不是最嚴謹的
  // squarified treemap，但實作簡單、格子形狀也夠方正，足夠給人一眼看出大小對比。
  function computeTreemap(items, x, y, w, h) {
    if (!items.length) return [];
    if (items.length === 1) return [{ item: items[0], x, y, w, h }];
    const total = items.reduce((s, it) => s + it.value, 0);
    if (total <= 0) return [];
    let cum = 0, splitAt = 1, bestDiff = Infinity;
    for (let i = 0; i < items.length - 1; i++) {
      cum += items[i].value;
      const diff = Math.abs(cum - total / 2);
      if (diff < bestDiff) { bestDiff = diff; splitAt = i + 1; }
    }
    const groupA = items.slice(0, splitAt);
    const groupB = items.slice(splitAt);
    const sumA = groupA.reduce((s, it) => s + it.value, 0);
    const fracA = sumA / total;
    if (w >= h) {
      const wA = w * fracA;
      return [...computeTreemap(groupA, x, y, wA, h), ...computeTreemap(groupB, x + wA, y, w - wA, h)];
    }
    const hA = h * fracA;
    return [...computeTreemap(groupA, x, y, w, hA), ...computeTreemap(groupB, x, y + hA, w, h - hA)];
  }

  const TREEMAP_SCALE_PCT = 6; // 顏色深淺對應的漲跌幅上限，超過這個幅度一律用最深的顏色
  function treemapColor(pct) {
    const clamped = Math.max(-TREEMAP_SCALE_PCT, Math.min(TREEMAP_SCALE_PCT, pct));
    const alpha = 0.25 + (Math.abs(clamped) / TREEMAP_SCALE_PCT) * 0.65;
    const rgb = pct >= 0 ? "208,59,59" : "12,163,12";
    return `rgba(${rgb}, ${alpha.toFixed(2)})`;
  }

  function renderTreemapLegend(legendEl) {
    const steps = [-6, -3, -1, 1, 3, 6];
    legendEl.innerHTML = "圖例：" + steps.map((pct) =>
      `<span class="chip" style="background:${treemapColor(pct)}">${pct > 0 ? "+" : ""}${pct}%</span>`
    ).join("");
  }

  // wrapEl/legendEl/statusEl：同一套渲染邏輯要同時給彈窗裡的大版跟首頁的精簡版用，
  // 所以目標容器一律當參數傳進來，不寫死抓固定的 DOM 節點。
  function renderSectorTreemapInto(rows, wrapEl, legendEl, statusEl) {
    if (!rows.length) {
      if (statusEl) { statusEl.textContent = "查無資料"; statusEl.style.display = "block"; }
      wrapEl.innerHTML = "";
      return;
    }
    if (statusEl) statusEl.style.display = "none";
    renderTreemapLegend(legendEl);

    const items = [...rows]
      .filter((r) => r.total_value_billion > 0)
      .sort((a, b) => b.total_value_billion - a.total_value_billion)
      .map((r) => ({ value: r.total_value_billion, row: r }));

    const W = 1000, H = 460;
    const placed = computeTreemap(items, 0, 0, W, H);

    wrapEl.innerHTML = "";
    for (const { item, x, y, w, h } of placed) {
      const r = item.row;
      const cell = document.createElement("div");
      cell.className = "treemap-cell";
      cell.style.left = `${(x / W) * 100}%`;
      cell.style.top = `${(y / H) * 100}%`;
      cell.style.width = `${(w / W) * 100}%`;
      cell.style.height = `${(h / H) * 100}%`;
      cell.style.background = treemapColor(r.value_weighted_change_pct);
      cell.title = `${r.industry}：${r.value_weighted_change_pct > 0 ? "+" : ""}${fmtNum(r.value_weighted_change_pct)}%・成交值 ${fmtNum(r.total_value_billion, 1)} 億`;

      // 格子太小的時候文字會爆版，依格子面積決定要不要顯示文字、字要多大
      const areaPx = (w / W) * wrapEl.clientWidth * (h / H) * wrapEl.clientHeight;
      if (w > 28 && h > 22) {
        const nameSize = Math.max(10, Math.min(16, Math.sqrt(Math.max(areaPx, 0)) / 8));
        const name = document.createElement("div");
        name.className = "tc-name";
        name.style.fontSize = `${nameSize}px`;
        name.textContent = r.industry;
        cell.appendChild(name);
        if (h > 34) {
          const pctEl = document.createElement("div");
          pctEl.className = "tc-pct";
          pctEl.style.fontSize = `${Math.max(9, nameSize - 3)}px`;
          pctEl.textContent = `${r.value_weighted_change_pct > 0 ? "+" : ""}${fmtNum(r.value_weighted_change_pct)}%`;
          cell.appendChild(pctEl);
        }
      }

      cell.addEventListener("click", () => openSectorStocksModal(r.industry));
      wrapEl.appendChild(cell);
    }
  }

  // ---------- 首頁精簡版熱力圖（不用開彈窗就能看，跟指數列一樣是常駐資訊） ----------
  const homeTreemapStatus = $("#homeTreemapStatus");
  const homeTreemapLegend = $("#homeTreemapLegend");
  const homeTreemapWrap = $("#homeTreemapWrap");

  async function loadHomeTreemap() {
    if (!homeTreemapWrap) return;
    try {
      const res = await fetch("/api/sector_flow");
      const data = await res.json();
      showSectorDate(data.data || []);
      renderSectorTreemapInto(data.data || [], homeTreemapWrap, homeTreemapLegend, homeTreemapStatus);
    } catch (err) {
      if (homeTreemapStatus) { homeTreemapStatus.textContent = "載入失敗"; homeTreemapStatus.style.display = "block"; }
      console.error("loadHomeTreemap failed", err);
    }
  }

  // 首頁不用固定比例（vh），改成量實際剩下多少空間就用多少：扣掉選單、指數列、頁尾之後
  // 全部給首頁那一格，寬螢幕整頁塞得進一個畫面不用捲動；窄螢幕改成上下排，高度用 CSS 的預設值。
  function fitHomeHeight() {
    const grid = $("#homeGrid"), footer = document.querySelector("footer");
    if (!grid || !footer) return;
    if (window.innerWidth < 1000) { grid.style.height = ""; return; }
    const top = grid.getBoundingClientRect().top + window.scrollY;
    const footerStyle = getComputedStyle(footer);
    const below = footer.offsetHeight + parseFloat(footerStyle.marginTop) + (parseFloat(getComputedStyle(document.body).paddingBottom) || 0);
    grid.style.height = `${Math.max(560, Math.min(820, window.innerHeight - top - below - 8))}px`;
  }
  let fitHomeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(fitHomeTimer);
    fitHomeTimer = setTimeout(() => { fitHomeHeight(); if (homeSectorView === "treemap") loadHomeTreemap(); }, 150);
  });

  // 資金流向（泡泡圖）只掛一次，之後再打開接著看
  let sectorRotationMounted = false;
  function openSectorModal() {
    openModal("產業資金流向", $("#sectorRotationCard"), () => {
      if (sectorRotationMounted) return;
      sectorRotationMounted = true;
      mountRotation($("#sectorRotationView"), {
        onEmpty: () => { $("#sectorRotationView").innerHTML = `<div class="empty">還沒有籌碼資料：到「籌碼 → 隔日沖分點」按「檢查更新」</div>`; },
      });
    });
  }
  function openTreemapModal() {
    openModal("產業熱力圖", $("#sectorTreemapCard"), () => { loadSectorFlow(); loadSectorHeatmap(); });
  }
  $("#navSectorBtn").addEventListener("click", openSectorModal);
  $("#navTreemapBtn").addEventListener("click", openTreemapModal);
