  // ---------- 大盤底部訊號（判斷和歷史驗證在 market_bottom.py） ----------
  const BOTTOM_STAGES = {
    none: { chip: "不用找底", cls: "idle" },
    falling: { chip: "還在破底", cls: "short" },
    watch: { chip: "還沒有底部訊號", cls: "warn" },
    panic: { chip: "可能接近底部", cls: "warn" },
    signal: { chip: "底部訊號成立", cls: "long" },
    trend: { chip: "趨勢轉多", cls: "long" },
  };
  let bottomData = null;

  function bottomSteps(d, withDetail) {
    const ol = make("ol", "bottom-steps" + (withDetail ? " full" : ""));
    let blocked = false; // 第一個還沒成立的步驟就是現在卡住的地方
    for (const s of d.steps) {
      const now = !s.ok && !blocked && d.stage !== "none";
      if (now) blocked = true;
      const li = make("li", s.ok ? "ok" : now ? "now" : "");
      li.append(make("span", "dot", s.ok ? "✓" : ""), make("span", "name", s.name));
      if (withDetail) li.appendChild(make("span", "detail", s.detail));
      else li.title = s.detail;
      ol.appendChild(li);
    }
    return ol;
  }

  async function loadMarketBottom() {
    const box = $("#homeBottomBody");
    try {
      const d = await (await fetch("/api/market_bottom")).json();
      if (d.error) throw new Error(d.error);
      bottomData = d;
      const st = BOTTOM_STAGES[d.stage];
      box.innerHTML = "";
      const head = make("div", "bottom-head");
      head.append(make("span", `sig-chip big ${st.cls}`, st.chip), make("span", "muted", `離高點 ${fmtNum(d.drop_now, 1)}%`));
      box.append(head, bottomSteps(d, false));
      if (d.surge) {
        const line = make("p", "surge-line");
        line.append(make("b", d.surge.hit ? "hit" : null, "0050 低點爆量"), document.createTextNode(d.surge.short));
        box.appendChild(line);
      }
      const next = d.stage === "none" ? null : d.steps.find((s) => !s.ok);
      box.appendChild(make("p", "sig-note", next ? `卡在「${next.name}」：${next.detail}` : d.text));
      const btn = make("button", "ghost more", "看判斷依據和過去準不準 →");
      btn.type = "button";
      btn.addEventListener("click", openBottomModal);
      box.appendChild(btn);
    } catch (err) {
      if (!bottomData) box.textContent = "載入失敗，稍後會自動再試";
      console.error("loadMarketBottom failed", err);
    }
  }

  function openBottomModal() {
    openModal("大盤底部訊號", $("#bottomCard"), renderBottomModal);
  }
  $("#navBottomBtn").addEventListener("click", openBottomModal);

  let bottomChart = null, bottomRedraw = null;
  function drawBottomChart(el, d) {
    if (bottomChart) { bottomChart.remove(); bottomChart = null; }
    el.innerHTML = "";
    const chart = LightweightCharts.createChart(el, {
      width: el.clientWidth, height: el.clientHeight,
      layout: { background: { color: "transparent" }, textColor: cssVar("--text-muted"), panes: { separatorColor: cssVar("--gridline"), enableResize: false } },
      grid: { vertLines: { visible: false }, horzLines: { color: cssVar("--gridline") } },
      rightPriceScale: { borderColor: cssVar("--border") },
      timeScale: {
        borderColor: cssVar("--border"), fixLeftEdge: true, fixRightEdge: true,
        tickMarkFormatter: (t) => { const [, m, day] = t.split("-"); return `${Number(m)}/${Number(day)}`; },
      },
      handleScroll: false, handleScale: false,
    });
    bottomChart = chart;
    const day = (t) => sigDate(t).slice(0, 10);
    const line = (color, k, width) => {
      const s = chart.addSeries(LightweightCharts.LineSeries, { color, lineWidth: width, priceLineVisible: false, lastValueVisible: k === 1, crosshairMarkerVisible: k === 1, priceFormat: { type: "price", precision: 0, minMove: 1 } });
      s.setData(d.chart.map((r) => ({ time: day(r[0]), value: r[k] })));
      return s;
    };
    line(cssVar("--ma60"), 3, 1);
    line(cssVar("--ma20"), 2, 1);
    const price = line(cssVar("--series-1"), 1, 2);
    if (d.stage !== "none") {
      price.createPriceLine({ price: d.low, color: cssVar("--down"), lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dashed, title: "低點" });
    }
    const first = day(d.chart[0][0]);
    LightweightCharts.createSeriesMarkers(price, d.past.filter((x) => day(x.t) >= first).reverse().map((x) => ({
      time: day(x.t), position: "belowBar", shape: "arrowUp", color: x.broke ? cssVar("--text-muted") : cssVar("--up"),
      text: x.broke ? "訊號（後來失敗）" : "底部訊號",
    })));
    if (d.surge) {
      const money = chart.addSeries(LightweightCharts.HistogramSeries, {
        priceLineVisible: false, lastValueVisible: false, priceFormat: { type: "custom", minMove: 1, formatter: (v) => `${fmtNum(v, 0)}億` },
      }, 1);
      money.setData(d.surge.bars.map(([t, v, hit]) => ({ time: day(t), value: v, color: cssVar(hit ? "--surge" : "--baseline") })));
      chart.panes()[0].setStretchFactor(3);
      chart.panes()[1].setStretchFactor(1);
    }
    chart.timeScale().fitContent();
  }

  function renderBottomModal() {
    const box = $("#bottomBody"), d = bottomData;
    box.innerHTML = "";
    if (!d) { box.appendChild(make("div", "empty", "資料還在載入，請稍後再打開一次")); return; }
    const st = BOTTOM_STAGES[d.stage];
    const top = make("div", "sig-top");
    top.append(make("span", `sig-chip big ${st.cls}`, st.chip), make("p", "sig-summary", d.text));
    box.appendChild(top);
    const cols = make("div", "bottom-cols");
    const left = make("div");
    left.append(make("h4", null, "走到哪一步"), bottomSteps(d, true));
    if (d.surge) {
      const s = d.surge;
      const title = make("h4", "surge-title", "另一個訊號：0050 低點爆量");
      const [chip, cls] = d.stage === "none" ? ["用不到", "idle"] : s.fresh ? ["最近出現", "warn"] : s.hit ? ["這波出現過", ""] : ["還沒出現", ""];
      title.appendChild(make("span", `sig-chip ${cls}`, chip));
      left.append(title, make("p", "sig-note", s.text));
    }
    const right = make("div");
    right.appendChild(make("h4", null, `加權指數 ${fmtNum(d.close, 0)}（${sigTime(d.t, "1d")} 收盤，${signed(d.chg, 2)}）`));
    const chartEl = make("div", "bottom-chart" + (d.surge ? " with-bars" : ""));
    right.appendChild(chartEl);
    const legend = make("div", "bottom-legend");
    for (const [v, t, kind] of [["--series-1", "加權指數"], ["--ma20", "月線"], ["--ma60", "季線"],
      ...(d.surge ? [["--baseline", "0050 成交值", "bar"], ["--surge", "低點爆量", "bar"]] : [])]) {
      const i = make("span"), sw = make("i", kind);
      sw.style.background = `var(${v})`;
      i.append(sw, document.createTextNode(t));
      legend.appendChild(i);
    }
    right.appendChild(legend);
    cols.append(left, right);
    box.appendChild(cols);
    if (bottomRedraw) activeChartRedraws.delete(bottomRedraw);
    bottomRedraw = () => { if (chartEl.isConnected && chartEl.clientWidth) drawBottomChart(chartEl, d); };
    activeChartRedraws.add(bottomRedraw);
    requestAnimationFrame(bottomRedraw);

    if (d.evidence.length) {
      box.appendChild(make("h4", null, "籌碼面旁證（沒有回測過，只給參考）"));
      const grid = make("div", "sig-levels");
      for (const e of d.evidence) grid.appendChild(levelItem(e.label, e.value, e.note));
      box.appendChild(grid);
    }

    box.appendChild(make("h4", null, "「帶量反攻」這個底部訊號，過去準不準"));
    const t1 = make("table", "sig-stats");
    t1.innerHTML = "<thead><tr><th>期間</th><th>出現次數</th><th>後來又破底</th><th>20 天後平均</th><th>60 天後平均</th><th>60 天後上漲比例</th><th>平常的 60 天</th></tr></thead>";
    const b1 = make("tbody");
    for (const r of d.record) {
      const tr = make("tr");
      tr.append(make("td", null, r.era), make("td", null, String(r.n)), make("td", null, `${r.broke} 次`),
        make("td", directionClass(r.d20.avg), signed(r.d20.avg)), make("td", directionClass(r.d60.avg), signed(r.d60.avg)),
        make("td", null, `${r.d60.win}%`), make("td", null, `${signed(r.base60.avg)}、${r.base60.win}% 上漲`));
      b1.appendChild(tr);
    }
    t1.appendChild(b1);
    const w1 = make("div", "scroll-x");
    w1.appendChild(t1);
    const old = d.record[0], recent = d.record[1];
    box.append(w1, make("p", "sig-note",
      `2012 年以後，訊號出現後 60 天平均漲 ${fmtNum(recent.d60.avg, 1)}%，比平常的 ${fmtNum(recent.base60.avg, 1)}% 好；但 2003～2011 年${old.d60.avg > old.base60.avg ? "差距不大" : "沒有比平常好"}，`
      + `而且 ${old.n} 次裡有 ${old.broke} 次後來又破底（像 2008 年那種長空頭會一直失敗）。所以就算訊號成立也只適合分批試單，跌破低點就要停損。`));

    const det = make("details");
    det.appendChild(make("summary", null, "最近 12 次底部訊號"));
    const t2 = make("table", "sig-stats");
    t2.innerHTML = "<thead><tr><th>日期</th><th>加權指數</th><th>20 天後</th><th>60 天後</th><th>60 天內有沒有再破底</th></tr></thead>";
    const b2 = make("tbody");
    const cell = (v) => (v == null ? make("td", "muted", "還沒到") : make("td", directionClass(v), signed(v)));
    for (const x of d.past) {
      const tr = make("tr");
      tr.append(make("td", null, sigTime(x.t, "1d")), make("td", null, fmtNum(x.close, 0)), cell(x.d20), cell(x.d60),
        make("td", null, x.broke === true ? "有，訊號失敗" : x.broke === false ? "沒有" : "還沒到"));
      b2.appendChild(tr);
    }
    t2.appendChild(b2);
    const w2 = make("div", "scroll-x");
    w2.appendChild(t2);
    det.appendChild(w2);
    det.open = true;
    box.appendChild(det);
    if (d.surge_record) renderSurgeRecord(box, d.surge_record);
  }

  // 0050 低點爆量：有爆量和沒爆量的日子放在一起比
  function renderSurgeRecord(box, r) {
    const [hit, quiet] = r.rows;
    box.appendChild(make("h4", null, "「0050 低點爆量」過去準不準"));
    const t1 = make("table", "sig-stats");
    t1.innerHTML = "<thead><tr><th>大跌中的這些日子</th><th>次數</th><th>20 天後平均</th><th>60 天後平均</th><th>60 天後上漲比例</th><th>之後再跌超過 10%</th></tr></thead>";
    const b1 = make("tbody");
    for (const x of r.rows) {
      const tr = make("tr");
      tr.append(make("td", null, x.name), make("td", null, String(x.d60.n)));
      if (x.d60.n) {
        tr.append(make("td", directionClass(x.d20.avg), signed(x.d20.avg)), make("td", directionClass(x.d60.avg), signed(x.d60.avg)),
          make("td", null, `${x.d60.win}%`), make("td", null, `${x.deep} 次`));
      } else for (let i = 0; i < 4; i++) tr.appendChild(make("td", "muted", "—"));
      b1.appendChild(tr);
    }
    t1.appendChild(b1);
    const w1 = make("div", "scroll-x");
    w1.appendChild(t1);
    box.appendChild(w1);
    if (hit.d60.n && quiet.d60.n) {
      const { recent } = r;
      box.appendChild(make("p", "sig-note",
        `${r.since} 年以來，創新低又爆量之後 20 天平均 ${signed(hit.d20.avg)}，沒爆量的是 ${signed(quiet.d20.avg)}。`
        + (recent.hit.n && recent.quiet.n ? `不過 ${recent.from} 年以後 60 天的差距比較小（${signed(recent.hit.avg)} 比 ${signed(recent.quiet.avg)}），而且只有 ${recent.hit.n} 次，還不能當成定論。` : "")
        + `爆量也常常早到：${hit.d60.n} 次裡有 ${hit.deep} 次後來又再跌一成以上。過去的大底大約一半沒有爆量，所以沒爆量不代表不是底。`));
    }
    const det = make("details");
    det.appendChild(make("summary", null, `${r.since} 年以來每一次 0050 低點爆量`));
    const t2 = make("table", "sig-stats");
    t2.innerHTML = "<thead><tr><th>第一天</th><th>是平常的幾倍</th><th>加權指數</th><th>20 天後</th><th>60 天後</th><th>60 天內最多再跌</th></tr></thead>";
    const b2 = make("tbody");
    const cell = (v) => (v == null ? make("td", "muted", "還沒到") : make("td", directionClass(v), signed(v)));
    for (const x of r.past) {
      const tr = make("tr");
      tr.append(make("td", null, sigTime(x.t, "1d")), make("td", null, `${fmtNum(x.ratio, 1)} 倍`), make("td", null, fmtNum(x.close, 0)), cell(x.d20), cell(x.d60),
        make("td", null, x.worse == null ? "還沒到" : `${fmtNum(Math.abs(x.worse), 1)}%${x.done ? "" : "（還沒滿 60 天）"}`));
      b2.appendChild(tr);
    }
    t2.appendChild(b2);
    const w2 = make("div", "scroll-x");
    w2.appendChild(t2);
    det.append(w2, make("p", "sig-note", "連續幾天爆量，或 20 個交易日內又爆量，都算同一次，從第一天開始算。"));
    box.appendChild(det);
  }

