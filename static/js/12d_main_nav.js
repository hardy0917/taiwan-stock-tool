  // ---------- 主選單（今日／個股／選股／籌碼／市場）：點分類開下拉選單，選項各自的動作在 12_、12b_、10b_ 綁定 ----------
  const mainNav = $("#mainNav");
  const navCats = [...mainNav.querySelectorAll(".nav-cat")];

  function openNavMenu(cat) {
    for (const c of navCats) c.setAttribute("aria-expanded", String(c === cat));
    if (cat && cat.getAttribute("aria-controls") === "navMenu-stock") renderNavWatchItems();
  }
  const openedNavCat = () => navCats.find((c) => c.getAttribute("aria-expanded") === "true");
  const navItems = (cat) => [...cat.nextElementSibling.querySelectorAll("button")].filter((b) => b.offsetParent);

  // 「個股」選單直接列出觀察清單，不用先開觀察清單再點卡片
  function renderNavWatchItems() {
    const box = $("#navWatchItems");
    box.innerHTML = "";
    if (!state.watchlist.length) {
      box.innerHTML = `<p class="note">還沒有追蹤的股票</p>`;
      return;
    }
    for (const code of state.watchlist.slice(0, 10)) {
      const q = state.quotes[code];
      const btn = document.createElement("button");
      btn.type = "button";
      const name = document.createElement("span");
      name.textContent = q ? `${q.name} ${code}` : code;
      const pct = document.createElement("span");
      if (q && q.changePct != null) {
        pct.className = directionClass(q.change);
        pct.textContent = `${fmtNum(q.price)} ${directionArrow(q.change)}${fmtNum(Math.abs(q.changePct))}%`;
      }
      btn.append(name, pct);
      btn.addEventListener("click", () => selectStock(code, q ? q.name : code));
      box.appendChild(btn);
    }
  }

  for (const cat of navCats) {
    cat.addEventListener("click", () => openNavMenu(cat === openedNavCat() ? null : cat));
    // 已經開著一個選單時，滑到別的分類就直接切換（觸控不套用，避免點一下開了又關）
    cat.addEventListener("pointerenter", (e) => {
      const opened = openedNavCat();
      if (e.pointerType === "mouse" && opened && opened !== cat) openNavMenu(cat);
    });
  }
  mainNav.addEventListener("click", (e) => { if (e.target.closest(".nav-menu button")) openNavMenu(null); });
  document.addEventListener("pointerdown", (e) => { if (!mainNav.contains(e.target)) openNavMenu(null); });
  mainNav.addEventListener("focusout", (e) => { if (e.relatedTarget && !mainNav.contains(e.relatedTarget)) openNavMenu(null); });

  mainNav.addEventListener("keydown", (e) => {
    const opened = openedNavCat();
    if (e.key === "Escape" && opened) {
      openNavMenu(null);
      opened.focus();
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      const cat = opened || e.target.closest(".nav-cat");
      if (!cat) return;
      e.preventDefault();
      if (!opened) openNavMenu(cat);
      const items = navItems(cat);
      const i = items.indexOf(document.activeElement) + (e.key === "ArrowDown" ? 1 : -1);
      items[(i + items.length) % items.length]?.focus();
    } else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      const from = navCats.indexOf(opened || e.target);
      if (from < 0) return;
      const next = navCats[(from + (e.key === "ArrowRight" ? 1 : -1) + navCats.length) % navCats.length];
      if (opened) openNavMenu(next);
      next.focus();
    }
  });

  // ---------- 右上角搜尋：選了就直接開走勢圖，不用先加入觀察清單 ----------
  const globalSearch = $("#globalSearch");
  attachStockSearch(globalSearch, $("#globalSearchList"), {
    enterPicksFirst: true,
    onPick: (stock) => {
      globalSearch.value = "";
      globalSearch.blur();
      selectStock(stock.code, stock.name);
    },
  });
  globalSearch.addEventListener("focus", () => openNavMenu(null));
  document.addEventListener("keydown", (e) => {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.target.closest?.("input, textarea, select") || modalOverlay.classList.contains("open")) return;
    e.preventDefault();
    globalSearch.focus();
  });
