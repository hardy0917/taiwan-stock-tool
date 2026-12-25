  // ---------- 今日進場訊號：全市場掃描（後端在 signal_scan.py，每天收盤後自動更新） ----------
  let scanData = null, scanTimer = null, scanTab = "list";
  const scanDay = (iso) => `${Number(iso.slice(5, 7))}/${Number(iso.slice(8, 10))}`;

  async function loadSignalScan() {
    clearTimeout(scanTimer);
    let wait = 300000;
    try {
      scanData = await (await fetch("/api/signal_scan")).json();
      if (!scanData.date) wait = 5000; // 第一次使用正在準備資料，常看一下進度
      renderScanBanner();
      if ($("#scanCard").offsetParent && scanTab === "list") renderScanModal(); // 成績分頁不重畫，免得看到一半跳回最上面
    } catch (err) {
      console.error("loadSignalScan failed", err);
    }
    scanTimer = setTimeout(loadSignalScan, wait);
  }

  function renderScanBanner() {
    const el = $("#homeScan"), d = scanData;
    const before = el.offsetHeight;
    el.innerHTML = "";
    el.appendChild(make("b", null, "今日進場訊號"));
    if (!d.date) {
      el.appendChild(make("span", "muted", d.status === "error" ? "掃描失敗，稍後會自動再試" : `準備中：${d.message || "讀取全市場資料"}`));
    } else {
      el.appendChild(make("span", d.new.length ? "scan-count" : "muted",
        d.new.length ? `${scanDay(d.date)} 收盤有 ${d.new.length} 檔剛出現訊號` : `${scanDay(d.date)} 收盤沒有新訊號`));
      for (const r of d.new.slice(0, 5)) el.appendChild(make("span", "scan-name", r.name));
      if (d.recent.length) el.appendChild(make("span", "muted", `近 5 天進場、還在進行 ${d.recent.length} 檔`));
    }
    const rec = d.date && recentRecord(d.track, d.rules?.[d.market_up ? "breakout" : "rebound"]?.name);
    if (rec) el.appendChild(make("span", rec.avg < 0 || rec.avg < rec.base ? "scan-bad" : "muted", `這套規則近期平均每筆 ${signed(rec.avg, 1)}`));
    el.appendChild(make("span", "go", "看清單 →"));
    if (el.offsetHeight !== before) fitHomeHeight(); // 這一列的高度變了，下面的格子要重新量
  }

  function scanTable(rows, isNew) {
    const wrap = make("div", "scroll-x");
    const table = make("table", "sig-stats scan-table");
    table.innerHTML = `<thead><tr><th>股票</th><th>產業</th><th>收盤</th><th>漲跌</th>${isNew
      ? "<th>停損價</th><th>離停損</th><th>賺到風險 2 倍</th>"
      : "<th>進場日</th><th>進場價</th><th>目前損益</th><th>停損價</th><th>離停損</th>"}<th>每天成交</th><th></th></tr></thead>`;
    const tb = make("tbody");
    for (const r of rows) {
      const tr = make("tr");
      const name = make("td");
      const open = make("button", "scan-open");
      open.type = "button";
      open.append(make("b", null, r.name), make("span", "muted", r.code));
      open.addEventListener("click", (e) => { e.stopPropagation(); selectStock(r.code, r.name, true); });
      name.appendChild(open);
      if (r.limit_up) name.appendChild(tagChip("漲停", "隔天可能一開盤就買不到，或開很高"));
      e50Tag(name, r.e50);
      if (r.disposed) name.appendChild(tagChip("處置股", "交易有限制，撮合時間拉長"));
      if (r.state === "exit") name.appendChild(tagChip("要出場", "已經觸發出場條件，下一個交易日開盤是規則的出場點"));
      tr.append(name, make("td", null, r.industry.replace(/(工)?業$/, "")), make("td", null, fmtNum(r.close)), make("td", directionClass(r.chg), signed(r.chg, 2)));
      if (isNew) {
        tr.append(make("td", null, fmtNum(r.stop)), make("td", null, `${fmtNum(r.risk, 1)}%`), make("td", null, fmtNum(r.target)));
      } else {
        tr.append(make("td", null, sigDay(r.since)), make("td", null, fmtNum(r.entry)), make("td", directionClass(r.pct), signed(r.pct)),
          make("td", null, fmtNum(r.stop)), make("td", null, `${fmtNum(r.risk, 1)}%`));
      }
      tr.appendChild(make("td", null, `${fmtNum(r.amount, 1)} 億`));
      const act = make("td");
      const has = state.watchlist.includes(r.code);
      const add = make("button", "stock-tag", has ? "已追蹤" : "＋追蹤");
      add.type = "button";
      add.disabled = has;
      add.setAttribute("aria-label", `把 ${r.name} 加進觀察清單`);
      add.addEventListener("click", (e) => {
        e.stopPropagation();
        state.watchlist.push(r.code);
        saveWatchlist();
        renderTiles();
        refreshQuotes();
        add.textContent = "已追蹤";
        add.disabled = true;
      });
      act.appendChild(add);
      tr.appendChild(act);
      tr.addEventListener("click", () => selectStock(r.code, r.name, true));
      tb.appendChild(tr);
    }
    table.appendChild(tb);
    wrap.appendChild(table);
    return wrap;
  }

  function tagChip(text, title) {
    const el = make("span", "scan-tag", text);
    el.title = title;
    return el;
  }

  // 超跌反彈的標示：訊號那天是不是在 0050 低點爆量後 20 個交易日內。只是標示，沒有拿來篩選
  function e50Tag(cell, ok) {
    if (ok !== true && ok !== false) return;
    const el = tagChip(ok ? "0050 符合" : "0050 不符合", `訊號出現那天，${ok ? "" : "不"}在 0050 低點爆量後 20 個交易日內`);
    el.classList.add(ok ? "on" : "off");
    cell.appendChild(el);
  }

  function e50Line(d, stat) {
    const e = d.e50, p = make("p", "scan-verdict");
    p.append(make("span", `verdict ${e.ok ? "good" : ""}`, `0050 條件：${e.ok ? "符合" : e.ok === false ? "不符合" : "還不知道"}`),
      document.createTextNode(e.last
        ? `上次 0050 低點爆量是 ${scanDay(e.last)}，${e.ago ? `到 ${scanDay(d.date)} 過了 ${e.ago} 個交易日` : "就是這一天"}，${e.days} 天內才算符合。`
        : "最近沒有出現 0050 低點爆量。"));
    const bt = stat?.e50, mine = d.track?.past?.rules.find((r) => r.name === stat?.name)?.split?.find((x) => x.e50);
    let text = "";
    if (bt?.yes.b && bt.no.b) text += `回測裡，符合時平均每筆 ${signed(bt.yes.b.avg, 1)}，不符合是 ${signed(bt.no.b.avg, 1)}。`;
    if (mine?.n >= 30) text += `${mine.avg < 0 ? "但" : ""}最近 ${d.track.past.days} 個交易日的名單，符合的 ${fmtNum(mine.n, 0)} 筆平均${mine.avg < 0 ? "也是" : "是"} ${signed(mine.avg, 1)}。`;
    p.appendChild(document.createTextNode(`${text}這只是標示，名單沒有用它篩選。`));
    return p;
  }

  function renderScanModal() {
    const root = $("#scanBody"), d = scanData, box = make("div");
    root.innerHTML = "";
    root.append(segButtons([["list", "今日名單"], ["track", "過去成績"]], scanTab, (id) => { scanTab = id; renderScanModal(); }, "切換名單和成績"), box);
    if (scanTab === "track") { openTrackTab(box); return; }
    if (!d?.date) {
      const p = make("div", "empty");
      p.append(make("div", null, d?.status === "error" ? `掃描失敗，15 分鐘內會自動再試（${d.message}）` : d?.message || "正在讀取資料…"));
      if (d?.status !== "error") p.appendChild(make("div", "sig-note muted", "第一次使用要準備 120 天的全市場日K，大約 10 分鐘，之後每天只要幾秒。可以先關掉這個視窗去看別的。"));
      box.appendChild(p);
      return;
    }
    const rule = d.market_up ? "breakout" : "rebound";
    const stat = d.rules?.[rule];
    const top = make("div", "sig-top");
    top.append(make("span", `sig-chip big ${d.new.length ? "long" : "idle"}`, d.new.length ? `${d.new.length} 檔新訊號` : "沒有新訊號"),
      make("p", "sig-summary", `${scanDay(d.date)} 收盤後的結果。${d.market_up
        ? "大盤在季線上，用「順勢突破」找：創 20 日新高、量放大、季線往上。"
        : "大盤還在季線下，追突破容易失敗，只用「超跌反彈」找：RSI 跌到 30 以下再站回來。"}`));
    box.appendChild(top);

    if (stat) {
      const v = VERDICTS[stat.verdict], line = make("p", "scan-verdict");
      line.append(make("span", `verdict ${v.cls}`, v.text), document.createTextNode(
        `「${stat.name}」過去 100 次大約 ${fmtNum(stat.b.win, 0)} 次賺錢，平均每筆 ${signed(stat.b.avg, 2)}（隨機挑一天買是 ${signed(stat.b.random, 2)}），已扣成本。${v.note}`));
      box.appendChild(line);
      const rec = recentRecord(d.track, stat.name);
      if (rec) {
        const bad = rec.avg < 0 || rec.avg < rec.base, p = make("p", bad ? "scan-warn" : "sig-note",
          `${rec.label}，「${rec.name}」${fmtNum(rec.n, 0)} 筆平均 ${signed(rec.avg, 1)}，同期隨便買是 ${signed(rec.base, 1)}。${bad ? "這套規則最近是失效的，看到名單不要急著買。" : ""}`);
        const go = make("button", "ghost more", "看過去成績 →");
        go.type = "button";
        go.addEventListener("click", () => { scanTab = "track"; renderScanModal(); });
        p.appendChild(go);
        box.appendChild(p);
      }
    }

    if (rule === "rebound" && d.e50) box.appendChild(e50Line(d, stat));

    // 同一天的訊號常常擠在同一個產業，看起來很多檔，其實是同一個賭注
    const all = [...d.new, ...d.recent], count = {};
    for (const r of all) if (r.industry) count[r.industry] = (count[r.industry] || 0) + 1;
    const [ind, n] = Object.entries(count).sort((a, b) => b[1] - a[1])[0] || [];
    if (all.length >= 5 && n / all.length >= 0.4) {
      box.appendChild(make("p", "scan-warn", `${all.length} 檔裡有 ${n} 檔是${ind}，會一起漲、一起跌。全部都買不算分散風險，等於押同一個方向。`));
    }

    box.appendChild(make("h4", null, "剛出現進場訊號（下一個交易日開盤是規則的進場點）"));
    if (d.new.length) {
      box.append(scanTable(d.new, true), make("p", "sig-note", "「離停損」是買了之後照規則停損大約會賠幾 %。數字越大，買的金額要越小。"));
    } else box.appendChild(make("p", "sig-note", "今天沒有股票符合。沒有訊號就是不用動作，不必硬找。"));

    if (d.recent.length) {
      box.appendChild(make("h4", null, `最近 5 天進場、還沒出場（${d.recent.length} 檔）`));
      box.appendChild(scanTable(d.recent, false));
      box.appendChild(make("p", "sig-note", "這些已經過了規則的進場點。現在才買，停損位置一樣，但價格不同、風險也不同。"));
    }

    box.appendChild(make("p", "sig-note muted",
      `掃描範圍是平均每天成交 5,000 萬以上的 ${fmtNum(d.scanned, 0)} 檔普通股（更冷門的沒有回測過，不列），依成交金額排列。每一檔都跟走勢圖上的日K 訊號用同一套規則算。`
      + `${d.failed.length ? `另外有 ${d.failed.length} 檔這次抓不到資料，稍後會自動補。` : ""}這是固定規則篩出來的名單，不是投資建議。`));
  }

  function openScanModal() {
    scanTab = "list";
    openModal("今日進場訊號", $("#scanCard"), renderScanModal);
  }
  $("#navScanBtn").addEventListener("click", openScanModal);
  $("#homeScan").addEventListener("click", openScanModal);

