  // ---------- 籌碼雷達（radar/ 子套件，頁面在 /radar/ 底下，用 iframe 放進彈窗） ----------
  // 用 iframe 是因為那幾頁有自己的樣式和 ECharts 圖表，直接塞進來會跟主站的 table/button 樣式互相干擾。
  const RADAR_TITLES = {
    "index.html": "隔日沖分點", "bottom.html": "抄底雷達", "sectors.html": "族群強度",
    "strategy.html?view=compare": "哪種方法比較準", "strategy.html?view=today": "明日進場清單", "strategy.html?view=disposal": "處置股做多", "strategy.html?view=hot": "處置前強勢股",
    "strategy.html?view=revenue": "營收強勢股", "strategy.html?view=pair": "一多一空",
  };

  function radarFrame(url, title) {
    const wrap = document.createElement("div");
    wrap.className = "radar-frame";
    const frame = document.createElement("iframe");
    frame.src = `/radar/${url}`;
    frame.title = title;
    wrap.appendChild(frame);
    return wrap;
  }

  for (const btn of document.querySelectorAll("[data-radar]")) {
    const title = RADAR_TITLES[btn.dataset.radar];
    btn.addEventListener("click", () => openModal(title, radarFrame(btn.dataset.radar, title)));
  }

  // 首頁第一格：回測勝率六成以上的方法，下個交易日有哪些可以買
  async function loadHomeToday() {
    const el = $("#homeToday"), before = el.offsetHeight;
    try {
      const r = await fetch("/radar/api/today"), d = await r.json();
      const bits = !r.ok ? [make("span", "muted", "還沒有資料，按這裡準備")]
        : [make("span", d.buy.length ? "scan-count" : "muted", d.buy.length ? `下個交易日可以買 ${d.buy.length} 檔` : `${scanDay(d.date)} 收盤沒有新的`),
          ...d.buy.slice(0, 4).map((n) => make("span", "scan-name", n)), make("span", "muted", `還沒賣的 ${d.hold} 筆`)];
      el.replaceChildren(make("b", null, "明日進場清單"), ...bits, make("span", "go", "看清單 →"));
    } catch (err) {
      console.error("loadHomeToday failed", err);
    }
    if (el.offsetHeight !== before) fitHomeHeight();
  }
  $("#homeToday").addEventListener("click", () => $('[data-radar="strategy.html?view=today"]').click());

  // 策略選股名單點股票：頁面在 iframe 裡，請主站開走勢圖
  window.addEventListener("message", (e) => {
    if (e.origin !== location.origin || !e.data) return;
    if (e.data.type === "open-view") { // 比較頁點方法名稱：開那個方法自己的畫面
      const url = `strategy.html?view=${e.data.view}`, title = RADAR_TITLES[url];
      if (title) openModal(title, radarFrame(url, title));
      return;
    }
    if (e.data.type !== "open-stock") return;
    const { code, name } = e.data;
    if (/^\d{4}$/.test(code)) selectStock(code, String(name || code));
  });

  async function openBranchChips(code, name) {
    const title = `分點籌碼：${name}`;
    const container = document.createElement("div");
    container.innerHTML = `<p class="empty"><span class="spinner"></span>整理券商分點資料中…（第一次查這檔要抓 60 天分點，大約 20-40 秒）</p>`;
    openModal(title, container);
    const fail = (msg) => {
      if (modalBody.firstElementChild !== container) return;
      const p = document.createElement("p");
      p.className = "empty";
      p.textContent = msg;
      container.replaceChildren(p);
    };
    try {
      const res = await fetch(`/radar/api/stock?q=${encodeURIComponent(code)}`);
      const data = await res.json();
      if (modalBody.firstElementChild !== container) return; // 等待時已經關掉或開了別的
      if (!data.ok) { fail(data.error || "載入失敗，請稍後再試"); return; }
      container.className = "radar-frame";
      container.replaceChildren(...radarFrame(data.url, title).children);
    } catch (err) {
      console.error(err);
      fail("載入失敗，請稍後再試");
    }
  }

  $("#branchChipsBtn").addEventListener("click", () => {
    if (state.selectedIsIndex || !state.selectedCode) {
      const container = document.createElement("div");
      container.innerHTML = `<p class="empty">請先點選一檔個股（不支援大盤指數）</p>`;
      openModal("分點籌碼", container);
      return;
    }
    openBranchChips(state.selectedCode, state.selectedName || state.selectedCode);
  });

  // 伺服器用 TST_RADAR=0 關掉這一區時，把按鈕藏起來
  fetch("/radar/api/status").then((r) => r.json()).then((s) => {
    if (s.enabled === false) { document.body.classList.add("radar-off"); fitHomeHeight(); }
  }).catch(() => {});

