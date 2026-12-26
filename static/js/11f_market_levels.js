  // ---------- 大盤壓力支撐（價位怎麼算在 market_levels.py，跟大盤底部訊號一起更新） ----------
  const levelRange = (z) => `${fmtNum(z.low, 0)}～${fmtNum(z.high, 0)}`;

  // 首頁「大盤底部訊號」卡片上的兩個最近價位
  function levelsLine(L) {
    const box = make("button", "levels-line");
    box.type = "button";
    box.setAttribute("aria-label", "看大盤壓力支撐");
    for (const [name, z, cls] of [["壓力", L.resistance[0], "up"], ["支撐", L.support[0], "down"]]) {
      const cell = make("span");
      cell.append(make("small", null, `最近${name}`), make("b", null, z ? levelRange(z) : "—"),
        make("small", z ? cls : null, z ? `${signed(z.dist_pct, 1)}` : name === "壓力" ? "附近沒有" : "20% 內沒有"));
      box.appendChild(cell);
    }
    box.addEventListener("click", openLevelsModal);
    return box;
  }

  function openLevelsModal() {
    openModal("大盤壓力支撐", $("#levelsCard"), renderLevels);
  }
  $("#navLevelsBtn").addEventListener("click", openLevelsModal);

  let levelsChart = null, levelsRedraw = null;
  function drawLevelsChart(el, L) {
    if (levelsChart) { levelsChart.remove(); levelsChart = null; }
    el.innerHTML = "";
    const all = [...L.resistance, ...L.support].map((z) => z.mid);
    const chart = levelsChart = LightweightCharts.createChart(el, {
      width: el.clientWidth, height: el.clientHeight,
      layout: { background: { color: "transparent" }, textColor: cssVar("--text-muted") },
      grid: { vertLines: { visible: false }, horzLines: { visible: false } },
      rightPriceScale: { borderColor: cssVar("--border") },
      timeScale: { borderColor: cssVar("--border"), tickMarkFormatter: (t) => scanDay(typeof t === "string" ? t : `${t.year}-${String(t.month).padStart(2, "0")}-${String(t.day).padStart(2, "0")}`) },
      handleScroll: false, handleScale: false,
    });
    const s = chart.addSeries(LightweightCharts.CandlestickSeries, {
      upColor: cssVar("--up"), downColor: cssVar("--down"), borderVisible: false, wickUpColor: cssVar("--up"), wickDownColor: cssVar("--down"),
      priceLineVisible: false, priceFormat: { type: "price", precision: 0, minMove: 1 },
      autoscaleInfoProvider: (base) => { // 價位線也要在畫面裡
        const r = base();
        if (r) r.priceRange = { minValue: Math.min(r.priceRange.minValue, ...all), maxValue: Math.max(r.priceRange.maxValue, ...all) };
        return r;
      },
    });
    const bars = L.bars.slice(el.clientWidth < 520 ? -50 : 0); // 手機只畫最近 50 天，才看得清楚
    s.setData(bars.map(([t, o, h, l, c]) => ({ time: sigDate(t).slice(0, 10), open: o, high: h, low: l, close: c })));
    for (const [name, rows, color] of [["壓力", L.resistance, "--up"], ["支撐", L.support, "--down"]]) {
      rows.forEach((z, i) => s.createPriceLine({ price: z.mid, color: cssVar(color), lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dashed, title: `${name} ${i + 1}` }));
    }
    chart.timeScale().setVisibleLogicalRange({ from: 0, to: bars.length * (1 + 70 / Math.max(200, el.clientWidth - 130)) }); // 右邊留空，價位名稱才不會蓋到最近幾天
  }

  function renderLevels() {
    const box = $("#levelsBody"), L = bottomData?.levels;
    box.innerHTML = "";
    if (!L) { box.appendChild(make("div", "empty", "資料還在載入，請稍後再打開一次")); return; }
    const up = L.resistance[0], down = L.support[0], lead = make("p", "sig-summary");
    const say = (text, bold) => lead.appendChild(bold ? make("b", null, text) : document.createTextNode(text));
    say(`加權指數 ${fmtNum(L.price, 0)}（${scanDay(L.date)} 收盤）。`);
    if (up) { say("往上先看 "); say(levelRange(up), true); say(`，再漲 ${fmtNum(up.dist_pct, 1)}% 會碰到。`); } else say("上面 20% 內沒有明顯的關卡。");
    if (down) { say("往下先看 "); say(levelRange(down), true); say(`，再跌 ${fmtNum(-down.dist_pct, 1)}% 會碰到。`); } else say("下面 20% 內沒有明顯的關卡。");
    if (bottomData.stage !== "none") say(`跌破 ${fmtNum(L.low60, 0)} 就是又創新低，代表這波止跌失敗。`);
    const chartEl = make("div", "levels-chart");
    box.append(lead, chartEl);

    const table = make("table", "sig-stats levels-table"), tb = make("tbody");
    table.innerHTML = "<thead><tr><th></th><th>價位</th><th>離現在</th><th>一個月內碰到的機會</th><th>為什麼看這裡</th></tr></thead>";
    const row = (name, z, cls) => {
      const tr = make("tr"), why = make("td", "why");
      why.appendChild(make("span", null, z.reasons.join("、")));
      if (z.nearby.length) why.appendChild(make("span", "muted", `；旁邊還有 ${z.nearby.join("、")}`));
      tr.append(make("td", cls, name), make("td", "num", levelRange(z)), make("td", cls, signed(z.dist_pct, 1)), make("td", "touch", z.touch == null ? "—" : `${z.touch}%`), why);
      tb.appendChild(tr);
    };
    [...L.resistance].map((z, i) => [z, i]).reverse().forEach(([z, i]) => row(`壓力 ${i + 1}`, z, "up"));
    const now = make("tr", "now");
    now.append(make("td", null, "現在"), make("td", "num", fmtNum(L.price, 0)), make("td", null, "—"), make("td", null, "—"),
      make("td", "why", `最近 20 天，平均一天上下 ${fmtNum(L.atr, 0)} 點`));
    tb.appendChild(now);
    L.support.forEach((z, i) => row(`支撐 ${i + 1}`, z, "down"));
    table.appendChild(tb);
    const wrap = make("div", "scroll-x");
    wrap.appendChild(table);
    const [r, rr] = L.hold_resistance, [s, sr] = L.hold_support;
    box.append(wrap, make("p", "scan-warn", `這些是很多人在看的位置，不是一定擋得住。拿 2020 年以後的資料測，碰到支撐後守住的比例是 ${s}%，隨便畫一條線是 ${sr}%；壓力是 ${r}%，隨便畫是 ${rr}%。所以不要因為「到支撐了」就買，拿來設停損、分批的位置比較合適。`),
      make("p", "sig-note muted", "把月線、季線、半年線、年線、前高前低、跳空缺口、斐波那契、布林通道、成交密集區和整數關卡疊在一起，幾種落在同一區就合併，上下各列最近的 2～3 個。碰到的機會是 2003 年以來，股市離某個價位一樣遠的時候（用每天的平均波動換算），之後 20 個交易日內碰到的比例。"));

    if (levelsRedraw) activeChartRedraws.delete(levelsRedraw);
    levelsRedraw = () => { if (chartEl.isConnected && chartEl.clientWidth) drawLevelsChart(chartEl, L); };
    activeChartRedraws.add(levelsRedraw);
    requestAnimationFrame(levelsRedraw);
  }
