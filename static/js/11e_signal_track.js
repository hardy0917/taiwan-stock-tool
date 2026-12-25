  // ---------- 名單的過去成績（後端在 signal_track.py，畫在「今日進場訊號」視窗的第二個分頁） ----------
  const TRACK_VERDICTS = {
    few: { text: "筆數還太少", cls: "idle" },
    beat: { text: "明顯贏過隨便買", cls: "long" },
    maybe: { text: "小贏，可能是運氣", cls: "warn" },
    lose: { text: "沒有贏過隨便買", cls: "warn" },
  };
  const TRACK_PAGE = 40;
  let trackData = null, trackGroup = null, trackFilter = "all", trackShown = TRACK_PAGE, trackChart = null, trackRedraw = null;

  function segButtons(items, current, onPick, label) {
    const seg = make("div", "seg");
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-label", label);
    for (const [id, text] of items) {
      const b = make("button", id === current ? "active" : "", text);
      b.type = "button";
      b.setAttribute("aria-pressed", String(id === current));
      b.addEventListener("click", () => { if (id !== current) onPick(id); });
      seg.appendChild(b);
    }
    return seg;
  }

  // 「最近這套規則準不準」：正式追蹤累積夠了就用正式的，不然先用回頭補算的
  function recentRecord(track, ruleName) {
    const live = track?.live?.rules.find((r) => r.name === ruleName), past = track?.past?.rules.find((r) => r.name === ruleName);
    if (live && live.n >= 30) return { ...live, label: `${scanDay(track.live.from)} 開始追蹤以來` };
    return past && past.n >= 30 ? { ...past, label: `最近 ${track.past.days} 個交易日（回頭補算）` } : null;
  }

  async function openTrackTab(box) {
    if (!trackData) box.appendChild(make("div", "empty", "載入中…"));
    try {
      trackData = await (await fetch("/api/signal_track")).json();
    } catch (err) {
      console.error("signal_track failed", err);
      if (!trackData) trackData = { error: "讀取失敗，請稍後再打開一次" };
    }
    if (box.isConnected) renderTrack(box);
  }

  function renderTrack(box) {
    const d = trackData;
    box.innerHTML = "";
    if (!d.groups) {
      box.appendChild(make("div", "empty", d.error ? `還算不出成績，稍後會自動再試（${d.error}）` : d.message || "正在準備，第一次要往回補 60 天的名單，大約 1 分鐘"));
      return;
    }
    const { live, past } = d.groups;
    if (!trackGroup) trackGroup = live.summary.n || !past.summary.n ? "live" : "past";
    const g = d.groups[trackGroup], s = g.summary, redraw = () => { trackShown = TRACK_PAGE; renderTrack(box); };
    if (past.summary.n) {
      box.appendChild(segButtons([["live", `${scanDay(d.start)} 起追蹤`], ["past", "之前 60 天（補算）"]], trackGroup, (id) => { trackGroup = id; redraw(); }, "看哪一段的成績"));
    }
    if (trackGroup === "past") {
      box.appendChild(make("p", "sig-note", "這段是用現在的資料回頭補算的，規則也是看過這段行情才定的，所以只能參考，不能當證明。"));
    }
    if (!s.n) {
      box.appendChild(make("div", "empty", `${scanDay(d.start)} 開始記名單，目前記了 ${g.days} 天${s.wait ? `，有 ${s.wait} 檔等下一個交易日開盤進場` : "，還沒有股票進場"}。`));
      box.appendChild(make("p", "sig-note muted", "之後每天收盤會自動記下新名單、更新賺賠。網站沒開的日子，下次打開會補記。"));
      return;
    }

    const v = TRACK_VERDICTS[s.verdict], top = make("div", "sig-top track-top");
    top.append(make("span", `sig-chip big ${v.cls}`, v.text),
      make("p", "sig-summary", `${scanDay(g.from)}～${scanDay(g.to)} 的名單，照規則買賣 ${fmtNum(s.n, 0)} 筆，平均每筆 ${signed(s.avg, 1)}。同一天隨便買一檔、抱一樣久是 ${signed(s.base, 1)}。`));
    box.appendChild(top);
    const tiles = make("div", "sig-levels"), gap = Math.round((s.avg - s.base) * 100) / 100;
    tiles.append(
      levelItem("比隨便買", `${gap >= 0 ? "多" : "少"} ${fmtNum(Math.abs(gap), 1)}%`, "平均每筆的差距", directionClass(gap)),
      levelItem("已經出場", `${fmtNum(s.done, 0)} 筆`, s.done ? `${s.win}% 賺錢，平均 ${signed(s.avg_done, 1)}` : "還沒有"),
      levelItem("還在進行", `${fmtNum(s.open, 0)} 筆`, s.open ? `用最新收盤算，平均 ${signed(s.avg_open, 1)}` : "沒有"));
    if (s.nofill) tiles.appendChild(levelItem("買不到", `${fmtNum(s.nofill, 0)} 筆`, "隔天整天鎖漲停，不算成績"));
    box.appendChild(tiles);

    if (g.curve.length > 1) {
      box.appendChild(make("h4", null, "每一檔都買 1 萬元，累計賺賠（已扣成本）"));
      const plot = make("div", "track-plot"), chartEl = make("div", "track-chart"), tip = make("div", "rot-tip");
      plot.append(chartEl, tip);
      const legend = make("div", "bottom-legend");
      for (const [c, t] of [["--series-1", "照名單買"], ["--text-muted", "同期隨便買"]]) {
        const i = make("span"), sw = make("i");
        sw.style.background = `var(${c})`;
        i.append(sw, document.createTextNode(t));
        legend.appendChild(i);
      }
      box.append(plot, legend);
      if (trackRedraw) activeChartRedraws.delete(trackRedraw);
      trackRedraw = () => { if (chartEl.isConnected && chartEl.clientWidth) drawTrackChart(chartEl, tip, g.curve); };
      activeChartRedraws.add(trackRedraw);
      requestAnimationFrame(trackRedraw);
    }

    box.append(make("h4", null, "分規則看"), trackRules(g.rules, d.rules));
    const split = g.rules.find((r) => r.split);
    if (split) {
      const unknown = split.n - split.split.reduce((a, x) => a + x.n, 0);
      box.appendChild(make("p", "sig-note", "「0050 條件」是訊號那天在 0050 低點爆量後 20 個交易日內。這裡只是把成績分開算，名單沒有用它篩選。"
        + (unknown ? `有 ${fmtNum(unknown, 0)} 筆還沒有 0050 資料，稍後會補上。` : "")));
    }
    box.appendChild(make("h4", null, "每一筆"));
    const isOpen = (p) => p.state === "open" || p.state === "wait";
    const list = g.picks.filter((p) => trackFilter === "all" || (trackFilter === "open") === isOpen(p));
    box.appendChild(segButtons([["all", "全部"], ["open", "進行中"], ["done", "已結束"]], trackFilter, (id) => { trackFilter = id; redraw(); }, "篩選每一筆"));
    box.appendChild(list.length ? trackTable(list.slice(0, trackShown)) : make("p", "sig-note", "沒有符合的。"));
    if (list.length > trackShown) {
      const more = make("button", "ghost more", `再看 ${Math.min(TRACK_PAGE, list.length - trackShown)} 筆（共 ${fmtNum(list.length, 0)} 筆）`);
      more.type = "button";
      more.addEventListener("click", () => { trackShown += TRACK_PAGE; const y = modalBody.scrollTop; renderTrack(box); modalBody.scrollTop = y; });
      box.appendChild(more);
    }
    box.appendChild(make("p", "sig-note muted",
      "算法：名單出來的隔天開盤買進，照當時的規則停損或停利，扣掉來回手續費和稅 0.585%；還沒出場的用最新收盤算。「同期隨便買」是同一天開盤，把掃描範圍內的股票每檔買一樣多，抱到同一天。"
      + "名單記下來就不會再改。" + (d.failed ? `有 ${d.failed} 檔這次抓不到股價，稍後會自動再試。` : "") + (d.skipped ? `有 ${d.skipped} 檔查不到歷史股價（可能已下市），沒有算進來。` : "")));
  }

  function drawTrackChart(el, tip, rows) {
    if (trackChart) { trackChart.remove(); trackChart = null; }
    el.innerHTML = "";
    const wan = (x) => { const w = Math.round(x / 1000) / 10; return `${w > 0 ? "+" : ""}${fmtNum(w, 1)} 萬`; };
    const chart = LightweightCharts.createChart(el, {
      width: el.clientWidth, height: 220,
      layout: { background: { color: "transparent" }, textColor: cssVar("--text-muted") },
      grid: { vertLines: { visible: false }, horzLines: { color: cssVar("--gridline") } },
      rightPriceScale: { borderColor: cssVar("--border") },
      localization: { priceFormatter: wan },
      timeScale: { borderColor: cssVar("--border"), fixLeftEdge: true, fixRightEdge: true, tickMarkFormatter: (t) => scanDay(typeof t === "string" ? t : `${t.year}-${String(t.month).padStart(2, "0")}-${String(t.day).padStart(2, "0")}`) },
      crosshair: { horzLine: { visible: false, labelVisible: false }, vertLine: { labelVisible: false } },
      handleScroll: false, handleScale: false,
    });
    trackChart = chart;
    const line = (color, k) => {
      const s = chart.addSeries(LightweightCharts.LineSeries, { color, lineWidth: 2, priceLineVisible: false });
      s.setData(rows.map((r) => ({ time: r[0], value: r[k] })));
      return s;
    };
    line(cssVar("--text-muted"), 2);
    line(cssVar("--series-1"), 1).createPriceLine({ price: 0, color: cssVar("--text-muted"), lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dashed, axisLabelVisible: false });
    chart.timeScale().fitContent();
    chart.subscribeCrosshairMove((p) => {
      const r = p.point && p.logical != null ? rows[Math.max(0, Math.min(rows.length - 1, Math.round(p.logical)))] : null;
      tip.style.display = r ? "block" : "none";
      if (!r) return;
      tip.innerHTML = "";
      tip.appendChild(make("div", "t", `${scanDay(r[0])}，買過 ${fmtNum(r[3], 0)} 檔`));
      for (const [k, x] of [["照名單買", r[1]], ["同期隨便買", r[2]]]) {
        const row = make("div", "r");
        row.append(make("span", "k", k), make("span", null, wan(x)));
        tip.appendChild(row);
      }
      tip.style.left = `${Math.max(0, Math.min(p.point.x + 14, el.clientWidth - tip.offsetWidth - 70))}px`;
      tip.style.top = "8px";
    });
  }

  function trackRules(rules, tested) {
    const wrap = make("div", "scroll-x"), table = make("table", "sig-stats"), tb = make("tbody");
    table.innerHTML = "<thead><tr><th>規則</th><th>筆數</th><th>已出場</th><th>出場後賺錢比例</th><th>平均每筆</th><th>同期隨便買</th><th>回測平均</th></tr></thead>";
    const lines = rules.flatMap((r) => {
      const t = Object.values(tested || {}).find((x) => x.name === r.name);
      return [{ ...r, old: t?.b }, ...(r.split || []).map((x) => ({ ...x, sub: true, name: x.e50 ? "符合 0050 條件" : "不符合 0050 條件", old: t?.e50?.[x.e50 ? "yes" : "no"].b }))];
    });
    for (const r of lines) {
      const tr = make("tr", r.sub ? "sub" : ""), { old } = r;
      tr.append(make("td", null, r.name), make("td", null, fmtNum(r.n, 0)), make("td", null, fmtNum(r.done, 0)), make("td", null, r.win == null ? "—" : `${r.win}%`),
        make("td", directionClass(r.avg), r.avg == null ? "—" : signed(r.avg, 1)), make("td", directionClass(r.base), r.base == null ? "—" : signed(r.base, 1)),
        make("td", directionClass(old?.avg), old ? signed(old.avg, 1) : "—"));
      tb.appendChild(tr);
    }
    table.appendChild(tb);
    wrap.appendChild(table);
    return wrap;
  }

  function trackTable(rows) {
    const wrap = make("div", "scroll-x"), table = make("table", "sig-stats scan-table"), tb = make("tbody");
    table.innerHTML = "<thead><tr><th>股票</th><th>規則</th><th>名單日期</th><th>進場價</th><th>現價／出場價</th><th>抱幾天</th><th>損益（扣成本）</th><th>同期隨便買</th><th>結果</th></tr></thead>";
    const pct = (x) => make("td", directionClass(x), x == null ? "—" : signed(x, 1));
    for (const p of rows) {
      const tr = make("tr"), name = make("td"), open = make("button", "scan-open");
      open.type = "button";
      open.append(make("b", null, p.name), make("span", "muted", p.code));
      open.addEventListener("click", (e) => { e.stopPropagation(); selectStock(p.code, p.name, true); });
      name.appendChild(open);
      e50Tag(name, p.e50);
      if (p.late) name.appendChild(tagChip("補記", "那天網站沒開，隔天開盤後才補上的"));
      const result = { wait: "等開盤進場", nofill: "鎖漲停買不到", open: p.why ? "明天開盤出場" : "進行中" }[p.state] || `${scanDay(p.exit_date)} ${p.why}`;
      tr.append(name, make("td", null, p.rule), make("td", null, scanDay(p.date)), make("td", null, p.entry == null ? "—" : fmtNum(p.entry)),
        make("td", null, p.price == null ? "—" : fmtNum(p.price)), make("td", null, p.bars == null ? "—" : String(p.bars)), pct(p.pct), pct(p.base), make("td", null, result));
      tr.addEventListener("click", () => selectStock(p.code, p.name, true));
      tb.appendChild(tr);
    }
    table.appendChild(tb);
    wrap.appendChild(table);
    return wrap;
  }

