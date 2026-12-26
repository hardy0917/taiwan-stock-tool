  // ---------- 漲跌排行、注意股與處置股：打開就是結果，沒有要選的東西 ----------
  function parseDayAll(raw) {
    return raw.map((r) => {
      const close = parseFloat(r.ClosingPrice), change = parseFloat(r.Change), base = close - change;
      return { code: r.Code, name: r.Name, close, pct: base ? (change / base) * 100 : 0, volume: parseFloat(r.TradeVolume) };
    }).filter((r) => !Number.isNaN(r.close) && r.close > 0);
  }

  async function fetchDayAll() {
    if (!state.allRows.length) state.allRows = parseDayAll((await (await fetch("/api/day_all")).json()).data || []);
    return state.allRows;
  }

  // 上市＋上櫃的收盤；每日行情還沒準備好的時候，先用只有上市的那份
  async function fetchLatestDay() {
    const d = await (await fetch("/api/latest_day")).json();
    return d.data.length ? { rows: d.data, note: `${d.date.slice(5).replace("-", "/")} 收盤` } : { rows: await fetchDayAll(), note: "最近一個交易日收盤，還沒有上櫃的資料" };
  }

  // 一欄一張小表：股票、收盤、漲跌，最後一欄依主題不同
  function rankTable(title, rows, lastHead, last, none) {
    const box = make("div"), table = make("table"), tb = make("tbody");
    box.appendChild(make("h4", null, title));
    if (!rows.length) { box.appendChild(make("p", "page-note", none)); return box; }
    table.innerHTML = `<thead><tr><th>股票</th><th>收盤</th><th>漲跌</th><th>${lastHead}</th></tr></thead>`;
    for (const r of rows) {
      const tr = make("tr"), name = make("td", null, r.name);
      name.appendChild(make("span", null, r.code));
      tr.append(name, make("td", null, fmtNum(r.close)), r.pct == null ? make("td", null, "除權息") : make("td", directionClass(r.pct), signed(r.pct, 2)), make("td", null, last(r)));
      tr.addEventListener("click", () => selectStock(r.code, r.name));
      tb.appendChild(tr);
    }
    table.appendChild(tb);
    box.appendChild(table);
    return box;
  }

  // 載入中、失敗的處理都一樣，差別只在畫什麼
  async function fillPage(box, draw) {
    box.replaceChildren(make("div", "empty", "載入中…"));
    try {
      box.replaceChildren(...await draw());
    } catch (err) {
      box.replaceChildren(make("div", "empty", "載入失敗，請關掉再打開一次"));
      console.error(err);
    }
  }

  function openMarketModal() {
    openModal("漲跌排行", $("#marketCard"), () => fillPage($("#marketBody"), async () => {
      const day = await fetchLatestDay();
      $("#marketNote").textContent = `${day.note}。上市、上櫃的普通股，一天成交不到 500 張的不列。`;
      // 排行只看普通股，不然成交量前幾名都是 ETF；一天成交不到 500 張的漲跌幅沒有意義
      const rows = day.rows.filter((r) => r.pct != null && /^[1-9]\d{3}$/.test(r.code) && !r.name.includes("-DR") && r.volume >= 500000);
      const top = (fn) => [...rows].sort(fn).slice(0, 20), vol = (r) => fmtVolume(r.volume);
      return [rankTable("漲最多", top((a, b) => b.pct - a.pct), "成交量", vol), rankTable("跌最多", top((a, b) => a.pct - b.pct), "成交量", vol),
        rankTable("成交量最大", top((a, b) => b.volume - a.volume), "成交量", vol)];
    }));
  }

  function openWarnModal() {
    openModal("注意股、處置股", $("#warnCard"), () => fillPage($("#warnBody"), async () => {
      const [day, att, dis] = await Promise.all([fetchLatestDay(), ...["attention", "disposition"].map(async (x) => (await (await fetch(`/api/${x}`)).json()).data || [])]);
      const by = new Map(day.rows.map((r) => [r.code, r])), pick = (codes) => codes.map((c) => by.get(c)).filter(Boolean); // 只留普通股，權證、可轉債不列
      const now = new Date(), today = `${now.getFullYear() - 1911}/${String(now.getMonth() + 1).padStart(2, "0")}/${String(now.getDate()).padStart(2, "0")}`;
      const until = new Map(dis.map((d) => [d.code, (d.period || "").split(/[～~]/).pop().trim()]).filter(([, end]) => end >= today).sort((a, b) => (a[1] < b[1] ? -1 : 1)));
      const held = pick([...until.keys()]), warned = pick(att);
      return [rankTable(`處置股（${held.length} 檔）`, held, "處置到", (r) => until.get(r.code).slice(-5), "目前沒有處置股。"),
        rankTable(`最近公布的注意股（${warned.length} 檔）`, warned, "成交量", (r) => fmtVolume(r.volume), "最近一天沒有注意股公告。")];
    }));
  }
  $("#navMarketBtn").addEventListener("click", openMarketModal);
  $("#navWarnBtn").addEventListener("click", openWarnModal);

  $("#refreshBtn").addEventListener("click", () => {
    refreshQuotes();
    loadIndices();
    loadHomeTreemap();
    state.allRows = [];
    if (state.selectedCode) loadChart(state.selectedCode);
  });
