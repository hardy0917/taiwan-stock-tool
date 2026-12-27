(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const tilesEl = $("#tiles");
  const tilesEmptyEl = $("#tilesEmpty");
  const lastUpdatedEl = $("#lastUpdated");
  const chartTitle = $("#chartTitle");
  const chartMeta = $("#chartMeta");
  const tooltip = $("#tooltip");

  // 深色／淺色介面切換時，lightweight-charts 用 canvas 畫顏色，不會像 CSS 變數那樣自動
  // 跟著換——各處建立圖表時把「用同一批資料重畫一次」的函式註冊進來，主題切換時全部呼叫一次
  const activeChartRedraws = new Set();

  const DEFAULT_WATCHLIST = ["2330", "2317", "2454"];
  const state = {
    watchlist: JSON.parse(localStorage.getItem("watchlist") || "null") || DEFAULT_WATCHLIST,
    quotes: {},          // code -> quote object
    allRows: [],          // 全市場最近一天的收盤，打開排行時才載入
    selectedCode: null,
    selectedName: "",
    months: 3,
    viewMode: "daily",     // "daily"（日K）| "60m" | "5m" | "intraday"（今日走勢）
    showBollinger: false,
    showFib: false,
    showSignals: true,     // K線上標出進出場訊號（見 02b_signals.js）
    selectedIsIndex: false,
    selectedIndexKey: null,
  };

  // ---------- helpers ----------
  function make(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text != null) el.textContent = text;
    return el;
  }

  const textCell = (text, left) => {
    const td = make("td");
    if (left) td.style.textAlign = "left";
    td.textContent = text;
    return td;
  };

  // 一格一個數字的方塊：[[標題, 內容], …]，內容可以是 HTML
  function refGrid(items) {
    const grid = make("div", "ref-grid");
    grid.innerHTML = items.map(([label, value]) => `<div class="ref-item"><div class="label">${label}</div><div class="value">${value}</div></div>`).join("");
    return grid;
  }

  // 圖例的一項：色塊＋文字
  function legendItem(color, text, cls = "swatch") {
    const item = make("div", "item"), sw = make("span", cls);
    sw.style.background = color;
    item.append(sw, make("span", null, text));
    return item;
  }

  // 在目前的視窗裡載入資料：先顯示載入中，拿到後把 build(data) 放進 target；build 回傳文字就當成訊息。
  // 等待的時候使用者已經關掉或換了視窗，就什麼都不做。
  async function loadInto(target, url, loading, build, failed = "載入失敗，請稍後再試") {
    const page = modalBody.firstElementChild;
    const say = (html) => { target.innerHTML = `<p class="empty">${html}</p>`; };
    say(`<span class="spinner"></span>${loading}`);
    try {
      const data = await (await fetch(url)).json();
      if (modalBody.firstElementChild !== page) return;
      const content = build(data);
      if (typeof content === "string") say(escapeHtml(content));
      else target.replaceChildren(content);
    } catch (err) {
      console.error(err);
      if (modalBody.firstElementChild === page) say(failed);
    }
  }

  // 走勢圖上的分析按鈕：有選個股才 open(代號, 名稱)，沒有就提示
  function onStockButton(id, title, open) {
    $(id).addEventListener("click", () => {
      if (!state.selectedIsIndex && state.selectedCode) { open(state.selectedCode, state.selectedName || state.selectedCode); return; }
      const box = make("div");
      box.appendChild(make("p", "empty", "請先從觀察清單、選股結果或漲跌排行點選一檔個股（不支援大盤指數）"));
      openModal(title, box);
    });
  }

  // 圖表共用的外框：透明底、格線、十字線。lightweight-charts 不會自己跟著容器變寬，這裡一起處理，remove() 時停掉
  function baseChart(container, height, timeScale = {}, onWidth = null) {
    const chart = LightweightCharts.createChart(container, {
      width: container.clientWidth, height,
      layout: { background: { color: "transparent" }, textColor: cssVar("--text-muted") },
      grid: { vertLines: { color: cssVar("--gridline") }, horzLines: { color: cssVar("--gridline") } },
      rightPriceScale: { borderColor: cssVar("--border") },
      timeScale: { borderColor: cssVar("--border"), fixLeftEdge: true, fixRightEdge: true, ...timeScale }, // 滑到資料最左、最右就停住
      crosshair: { mode: LightweightCharts.CrosshairMode.Magnet },
    });
    const observer = new ResizeObserver((entries) => {
      const w = entries[0].contentRect.width;
      if (w <= 0) return;
      chart.applyOptions({ width: w });
      onWidth?.();
    });
    observer.observe(container);
    const remove = chart.remove.bind(chart);
    chart.remove = () => { observer.disconnect(); remove(); };
    return chart;
  }

  function saveWatchlist() {
    localStorage.setItem("watchlist", JSON.stringify(state.watchlist));
  }

  function escapeHtml(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  // 通用「圓圈i」資訊說明圖示：滑鼠移過去或用 Tab 鍵 focus 到都會顯示提示文字，
  // 純CSS做hover效果，不用額外綁事件。tabindex 讓鍵盤/觸控裝置也能點到看到說明。
  function infoIcon(text) {
    return `<span class="info-icon" tabindex="0">i<span class="info-icon-tip">${escapeHtml(text)}</span></span>`;
  }

  function fmtNum(n, digits = 2) {
    if (n === null || n === undefined || Number.isNaN(n)) return "-";
    return n.toLocaleString("zh-TW", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  }

  function fmtVolume(shares) {
    if (!shares && shares !== 0) return "-";
    return Math.round(shares / 1000).toLocaleString("zh-TW") + " 張";
  }

  function directionClass(v) {
    if (v > 0) return "up";
    if (v < 0) return "down";
    return "flat";
  }

  function directionArrow(v) {
    if (v > 0) return "▲";
    if (v < 0) return "▼";
    return "‒";
  }

  function setLastUpdated() {
    const now = new Date();
    lastUpdatedEl.textContent = "最後更新 " + now.toLocaleTimeString("zh-TW", { hour12: false });
  }

  // ---------- watchlist ----------
  function renderTiles() {
    tilesEl.innerHTML = "";
    tilesEmptyEl.style.display = state.watchlist.length ? "none" : "block";
    for (const code of state.watchlist) {
      const q = state.quotes[code];
      const tile = make("div", "tile" + (state.selectedCode === code ? " selected" : ""));
      tile.dataset.code = code;

      const codeEl = make("div", "code", code);

      const nameEl = make("div", "name", q ? q.name : "讀取中…");

      const priceEl = make("div", "price", q && q.price !== null ? fmtNum(q.price) : "-");

      const deltaEl = make("div");
      if (q && q.change !== null) {
        deltaEl.className = "delta " + directionClass(q.change);
        deltaEl.textContent = `${directionArrow(q.change)} ${fmtNum(Math.abs(q.change))} (${fmtNum(Math.abs(q.changePct))}%)`;
      } else {
        deltaEl.className = "delta flat";
        deltaEl.textContent = "-";
      }

      const rmBtn = make("button", "rm", "✕");
      rmBtn.title = "移除";
      rmBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        state.watchlist = state.watchlist.filter((c) => c !== code);
        saveWatchlist();
        renderTiles();
      });

      tile.append(codeEl, nameEl, priceEl, deltaEl, rmBtn);
      const sig = signalBriefTag(code);
      if (sig) tile.appendChild(sig);
      tile.addEventListener("click", () => selectStock(code, q ? q.name : code));
      tilesEl.appendChild(tile);
    }
  }

  async function refreshQuotes() {
    if (!state.watchlist.length) return;
    try {
      const res = await fetch("/api/quote?codes=" + encodeURIComponent(state.watchlist.join(",")));
      const data = await res.json();
      for (const q of data.quotes || []) {
        state.quotes[q.code] = q;
      }
      renderTiles();
      setLastUpdated();
    } catch (err) {
      console.error("refreshQuotes failed", err);
    }
  }

  const INDEX_ORDER = [
    { key: "taiex", short: "加權" },
    { key: "tpex", short: "櫃買" },
    { key: "sox", short: "費半" },
    { key: "txf", short: "台指期" },
    { key: "usdjpy", short: "美元/日圓" },
    { key: "usdtwd", short: "美元/台幣" },
  ];

  async function loadIndices() {
    try {
      const res = await fetch("/api/indices");
      const data = await res.json();
      const bar = $("#indicesBar");
      bar.innerHTML = "";
      for (const { key, short } of INDEX_ORDER) {
        const idx = data[key];
        if (!idx || idx.price == null) continue;
        const item = make("div", "idx-item");
        const nameEl = make("span", "idx-name", idx.session ? `${short}(${idx.session})` : short);
        const priceEl = make("span", "idx-price", fmtNum(idx.price));
        const chgEl = make("span", "idx-chg " + directionClass(idx.change_pct ?? 0));
        chgEl.textContent = idx.change_pct != null
          ? `${directionArrow(idx.change_pct)} ${fmtNum(Math.abs(idx.change_pct))}%`
          : "-";
        item.append(nameEl, priceEl, chgEl);
        item.style.cursor = "pointer";
        item.title = "點擊查看走勢圖";
        item.addEventListener("click", () => { openChartModal(); loadIndexChart(key, idx.name); });
        bar.appendChild(item);
      }
    } catch (err) {
      console.error("loadIndices failed", err);
    }
  }

  $("#watchlistForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const input = $("#codeInput");
    const code = input.value.trim();
    if (!code) return;
    // 代碼目錄載入好的話先驗證：輸入不存在的代碼（打錯字、或自動完成沒選到就送出）
    // 加進觀察清單，不只是那一檔股票查不到報價——證交所報價 API 是整批一起查，
    // 混進一個不存在的代碼會讓「同一批」裡其他原本正常的股票也一起查不到。
    if (stockDirectory.length && !stockDirectory.some((s) => s.code === code)) {
      codeSearch.showEmpty();
      return;
    }
    if (!state.watchlist.includes(code)) {
      state.watchlist.push(code);
      saveWatchlist();
      renderTiles();
      refreshQuotes();
    }
    input.value = "";
    codeSearch.hide();
  });

  // ---------- 代碼／名稱自動完成（輸入中文名稱或不完整代碼都能選）----------
  let stockDirectory = [];
  let stockDirectoryPromise = null;

  function ensureStockDirectory() {
    if (stockDirectory.length) return Promise.resolve(stockDirectory);
    if (!stockDirectoryPromise) {
      stockDirectoryPromise = fetch("/api/stock_directory")
        .then((res) => res.json())
        .then((data) => {
          stockDirectory = data.data || [];
          return stockDirectory;
        })
        .catch((err) => { console.error(err); return []; });
    }
    return stockDirectoryPromise;
  }

  async function findStocks(q) {
    const dir = await ensureStockDirectory();
    const ql = q.toLowerCase();
    const rank = (s) => {
      const code = s.code.toLowerCase();
      if (code === ql) return 0;
      if (code.startsWith(ql)) return 1;
      if (s.name.startsWith(q)) return 2;
      if (code.includes(ql)) return 3;
      if (s.name.includes(q)) return 4;
      return 9;
    };
    const notStock = (s) => !/^[1-9]\d{3}$/.test(s.code); // ETF、ETN、特別股
    return dir
      .map((s) => ({ s, r: rank(s) }))
      .filter((x) => x.r < 9)
      .sort((a, b) => a.r - b.r || notStock(a.s) - notStock(b.s) || a.s.code.localeCompare(b.s.code)) // 同樣符合時一般股票排前面
      .slice(0, 8)
      .map((x) => x.s);
  }

  // 把輸入框接上「代號／名稱」建議清單。onPick 收到選中的 {code, name}；
  // enterPicksFirst：沒用方向鍵選也可以直接按 Enter 選第一筆（右上角搜尋框用）。
  function attachStockSearch(input, listEl, { onPick, enterPicksFirst = false }) {
    let matches = [];
    let active = -1;

    function hide() {
      listEl.classList.remove("open");
      listEl.innerHTML = "";
      matches = [];
      active = -1;
    }
    function pick(stock) {
      hide();
      onPick(stock);
    }
    function render(found) {
      matches = found;
      active = -1;
      listEl.innerHTML = found.length ? "" : `<div class="empty-item">查無符合的代碼或名稱</div>`;
      for (const m of found) {
        const item = make("div", "item");
        item.innerHTML = `<span class="code">${escapeHtml(m.code)}</span><span class="name">${escapeHtml(m.name)}</span>`;
        item.addEventListener("mousedown", (e) => {
          e.preventDefault(); // 避免 input 先觸發 blur 把清單關掉
          pick(m);
        });
        listEl.appendChild(item);
      }
      listEl.classList.add("open");
    }
    function move(step) {
      active = Math.max(0, Math.min(active + step, matches.length - 1));
      listEl.querySelectorAll(".item").forEach((el, i) => el.classList.toggle("active", i === active));
      listEl.children[active]?.scrollIntoView({ block: "nearest" });
    }
    async function update() {
      const q = input.value.trim();
      if (!q) { hide(); return; }
      const found = await findStocks(q);
      if (input.value.trim() === q && document.activeElement === input) render(found); // 內容已變化就是過期結果
    }

    input.addEventListener("input", (e) => { if (!e.isComposing) update(); });
    input.addEventListener("compositionend", update); // 中文輸入法選完字才查，拼注音途中不查
    input.addEventListener("keydown", async (e) => {
      if (e.isComposing) return; // 選字時的 Enter、方向鍵是給輸入法用的
      if ((e.key === "ArrowDown" || e.key === "ArrowUp") && matches.length) {
        e.preventDefault();
        move(e.key === "ArrowDown" ? 1 : -1);
      } else if (e.key === "Enter" && active >= 0) {
        e.preventDefault();
        pick(matches[active]);
      } else if (e.key === "Enter" && enterPicksFirst) {
        e.preventDefault();
        const q = input.value.trim();
        if (!q) return;
        const found = await findStocks(q);
        if (input.value.trim() !== q) return;
        if (found.length) pick(found[0]);
        else render([]);
      } else if (e.key === "Escape") {
        hide();
      }
    });
    input.addEventListener("blur", () => {
      setTimeout(hide, 150); // 延遲一下，讓點擊清單項目的 mousedown 先觸發
    });
    return { hide, showEmpty: () => render([]) };
  }

  const codeSearch = attachStockSearch($("#codeInput"), $("#codeInputSuggestions"), {
    onPick: (stock) => { $("#codeInput").value = stock.code; },
  });

  // ---------- 深／淺色介面切換 ----------
  const themeToggleBtn = $("#themeToggleBtn");

  function isDarkActive() {
    return document.documentElement.dataset.theme
      ? document.documentElement.dataset.theme === "dark"
      : window.matchMedia("(prefers-color-scheme: dark)").matches;
  }

  function updateThemeToggleIcon() {
    themeToggleBtn.textContent = isDarkActive() ? "☀️" : "🌙";
  }

  themeToggleBtn.addEventListener("click", () => {
    const next = isDarkActive() ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("theme", next); } catch {}
    updateThemeToggleIcon();
    // 等CSS變數的新值生效一個frame之後，正在畫面上的圖表（如果有）才重畫得到正確顏色。
    // 先用 Array.from 拍一張快照再跑迴圈：每次重畫（drawChart）都會把自己的新版
    // redraw 函式重新 add 回 activeChartRedraws，如果直接對 Set 本身 forEach，
    // 新加進來的項目會被同一輪 forEach 繼續吃到，變成無窮迴圈。
    requestAnimationFrame(() => { Array.from(activeChartRedraws).forEach((fn) => fn()); });
  });

  updateThemeToggleIcon();

