  // ---------- 個股進出場訊號（日K／60分K／5分K；規則和回測在 signals.py、signal_backtest.py） ----------
  const SIGNAL_TFS = ["1d", "60m", "5m"];
  const SIGNAL_STATES = {
    entry: { text: "進場訊號", cls: "long" },
    hold: { text: "多單進行中", cls: "long" },
    exit: { text: "出場訊號", cls: "warn" },
    avoid: { text: "轉弱，先避開", cls: "short" },
    wait: { text: "觀望", cls: "idle" },
  };
  const SIGNAL_TRENDS = { "1": { text: "偏多", cls: "up" }, "-1": { text: "偏空", cls: "down" }, "0": { text: "盤整", cls: "flat" } };
  const SIGNAL_REFRESH_MS = 60000;
  let signalData = null;      // 目前這檔股票的 /api/signals 結果
  let signalMarkers = null;   // K線上的箭頭
  let signalLines = [];       // 進場／停損的水平線
  let signalOwner = null;     // 上面兩個畫在哪一張圖上；圖重建之後舊的已經跟著圖一起消失，不能再碰
  let signalToken = 0;

  const currentTf = () => (state.viewMode in TF_VISIBLE_BARS ? state.viewMode : state.viewMode === "intraday" ? "5m" : "1d");
  const sigDate = (t) => new Date(t * 1000).toISOString(); // t 是把台灣時間當 UTC 存的秒數
  const sigDay = (t) => `${Number(sigDate(t).slice(5, 7))}/${Number(sigDate(t).slice(8, 10))}`;
  const sigTime = (t, tf) => (tf === "1d" ? sigDate(t).slice(0, 10).replaceAll("-", "/") : `${sigDay(t)} ${sigDate(t).slice(11, 16)}`);
  const signed = (v, digits = 1) => { // 四捨五入後是 0 就不要帶正負號（避免出現 -0.0%）
    const r = Number(v.toFixed(digits));
    return `${r > 0 ? "+" : ""}${fmtNum(r === 0 ? 0 : r, digits)}%`;
  };

  function make(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text != null) el.textContent = text;
    return el;
  }

  function clearSignals() {
    signalToken++;
    signalData = null;
    $("#signalPanel").style.display = "none";
    $("#signalDetail").style.display = "none";
  }

  async function loadSignals(code, quiet = false) {
    const token = ++signalToken;
    const panel = $("#signalPanel");
    if (!quiet) {
      panel.style.display = "block";
      panel.innerHTML = `<div class="sig-loading"><span class="spinner"></span>計算進出場訊號中…</div>`;
    }
    try {
      const res = await fetch(`/api/signals?code=${encodeURIComponent(code)}`);
      const data = await res.json();
      if (token !== signalToken) return; // 已經切到別檔股票
      if (data.error) throw new Error(data.error);
      signalData = data;
      renderSignals();
      if (state.viewMode in TF_VISIBLE_BARS) { if (!quiet) renderTfChart(); }
      else drawSignalMarks();
    } catch (err) {
      if (token !== signalToken || quiet) return;
      panel.innerHTML = "";
      panel.appendChild(make("div", "sig-loading", `訊號算不出來：${err.message}`));
    }
  }

  // 盤中開著走勢圖時每分鐘重算一次；只更新面板，不重畫圖，才不會打斷正在縮放的畫面
  setInterval(() => {
    if (!signalData || !state.selectedCode || !$("#chartCard").offsetParent || document.hidden) return;
    const now = new Date(Date.now() + 8 * 3600e3), min = now.getUTCHours() * 60 + now.getUTCMinutes();
    if (now.getUTCDay() % 6 && min >= 540 && min <= 815) loadSignals(state.selectedCode, true);
  }, SIGNAL_REFRESH_MS);

  function renderTfChart() {
    const tf = state.viewMode;
    chartTitle.textContent = `${state.selectedName || state.selectedCode} (${state.selectedCode}) ${tf === "60m" ? "60分K" : "5分K"}`;
    $("#analysisPanel").style.display = "none";
    const d = signalData?.tfs?.[tf];
    if (!d?.bars?.length) {
      destroyPriceChart();
      $("#chart").innerHTML = "";
      $("#chartLegend").innerHTML = "";
      chartMeta.textContent = signalData ? (d?.error || "這個週期沒有資料") : "載入中…";
      return;
    }
    drawChart(withMovingAverages(d.bars.map(([time, open, high, low, close, volume]) =>
      ({ time, date: new Date(time * 1000), open, high, low, close, volume }))));
    renderChartLegend();
    chartMeta.textContent = `最後一根 ${sigTime(d.last_t, tf)}，收 ${fmtNum(d.bars[d.bars.length - 1][4])}（Yahoo 報價，盤中約延遲 20 分鐘）`;
  }

  // ---------- K線上的箭頭與價位線 ----------
  function drawSignalMarks() {
    if (!priceChartCandles) return;
    if (signalOwner === priceChartCandles) {
      for (const line of signalLines) priceChartCandles.removePriceLine(line);
      signalMarkers?.detach();
    }
    signalOwner = priceChartCandles;
    signalLines = [];
    signalMarkers = null;
    const tf = currentTf(), d = signalData?.tfs?.[tf];
    if (!state.showSignals || state.selectedIsIndex || state.viewMode === "intraday" || !d?.status) return;

    const toTime = (t) => (tf === "1d" ? sigDate(t).slice(0, 10) : t);
    const first = priceChartPoints.length ? pointTime(priceChartPoints[0]) : null;
    const marks = [];
    for (const t of d.trades) {
      if (t.entry_t) marks.push({ time: toTime(t.entry_t), position: "belowBar", shape: "arrowUp", color: cssVar("--up"), text: "進" });
      if (t.exit_t) {
        marks.push({ time: toTime(t.exit_t), position: "aboveBar", shape: "square", color: cssVar("--text-primary"), text: `出 ${signed(t.pct, 0)}` });
      }
    }
    for (const t of d.bears) marks.push({ time: toTime(t), position: "aboveBar", shape: "arrowDown", color: cssVar("--down"), text: "弱" });
    const usable = marks.filter((m) => first == null || m.time >= first).sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
    signalMarkers = LightweightCharts.createSeriesMarkers(priceChartCandles, usable);

    const st = d.status, addLine = (price, color, title) => price && signalLines.push(priceChartCandles.createPriceLine({
      price, color, title, lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: true,
    }));
    if (st.state === "hold" || st.state === "entry" || st.state === "exit") {
      addLine(st.entry, cssVar("--up"), "進場");
      addLine(st.stop, cssVar("--down"), "停損");
    } else if (st.plan && st.trend >= 0) {
      addLine(st.plan.entry, cssVar("--text-muted"), "突破價");
    }
  }

  // ---------- 圖上方：結論＋三個週期 ----------
  function levelItem(label, value, note, cls) {
    const box = make("div", "sig-level");
    box.append(make("span", "k", label), make("span", `v ${cls || ""}`, value));
    if (note) box.appendChild(make("span", "n", note));
    return box;
  }

  function levelRow(st, tf, checks) {
    const row = make("div", "sig-levels");
    const riskNote = (p) => `距離 ${fmtNum(p.risk_pct, 1)}%`;
    if (st.state === "entry") {
      row.append(levelItem("進場參考", fmtNum(st.entry), "下一根開盤價"), levelItem("停損", fmtNum(st.stop), riskNote(st), "down"),
        levelItem("賺到風險 2 倍", fmtNum(st.target), "可以先收一部分", "up"));
    } else if (st.state === "hold" || st.state === "exit") {
      row.append(levelItem("進場價", fmtNum(st.entry), sigTime(st.since, tf)), levelItem("目前損益", signed(st.pct), `第 ${st.bars} 根`, directionClass(st.pct)),
        levelItem("停損", fmtNum(st.stop), "盤中碰到就出", "down"));
      if (st.exit_line) row.appendChild(levelItem("月線", fmtNum(st.exit_line), "收盤跌破就出"));
    } else if (st.plan) {
      row.append(levelItem("要突破", fmtNum(st.plan.entry), `條件成立 ${checks.filter((c) => c.ok).length}／${checks.length}，全到才算進場`), levelItem("停損會放", fmtNum(st.plan.stop), riskNote(st.plan), "down"),
        levelItem("賺到風險 2 倍", fmtNum(st.plan.target), null, "up"));
    }
    return row.childElementCount ? row : null;
  }

  function renderSignals() {
    if (!signalData) return;
    const panel = $("#signalPanel"), detail = $("#signalDetail"), tf = currentTf();
    panel.innerHTML = "";
    panel.style.display = "block";
    const day = signalData.tfs["1d"]?.status;
    const main = SIGNAL_STATES[day?.state] || SIGNAL_STATES.wait;

    const top = make("div", "sig-top");
    top.append(make("span", `sig-chip big ${main.cls}`, main.text), make("p", "sig-summary", signalData.summary));
    panel.appendChild(top);

    const cards = make("div", "sig-tfs");
    for (const key of SIGNAL_TFS) {
      const d = signalData.tfs[key];
      const card = make("button", "sig-tf" + (key === tf ? " active" : ""));
      card.type = "button";
      card.setAttribute("aria-pressed", String(key === tf));
      card.appendChild(make("span", "tf", key === "1d" ? "日K・方向" : key === "60m" ? "60分K・位置" : "5分K・時機"));
      if (d?.status) {
        const tr = SIGNAL_TRENDS[d.status.trend], s = SIGNAL_STATES[d.status.state];
        const line = make("span", "line");
        line.append(make("b", tr.cls, `${d.status.trend > 0 ? "▲ " : d.status.trend < 0 ? "▼ " : ""}${tr.text}`), make("span", `sig-chip ${s.cls}`, s.text));
        card.appendChild(line);
      } else {
        card.appendChild(make("span", "line muted", d?.error || "沒有資料"));
      }
      card.addEventListener("click", () => switchTimeframe(key));
      cards.appendChild(card);
    }
    panel.appendChild(cards);

    const cur = signalData.tfs[tf];
    if (cur?.status) {
      const levels = levelRow(cur.status, tf, cur.checks);
      if (levels) panel.appendChild(levels);
      if (cur.status.off_hours && cur.status.state === "wait") {
        panel.appendChild(make("p", "sig-note", "5分K 只在 09:30～12:05 找進場點，現在不在這段時間。"));
      }
    }
    if (cur?.status.state === "hold") {
      panel.appendChild(make("p", "sig-note", "「進行中」是指照規則在訊號當時進場的那一筆。現在才買，停損位置一樣，但離停損比較遠、風險比較大。"));
    }
    renderSignalDetail(detail, tf, cur);
  }

  // ---------- 圖下方：條件檢查、過去表現、交易紀錄、相關新聞 ----------
  function checkList(title, checks, sub) {
    const box = make("div", "sig-block");
    const met = checks.filter((c) => c.ok).length;
    const h = make("h4", null, title);
    h.appendChild(make("span", "count", `${met}／${checks.length} 成立`));
    box.appendChild(h);
    const ul = make("ul", "sig-checks");
    for (const c of checks) {
      const li = make("li", c.ok ? "ok" : "");
      li.append(make("span", "mark", c.ok ? "✓" : "–"), make("span", "txt", c.label), make("span", "val", c.detail));
      ul.appendChild(li);
    }
    box.appendChild(ul);
    if (sub) box.appendChild(make("p", "sig-note", sub));
    return box;
  }

  const VERDICTS = {
    pass: { text: "有效", cls: "good", note: "前後兩段都賺錢，也都明顯贏過隨機進場。" },
    mixed: { text: "證據還不夠強", cls: "mid", note: "有賺錢，也贏過隨機進場，但差距還可能是運氣。" },
    fail: { text: "不可靠", cls: "bad", note: "扣掉成本後沒有兩段都賺錢，或沒有贏過隨機進場，只能當參考。" },
  };

  function statsBlock(tf) {
    const all = signalData.stats?.rules?.[tf];
    if (!all) return null;
    const box = make("div", "sig-block wide");
    box.appendChild(make("h4", null, "這些規則過去準不準"));
    const wrap = make("div", "scroll-x");
    const table = make("table", "sig-stats");
    table.innerHTML = `<thead><tr><th>規則</th><th>期間</th><th>次數</th><th>賺錢比例</th><th>平均每筆</th><th>隨機進場</th><th>結論</th></tr></thead>`;
    const tb = make("tbody");
    const [from, split, to] = all._range.map((d) => d.slice(0, 7).replace("-", "/"));
    for (const [id, r] of Object.entries(all)) {
      if (id.startsWith("_")) continue;
      const v = VERDICTS[r.verdict];
      [["a", `${from}～${split}`], ["b", `${split}～${to}`]].forEach(([k, span], i) => {
        const p = r[k];
        if (!p) return;
        const tr = make("tr");
        if (i === 0) {
          const name = make("td", null, r.side > 0 ? `做多・${r.name}` : `放空・${r.name}`);
          name.rowSpan = 2;
          tr.appendChild(name);
        }
        tr.append(make("td", "r", span), make("td", null, fmtNum(p.n, 0)), make("td", null, `${fmtNum(p.win, 0)}%`),
          make("td", directionClass(p.avg), signed(p.avg, 2)), make("td", directionClass(p.random), signed(p.random, 2)));
        if (i === 0) {
          const td = make("td");
          td.rowSpan = 2;
          const chip = make("span", `verdict ${v.cls}`, v.text);
          chip.title = v.note;
          td.appendChild(chip);
          tr.appendChild(td);
        }
        tb.appendChild(tr);
      });
    }
    table.appendChild(tb);
    wrap.appendChild(table);
    box.appendChild(wrap);
    const long = all.breakout?.b;
    const tips = {
      "1d": `做多訊號大約 10 次只有 ${Math.round((long?.win || 35) / 10)} 次賺錢，靠的是賺的時候賺得多、賠的時候照停損出場。不停損，這套規則就不成立。`,
      "60m": "60分K 前段幾乎打平，後段才有賺，而且賺的主要是「順著日線和大盤方向做」，突破本身加分不多。日線方向不對時不要做。",
      "5m": "5分K 單獨拿來當沖，扣掉手續費和稅平均是賠錢的。適合的用法是：日K 或 60分K 已經有進場點，再用 5分K 挑時間買。",
    };
    box.appendChild(make("p", "sig-note", tips[tf]));
    box.appendChild(make("p", "sig-note muted",
      `拿全部上市櫃股票回測，只算當時每天成交夠大的（這個週期有 ${fmtNum(all._stocks, 0)} 檔出現過訊號），已扣手續費和稅。「隨機進場」是同樣的多空環境、同樣的出場方式，只是隨便挑一天買。已經下市的股票抓不到資料，實際成績會再差一點。`
      + "放空的規則沒有一個能穩定賺錢，所以圖上的「弱」只當成該避開、該檢查停損的提醒。"));
    return box;
  }

  function tradesBlock(d, tf) {
    const done = d.trades.filter((t) => t.exit_t);
    const box = make("details", "sig-block wide");
    const r = d.record;
    box.appendChild(make("summary", null, r.n
      ? `這檔股票的紀錄：${sigTime(r.since, "1d").slice(0, 7)} 到現在 ${r.n} 次，${r.win}% 賺錢，平均每筆 ${signed(r.avg, 2)}`
      : "這檔股票在這個週期還沒有出現過做多訊號"));
    if (!done.length) return box;
    const wrap = make("div", "scroll-x");
    const table = make("table", "sig-stats");
    table.innerHTML = "<thead><tr><th>規則</th><th>進場</th><th>進場價</th><th>出場</th><th>出場價</th><th>原因</th><th>損益</th></tr></thead>";
    const tb = make("tbody");
    for (const t of done.slice(-12).reverse()) {
      const tr = make("tr");
      tr.append(make("td", null, t.rule), make("td", null, sigTime(t.entry_t, tf)), make("td", null, fmtNum(t.entry)), make("td", null, sigTime(t.exit_t, tf)),
        make("td", null, fmtNum(t.exit)), make("td", null, t.why), make("td", directionClass(t.pct), signed(t.pct, 2)));
      tb.appendChild(tr);
    }
    table.appendChild(tb);
    wrap.appendChild(table);
    box.appendChild(wrap);
    box.appendChild(make("p", "sig-note muted", `最近 ${Math.min(12, done.length)} 筆，損益已扣成本；日K 的損益有把除權息算進去。次數不多，只能看個大概。`));
    return box;
  }

  function renderSignalDetail(box, tf, d) {
    const open = box.querySelector("details")?.open; // 每分鐘更新時，不要把使用者打開的紀錄關起來
    box.innerHTML = "";
    if (!d?.status) { box.style.display = "none"; return; }
    box.style.display = "grid";
    const st = d.status;
    box.appendChild(checkList(`做多條件：${st.rule}`, d.checks, `出場方式：${st.exit_text}。`));
    box.appendChild(checkList("轉弱條件：全部成立就先避開", d.bear_checks, null));
    const stats = statsBlock(tf);
    if (stats) box.appendChild(stats);
    const trades = tradesBlock(d, tf);
    if (open) trades.open = true;
    box.appendChild(trades);
    const news = make("div", "sig-block wide");
    news.style.display = "none";
    box.appendChild(news);
    loadStockNews(state.selectedCode, news);
    box.appendChild(make("p", "sig-note muted wide", "訊號是固定規則算出來的，不是投資建議，也不保證獲利；下單前請自己評估風險。"));
  }

  const stockNewsCache = new Map(); // code -> Promise
  async function loadStockNews(code, box) {
    if (!stockNewsCache.has(code)) {
      stockNewsCache.set(code, fetch(`/api/news?code=${encodeURIComponent(code)}`).then((r) => r.json()).catch(() => ({})));
    }
    const data = await stockNewsCache.get(code);
    const items = data.items || [], material = data.material || [];
    if (!items.length && !material.length) return;
    box.appendChild(make("h4", null, "這檔股票的重點消息"));
    const ul = make("ul", "key-news");
    for (const n of items) ul.appendChild(newsItem(n, { stocks: false }));
    for (const m of material) {
      const li = make("li");
      const row = make("div", "kn-row");
      row.append(make("span", "kn-topic", "公司公告"), make("span", "kn-title", (m.subject || "").replace(/\s+/g, " ")));
      li.append(row, make("div", "kn-meta", `${Number(m.date.slice(-4, -2))}/${Number(m.date.slice(-2))}・公開資訊觀測站`));
      ul.appendChild(li);
    }
    box.appendChild(ul);
    box.style.display = "";
  }

  // ---------- 觀察清單卡片上的小標籤 ----------
  const signalBriefs = {};
  let signalBriefsAt = 0;
  function signalBriefTag(code) {
    const st = signalBriefs[code]?.["1d"];
    if (!st) return null;
    const s = SIGNAL_STATES[st.state], tr = SIGNAL_TRENDS[st.trend];
    const row = make("div", "tile-sig");
    row.append(make("span", `sig-chip ${s.cls}`, s.text), make("span", tr.cls, `日線${tr.text}`));
    return row;
  }
  async function loadSignalBriefs() {
    const missing = state.watchlist.some((c) => !(c in signalBriefs));
    if (!state.watchlist.length || (!missing && Date.now() - signalBriefsAt < 5 * 60000)) return;
    signalBriefsAt = Date.now();
    try {
      const res = await fetch(`/api/signal_briefs?codes=${encodeURIComponent(state.watchlist.join(","))}`);
      Object.assign(signalBriefs, (await res.json()).data || {});
      renderTiles();
    } catch (err) {
      console.error("loadSignalBriefs failed", err);
    }
  }

  $("#signalToggle").addEventListener("change", (e) => {
    state.showSignals = e.target.checked;
    drawSignalMarks();
  });

