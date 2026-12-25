  // ---------- chart（改用 TradingView lightweight-charts 畫圖，見 index.html 的 CDN script） ----------
  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function hexAlpha(hex, alphaHex) {
    // 把 #rrggbb 轉成 #rrggbbaa，用來畫半透明的成交量柱；cssVar 讀不到值時直接退回原字串
    if (!/^#[0-9a-fA-F]{6}$/.test(hex)) return hex;
    return hex + alphaHex;
  }

  // 走勢圖同時間只會顯示一張（日K／指數／分時三選一），用同一個 chart 實例、
  // 每次切換資料就整個銷毀重建——比起精細更新每個 series，重建邏輯簡單很多、
  // 也不容易留下舊狀態（例如切換布林通道開關、切換不同根K棒週期）。
  let priceChart = null;
  let priceChartRedraw = null; // 記住「用目前資料重畫一次」的函式，深色/淺色切換時呼叫
  let priceChartPoints = [];   // 目前這張圖完整抓回來的資料（不是只有目前可視區間），
                                // 月/年按鈕靠這個算出要跳到哪個可視範圍，不用重新打API
  let priceChartCandles = null;    // K線 series，費波納契線掛在它上面
  let priceChartFibLines = [];
  let priceChartBollSeries = null; // {upper, lower}，布林開關用 visible 切換，不用整張重建

  function destroyPriceChart() {
    if (priceChartRedraw) { activeChartRedraws.delete(priceChartRedraw); priceChartRedraw = null; }
    if (priceChart) { priceChart.remove(); priceChart = null; }
    priceChartPoints = [];
    priceChartBollSeries = null;
    priceChartCandles = null;
    priceChartFibLines = [];
  }

  // 月／年按鈕（或滑鼠滾輪的粗粒度切換）只是把「可視範圍」移到 priceChartPoints
  // 這份已經整批載入的資料裡的某一段，純前端操作、不用重新打API；自由縮放/平移
  // 則是 lightweight-charts 原生的滾輪+拖曳手勢，在同一批資料上隨意探索，
  // 不受這幾個按鈕框住的區間限制——這就是Yahoo股市那種「一次載入、區間內自由
  // 滑動縮放」的體驗。
  function applyVisibleMonths(months) {
    if (!priceChart || !priceChartPoints.length) return;
    const displayCount = months * TRADING_DAYS_PER_MONTH;
    const toIdx = priceChartPoints.length - 1;
    const fromIdx = Math.max(0, toIdx - displayCount + 1);
    const fromPoint = priceChartPoints[fromIdx];
    const toPoint = priceChartPoints[toIdx];
    priceChart.timeScale().setVisibleRange({
      from: toBusinessDay(fromPoint.date),
      to: toBusinessDay(toPoint.date),
    });

    // 「區間」統計只看目前這個可視範圍的漲跌幅，不是整批抓回來的全部歷史報酬
    const pct = fromPoint.close ? ((toPoint.close - fromPoint.close) / fromPoint.close) * 100 : 0;
    chartMeta.innerHTML = "";
    if (state.selectedIsIndex) {
      const dateStr = toPoint.date.toLocaleDateString("zh-TW", { year: "numeric", month: "2-digit", day: "2-digit" });
      chartMeta.appendChild(document.createTextNode(`最後收盤日 ${dateStr}：${fmtNum(toPoint.close)}　`));
    }
    const span = document.createElement("span");
    span.className = directionClass(pct);
    span.textContent = `區間 ${directionArrow(pct)} ${fmtNum(Math.abs(pct))}%`;
    chartMeta.appendChild(span);
  }

  function parseHistoryRows(rows) {
    // TWSE STOCK_DAY row: [日期(民國), 成交股數, 成交金額, 開盤, 最高, 最低, 收盤, 漲跌價差, 成交筆數, 註記]
    return rows.map((r) => {
      const [rocDate, volume, , open, high, low, close] = r;
      const [y, m, d] = rocDate.split("/").map(Number);
      const date = new Date(y + 1911, m - 1, d);
      const num = (v) => parseFloat(String(v).replace(/,/g, ""));
      return {
        date,
        open: num(open),
        high: num(high),
        low: num(low),
        close: num(close),
        volume: num(volume),
      };
    }).filter((p) => !Number.isNaN(p.close) && !Number.isNaN(p.open));
  }

  function withMovingAverages(points) {
    const closes = points.map((p) => p.close);
    const maAt = (i, period) => {
      if (i < period - 1) return null;
      let sum = 0;
      for (let k = i - period + 1; k <= i; k++) sum += closes[k];
      return sum / period;
    };
    const BOLL_PERIOD = 20, BOLL_K = 2;
    const bollAt = (i) => {
      if (i < BOLL_PERIOD - 1) return { upper: null, lower: null };
      const slice = closes.slice(i - BOLL_PERIOD + 1, i + 1);
      const mean = slice.reduce((a, b) => a + b, 0) / BOLL_PERIOD;
      const variance = slice.reduce((a, b) => a + (b - mean) ** 2, 0) / BOLL_PERIOD;
      const sd = Math.sqrt(variance);
      return { upper: mean + BOLL_K * sd, lower: mean - BOLL_K * sd };
    };
    return points.map((p, i) => {
      const boll = bollAt(i);
      return {
        ...p,
        ma5: maAt(i, 5),
        ma20: maAt(i, 20),
        ma60: maAt(i, 60),
        bollUpper: boll.upper,
        bollLower: boll.lower,
      };
    });
  }

  const SERIES = [
    { key: "ma5", label: "週線（5日均線）", cssVar: "--ma5" },
    { key: "ma20", label: "月線（20日均線）", cssVar: "--ma20" },
    { key: "ma60", label: "季線（60日均線）", cssVar: "--ma60" },
  ];

  // 60分K、5分K 的均線是「幾根K棒」的平均，不能叫週線、月線
  const maLabel = (s) => (state.viewMode in TF_VISIBLE_BARS ? `${s.key.slice(2)} 根均線` : s.label);

  // ---------- 費波納契回檔線 ----------
  // 用目前選的區間（1月／3月…）裡的最高點和最低點當一個波段：低點在前算上漲波段（量回檔），
  // 高點在前算下跌波段（量反彈）。全市場回測的結果是這些價位並不比旁邊的普通價位特別
  // （見 radar/quant.py 的 fib_test 和「量化評估」），所以只當看圖的刻度，不拿來算分數。
  const FIB_LEVELS = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];

  function computeFib(points, months) {
    const seg = points.slice(-Math.max(20, months * TRADING_DAYS_PER_MONTH));
    if (seg.length < 5) return null;
    let hi = 0, lo = 0;
    seg.forEach((p, i) => { if (p.high >= seg[hi].high) hi = i; if (p.low <= seg[lo].low) lo = i; });
    const high = seg[hi].high, low = seg[lo].low;
    if (!(high > low) || hi === lo) return null;
    const up = hi > lo;
    return {
      up, high, low, highDate: seg[hi].date, lowDate: seg[lo].date,
      levels: FIB_LEVELS.map((r) => ({ r, price: up ? high - (high - low) * r : low + (high - low) * r })),
    };
  }

  // 日K 的時間用日期字串；60分K、5分K 每根K棒自己帶 time（把台灣時間直接當成 UTC 的秒數，
  // 原因見 renderIntradayChart 裡的說明）
  const pointTime = (p) => p.time ?? toBusinessDay(p.date);
  const TF_VISIBLE_BARS = { "60m": 130, "5m": 116 }; // 打開時先看最近幾根：約 5 週、2 天

  function applyDefaultRange() {
    if (!priceChart || !priceChartPoints.length) return;
    const show = TF_VISIBLE_BARS[state.viewMode];
    if (!show) { applyVisibleMonths(state.months); return; }
    const n = priceChartPoints.length;
    priceChart.timeScale().setVisibleLogicalRange({ from: Math.max(0, n - show), to: n - 1 });
  }

  function drawFib() {
    if (!priceChartCandles) return;
    for (const line of priceChartFibLines) priceChartCandles.removePriceLine(line);
    priceChartFibLines = [];
    const fib = state.showFib && state.viewMode === "daily" ? computeFib(priceChartPoints, state.months) : null;
    if (!fib) return;
    for (const { r, price } of fib.levels) {
      priceChartFibLines.push(priceChartCandles.createPriceLine({
        price, color: cssVar("--fib"), lineWidth: 1, axisLabelVisible: true, title: `${(r * 100).toFixed(1)}`,
        axisLabelColor: cssVar("--chip-bg"), axisLabelTextColor: cssVar("--text-secondary"), // 標籤用淡色，不要蓋過K棒
        lineStyle: r === 0 || r === 1 ? LightweightCharts.LineStyle.Solid : LightweightCharts.LineStyle.Dotted,
      }));
    }
  }

  function renderChartLegend() {
    const legend = $("#chartLegend");
    legend.innerHTML = "";

    const candleUp = document.createElement("div");
    candleUp.className = "item";
    const swUp = document.createElement("span");
    swUp.className = "swatch block";
    swUp.style.background = "var(--up)";
    candleUp.append(swUp, document.createTextNode("上漲"));
    legend.appendChild(candleUp);

    const candleDown = document.createElement("div");
    candleDown.className = "item";
    const swDown = document.createElement("span");
    swDown.className = "swatch block";
    swDown.style.background = "var(--down)";
    candleDown.append(swDown, document.createTextNode("下跌"));
    legend.appendChild(candleDown);

    for (const s of SERIES) {
      const item = document.createElement("div");
      item.className = "item";
      const sw = document.createElement("span");
      sw.className = "swatch";
      sw.style.background = `var(${s.cssVar})`;
      const label = document.createElement("span");
      label.textContent = maLabel(s);
      item.append(sw, label);
      legend.appendChild(item);
    }

    if (state.showBollinger) {
      const item = document.createElement("div");
      item.className = "item";
      const sw = document.createElement("span");
      sw.className = "swatch";
      sw.style.background = "var(--text-muted)";
      sw.style.opacity = "0.85";
      const label = document.createElement("span");
      label.textContent = "布林通道（20,2）";
      item.append(sw, label);
      legend.appendChild(item);
    }

    if (state.showFib && state.viewMode === "daily") {
      const fib = computeFib(priceChartPoints, state.months);
      const md = (d) => `${d.getMonth() + 1}/${d.getDate()}`;
      const item = document.createElement("div");
      item.className = "item";
      const sw = document.createElement("span");
      sw.className = "swatch";
      sw.style.background = "var(--fib)";
      const label = document.createElement("span");
      label.textContent = !fib ? "費波納契：這個區間畫不出波段"
        : fib.up ? `費波納契回檔（${md(fib.lowDate)} 低 ${fmtNum(fib.low)} → ${md(fib.highDate)} 高 ${fmtNum(fib.high)}）`
        : `費波納契反彈（${md(fib.highDate)} 高 ${fmtNum(fib.high)} → ${md(fib.lowDate)} 低 ${fmtNum(fib.low)}）`;
      item.append(sw, label);
      legend.appendChild(item);
    }
  }

  function toBusinessDay(d) {
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }

  function drawChart(points) {
    destroyPriceChart();
    const container = $("#chart");
    container.innerHTML = "";
    if (!points.length) {
      chartMeta.textContent = "查無歷史資料";
      return;
    }

    const chart = LightweightCharts.createChart(container, {
      width: container.clientWidth,
      height: 340,
      layout: { background: { color: "transparent" }, textColor: cssVar("--text-muted") },
      grid: {
        vertLines: { color: cssVar("--gridline") },
        horzLines: { color: cssVar("--gridline") },
      },
      rightPriceScale: { borderColor: cssVar("--border") },
      timeScale: {
        borderColor: cssVar("--border"),
        timeVisible: points[0].time != null, secondsVisible: false,
        fixLeftEdge: true, fixRightEdge: true, // 滑到資料最左/最右就不能再滑出空白區域
        tickMarkFormatter: (time, type) => {
          if (typeof time === "number") { // 分鐘K：換日的刻度寫日期，其他寫時間
            const iso = new Date(time * 1000).toISOString();
            return type <= 2 ? `${Number(iso.slice(5, 7))}/${Number(iso.slice(8, 10))}` : iso.slice(11, 16);
          }
          const [, m, d] = time.split("-");
          return `${parseInt(m, 10)}/${parseInt(d, 10)}`;
        },
      },
      crosshair: { mode: LightweightCharts.CrosshairMode.Magnet },
    });
    priceChart = chart;
    priceChartPoints = points;
    chart.priceScale("right").applyOptions({ scaleMargins: { top: 0.08, bottom: 0.28 } });

    const candleSeries = chart.addSeries(LightweightCharts.CandlestickSeries, {
      upColor: cssVar("--up"), downColor: cssVar("--down"), borderVisible: false,
      wickUpColor: cssVar("--up"), wickDownColor: cssVar("--down"),
    });
    candleSeries.setData(points.map((p) => ({
      time: pointTime(p), open: p.open, high: p.high, low: p.low, close: p.close,
    })));
    priceChartCandles = candleSeries;
    drawFib();

    const volumeSeries = chart.addSeries(LightweightCharts.HistogramSeries, {
      priceScaleId: "", priceFormat: { type: "volume" },
    });
    volumeSeries.priceScale().applyOptions({ scaleMargins: { top: 0.78, bottom: 0 } });
    volumeSeries.setData(points.filter((p) => p.volume).map((p) => ({
      time: pointTime(p), value: p.volume,
      color: hexAlpha(p.close >= p.open ? cssVar("--up") : cssVar("--down"), "66"),
    })));

    const maSeriesMap = {};
    const lineColors = { ma5: cssVar("--ma5"), ma20: cssVar("--ma20"), ma60: cssVar("--ma60") };
    for (const s of SERIES) {
      const line = chart.addSeries(LightweightCharts.LineSeries, {
        color: lineColors[s.key], lineWidth: 2, priceLineVisible: false, lastValueVisible: false,
      });
      line.setData(points.filter((p) => p[s.key] != null).map((p) => ({ time: pointTime(p), value: p[s.key] })));
      maSeriesMap[s.key] = line;
    }

    // 布林通道一律先畫好，用 visible 開關切換顯示——跟勾選框連動時不用整張圖重建，
    // 才不會把使用者剛滾輪縮放/拖曳平移到的位置弄丟
    const bollOpts = {
      color: hexAlpha(cssVar("--text-muted"), "cc"), lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dashed, priceLineVisible: false, lastValueVisible: false,
      visible: state.showBollinger,
    };
    const bollUpperSeries = chart.addSeries(LightweightCharts.LineSeries, bollOpts);
    const bollLowerSeries = chart.addSeries(LightweightCharts.LineSeries, { ...bollOpts });
    bollUpperSeries.setData(points.filter((p) => p.bollUpper != null).map((p) => ({ time: pointTime(p), value: p.bollUpper })));
    bollLowerSeries.setData(points.filter((p) => p.bollLower != null).map((p) => ({ time: pointTime(p), value: p.bollLower })));
    priceChartBollSeries = { upper: bollUpperSeries, lower: bollLowerSeries };

    // 資料一次整批抓回來、整批畫上去（不是只畫使用者目前選的區間），接著只把「可視範圍」
    // 設到目前選取的區間——滾輪縮放、拖曳平移都在同一批已經畫好的資料上動作，
    // 不用重新要求伺服器，跟月/年按鈕一樣可以直接跳到對應範圍，是Yahoo股市那種
    // 「一次載入、區間內自由滑動縮放」的體驗。
    applyDefaultRange();
    drawSignalMarks();

    const pointByTime = new Map(points.map((p) => [pointTime(p), p]));
    chart.subscribeCrosshairMove((param) => {
      if (!param.time || !param.point) { tooltip.style.display = "none"; return; }
      const p = pointByTime.get(param.time);
      if (!p) { tooltip.style.display = "none"; return; }

      tooltip.style.display = "block";
      tooltip.innerHTML = "";
      const dEl = document.createElement("div");
      dEl.className = "t-date";
      dEl.textContent = p.time != null ? new Date(p.time * 1000).toISOString().slice(0, 16).replace("T", " ")
        : p.date.toLocaleDateString("zh-TW", { year: "numeric", month: "2-digit", day: "2-digit" });
      tooltip.appendChild(dEl);

      const ohlcRow = document.createElement("div");
      ohlcRow.className = "t-row";
      ohlcRow.style.gap = "10px";
      const dir = p.close > p.open ? 1 : p.close < p.open ? -1 : 0;
      const ohlcEl = document.createElement("span");
      ohlcEl.className = directionClass(dir);
      ohlcEl.textContent = `開${fmtNum(p.open)} 高${fmtNum(p.high)} 低${fmtNum(p.low)} 收${fmtNum(p.close)}`;
      ohlcRow.appendChild(ohlcEl);
      tooltip.appendChild(ohlcRow);

      if (p.volume) {
        const volRow = document.createElement("div");
        volRow.className = "t-row";
        const volEl = document.createElement("span");
        volEl.className = "key";
        volEl.textContent = `量 ${fmtVolume(p.volume)}`;
        volRow.appendChild(volEl);
        tooltip.appendChild(volRow);
      }

      for (const s of SERIES) {
        const v = p[s.key];
        if (v == null) continue;
        const row = document.createElement("div");
        row.className = "t-row";
        const keyEl = document.createElement("span");
        keyEl.className = "key";
        const sw = document.createElement("span");
        sw.className = "swatch";
        sw.style.background = `var(${s.cssVar})`;
        const label = document.createElement("span");
        label.textContent = maLabel(s);
        keyEl.append(sw, label);
        const valEl = document.createElement("span");
        valEl.className = "val";
        valEl.textContent = fmtNum(v);
        row.append(keyEl, valEl);
        tooltip.appendChild(row);
      }

      if (state.showBollinger && p.bollUpper != null) {
        const bollRow = document.createElement("div");
        bollRow.className = "t-row";
        const bollKey = document.createElement("span");
        bollKey.className = "key";
        bollKey.textContent = "布林上/下軌";
        const bollVal = document.createElement("span");
        bollVal.className = "val";
        bollVal.textContent = `${fmtNum(p.bollUpper)} / ${fmtNum(p.bollLower)}`;
        bollRow.append(bollKey, bollVal);
        tooltip.appendChild(bollRow);
      }

      const wrapRect = $("#chartWrap").getBoundingClientRect();
      const containerRect = container.getBoundingClientRect();
      const screenX = containerRect.left + param.point.x - wrapRect.left;
      const tw = tooltip.offsetWidth;
      const onRightHalf = param.point.x > container.clientWidth / 2;
      let left = onRightHalf ? screenX - tw - 14 : screenX + 14;
      left = Math.max(4, Math.min(left, wrapRect.width - tw - 4));
      tooltip.style.left = left + "px";
      tooltip.style.top = "8px";
    });

    // 容器寬度變動（例如視窗縮放）時跟著調整，lightweight-charts 不會自動感知 CSS resize
    let drawnHidden = container.clientWidth === 0; // 畫圖時被別的彈窗蓋住：寬度是 0，月／年區間設不進去，露出來時再設一次
    const resizeObserver = new ResizeObserver((entries) => {
      const w = entries[0].contentRect.width;
      if (w <= 0) return;
      chart.applyOptions({ width: w });
      if (drawnHidden) { drawnHidden = false; applyDefaultRange(); }
    });
    resizeObserver.observe(container);
    const originalRemove = chart.remove.bind(chart);
    chart.remove = () => { resizeObserver.disconnect(); originalRemove(); };

    // 深色／淺色介面切換時，canvas畫的顏色不會像CSS變數一樣自動更新，
    // 註冊一個「用同一批資料重畫一次」的函式，讓主題切換按鈕呼叫
    priceChartRedraw = () => drawChart(points);
    activeChartRedraws.add(priceChartRedraw);
  }

  const TRADING_DAYS_PER_MONTH = 21;
  // 不管使用者點哪個區間按鈕，一律一次抓回該標的「全部」可查歷史（Yahoo Finance
  // 單一請求就能拿到，不用逐月累加），之後切換區間都是前端對同一批資料操作，
  // 不用再重新打API——240個月（20年）換算成 market_data._yahoo_range_str 的規則
  // 會直接變成 "max"，等於直接要全部歷史。
  const FETCH_ALL_MONTHS = 240;

  async function loadChart(code) {
    chartTitle.textContent = `${state.selectedName || code} (${code}) 技術分析圖`;
    chartMeta.textContent = "載入中…";
    $("#analysisPanel").style.display = "none";
    try {
      const res = await fetch(`/api/history?code=${encodeURIComponent(code)}&months=${FETCH_ALL_MONTHS}`);
      const data = await res.json();
      if (state.selectedCode !== code || state.viewMode !== "daily") return; // 使用者已經切到別的股票或週期
      const points = withMovingAverages(parseHistoryRows(data.rows || []));

      if (points.length) {
        drawChart(points);
        renderAnalysisPanel(points, code);
      } else {
        destroyPriceChart();
        $("#chart").innerHTML = "";
        chartMeta.textContent = "查無歷史資料";
      }
      renderChartLegend(); // 費波納契的圖例要用剛畫好的這批資料，所以放在畫圖之後
    } catch (err) {
      chartMeta.textContent = "載入失敗";
      console.error(err);
    }
  }

  async function loadIndexChart(key, name) {
    state.selectedIsIndex = true;
    state.selectedIndexKey = key;
    state.selectedCode = null;
    state.selectedName = name;
    state.viewMode = "daily";
    applyRangeButtons();
    clearSignals();
    renderTiles();

    chartTitle.textContent = `${name} 走勢圖`;
    chartMeta.textContent = "載入中…";
    $("#analysisPanel").style.display = "none";
    try {
      const res = await fetch(`/api/index_history?key=${encodeURIComponent(key)}&months=${FETCH_ALL_MONTHS}`);
      const data = await res.json();
      if (data.name) chartTitle.textContent = `${data.name} 走勢圖`; // 台指期的圖是用加權指數代替，名稱裡有註明
      const points = withMovingAverages(parseHistoryRows(data.rows || []));

      if (points.length) {
        drawChart(points);
      } else {
        destroyPriceChart();
        $("#chart").innerHTML = "";
        chartMeta.textContent = "查無歷史資料";
      }
      renderChartLegend(); // 費波納契的圖例要用剛畫好的這批資料，所以放在畫圖之後
    } catch (err) {
      chartMeta.textContent = "載入失敗";
      console.error(err);
    }
  }

  function computeVolumeBias(points, days) {
    if (points.length < days + 1) return null;
    let upVol = 0, downVol = 0;
    for (let i = points.length - days; i < points.length; i++) {
      const c = points[i].close, prevC = points[i - 1].close, v = points[i].volume;
      if (c == null || prevC == null || !v) continue;
      if (c > prevC) upVol += v;
      else if (c < prevC) downVol += v;
    }
    const total = upVol + downVol;
    if (total <= 0) return null;
    return ((upVol - downVol) / total) * 100;
  }

  function chipBiasLabel(v) {
    if (v == null) return "資料不足";
    if (v > 15) return "偏多（量能集中在上漲日）";
    if (v < -15) return "偏空（量能集中在下跌日）";
    return "中性";
  }

  async function renderAnalysisPanel(points, code) {
    const panel = $("#analysisPanel");
    const last = points[points.length - 1];
    if (!last || last.ma60 == null) {
      panel.style.display = "none";
      return;
    }
    panel.style.display = "block";
    panel.innerHTML = "";

    const close = last.close, ma5 = last.ma5, ma20 = last.ma20, ma60 = last.ma60;

    // 排列狀態
    let alignClass = "align-mixed", alignText = "均線糾結，方向不明確";
    if (ma5 > ma20 && ma20 > ma60) { alignClass = "align-bull"; alignText = "均線多頭排列（週線 > 月線 > 季線）"; }
    else if (ma5 < ma20 && ma20 < ma60) { alignClass = "align-bear"; alignText = "均線空頭排列（週線 < 月線 < 季線）"; }

    const badge = document.createElement("span");
    badge.className = `align-badge ${alignClass}`;
    badge.textContent = alignText;
    panel.appendChild(badge);

    // 近期低點（近 20 個交易日）
    const lookback = points.slice(-20);
    const recentLow = Math.min(...lookback.map((p) => p.low ?? p.close));

    const chipBias5 = computeVolumeBias(points, 5);
    const chipBias20 = computeVolumeBias(points, 20);

    // 參考價位卡片
    const refGrid = document.createElement("div");
    refGrid.className = "ref-grid";
    const refs = [
      { label: "目前收盤", value: fmtNum(close) },
      { label: "週線（5日均線）", value: fmtNum(ma5) },
      { label: "月線（20日均線）", value: fmtNum(ma20) },
      { label: "季線（60日均線）", value: fmtNum(ma60) },
      { label: "近20日最低點", value: fmtNum(recentLow) },
      { label: "近5日籌碼傾向", value: chipBiasLabel(chipBias5) },
      { label: "近20日籌碼傾向", value: chipBiasLabel(chipBias20) },
    ];
    for (const r of refs) {
      const item = document.createElement("div");
      item.className = "ref-item";
      const l = document.createElement("div");
      l.className = "label";
      l.textContent = r.label;
      const v = document.createElement("div");
      v.className = "value";
      v.textContent = r.value;
      item.append(l, v);
      refGrid.appendChild(item);
    }
    panel.appendChild(refGrid);

    // 大戶（1,000張以上）持股人數 —— 集保股權分散表，每週更新，非同步補上
    const holderNote = document.createElement("p");
    holderNote.className = "note";
    holderNote.style.margin = "10px 0 0";
    holderNote.textContent = "大戶（1,000張以上）持股人數：載入中…";
    panel.appendChild(holderNote);
    fetch(`/api/holders?code=${encodeURIComponent(code)}`)
      .then((res) => res.json())
      .then((h) => {
        if (h.error || h.holders_1000 == null) {
          holderNote.textContent = "大戶（1,000張以上）持股人數：查無資料";
          return;
        }
        const chg = h.holders_1000_change;
        holderNote.textContent = "";
        holderNote.appendChild(document.createTextNode("大戶（1,000張以上）持股人數："));
        const strong = document.createElement("strong");
        strong.textContent = `${h.holders_1000} 人`;
        holderNote.appendChild(strong);
        holderNote.appendChild(document.createTextNode(`（${h.report_date} 集保週報）`));
        if (chg != null) {
          holderNote.appendChild(document.createTextNode(` （較上次 ${h.prev_report_date} `));
          const chgSpan = document.createElement("span");
          chgSpan.className = chg > 0 ? "pos" : chg < 0 ? "neg" : "flat";
          chgSpan.textContent = `${chg > 0 ? "+" : ""}${chg} 人`;
          holderNote.appendChild(chgSpan);
          holderNote.appendChild(document.createTextNode("）"));
        } else {
          holderNote.appendChild(document.createTextNode("（集保每週五更新，這是本工具目前看到的最新一期，還沒跨過下一次更新，暫時沒有比較基準，不是資料錯誤）"));
        }

        if (chipBias20 != null && chipBias20 < -10 && chg != null && chg < 0) {
          const warn = document.createElement("div");
          warn.className = "align-badge align-bear";
          warn.style.marginTop = "8px";
          warn.textContent = "⚠ 出貨風險提示：近20日量能偏空 + 大戶人數減少，留意乖離過大時追高風險";
          panel.insertBefore(warn, panel.children[1]);
        }
      })
      .catch(() => { holderNote.textContent = "大戶（1,000張以上）持股人數：載入失敗"; });

    // 進出場點改由上方的「進出場訊號」面板負責（02b_signals.js，規則有回測過），這裡不再另外寫一套說法

    const disclaimer = document.createElement("div");
    disclaimer.className = "disclaimer";
    disclaimer.textContent = "以上為根據歷史股價客觀計算之技術指標參考，非投資建議、亦非對未來走勢的預測，請自行評估風險。";
    panel.appendChild(disclaimer);
  }

  async function renderIntradayChart() {
    const code = state.selectedCode;
    chartTitle.textContent = `${state.selectedName || code} (${code}) 分時走勢`;
    $("#analysisPanel").style.display = "none";
    $("#chartLegend").innerHTML = "";
    destroyPriceChart();
    const container = $("#chart");
    container.innerHTML = "";
    chartMeta.textContent = "載入中…";

    let data;
    try {
      const res = await fetch(`/api/intraday?code=${encodeURIComponent(code)}`);
      data = await res.json();
    } catch (err) {
      chartMeta.textContent = "載入失敗";
      console.error(err);
      return;
    }
    if (state.viewMode !== "intraday" || state.selectedCode !== code) return; // 使用者已切換，結果過期

    const points = data.points || [];
    if (points.length < 2) {
      chartMeta.textContent = "查無最近交易日的分時資料（可能代碼查無資料，或已收盤超過快取時間）";
      return;
    }

    const tradeDate = data.trade_date || new Date().toLocaleDateString("sv-SE");
    if (data.trade_date) {
      const todayStr = new Date().toLocaleDateString("sv-SE"); // yyyy-mm-dd
      const label = data.trade_date === todayStr
        ? "今日"
        : `最近交易日 ${data.trade_date.slice(5).replace("-", "/")} `;
      chartTitle.textContent = `${state.selectedName || code} (${code}) ${label}分時走勢`;
    }

    // lightweight-charts 的時間軸一律用 UTC 的 getter 格式化顯示（不管使用者瀏覽器在哪個
    // 時區，顯示結果都一樣）——所以這裡故意不要換算成真正的 UTC，而是把台灣本地時間
    // 字串直接「當成」UTC 餵進去，這樣畫出來的時間軸才會穩定顯示台灣盤中時間
    // 09:00-13:30，不會因為使用者的系統時區不同而跑掉（這是 lightweight-charts
    // 官方文件建議的「固定單一交易所時區」標準做法）。
    const toTimestamp = (timeStr) => Math.floor(new Date(`${tradeDate}T${timeStr}Z`).getTime() / 1000);

    const chart = LightweightCharts.createChart(container, {
      width: container.clientWidth,
      height: 340,
      layout: { background: { color: "transparent" }, textColor: cssVar("--text-muted") },
      grid: {
        vertLines: { color: cssVar("--gridline") },
        horzLines: { color: cssVar("--gridline") },
      },
      rightPriceScale: { borderColor: cssVar("--border") },
      timeScale: { borderColor: cssVar("--border"), timeVisible: true, secondsVisible: false, fixLeftEdge: true, fixRightEdge: true },
      crosshair: { mode: LightweightCharts.CrosshairMode.Magnet },
    });
    priceChart = chart;

    const areaSeries = chart.addSeries(LightweightCharts.AreaSeries, {
      lineColor: cssVar("--series-1"), lineWidth: 2,
      topColor: hexAlpha(cssVar("--series-1"), "33"), bottomColor: hexAlpha(cssVar("--series-1"), "00"),
      priceLineVisible: false,
    });
    areaSeries.setData(points.map((p) => ({ time: toTimestamp(p.time), value: p.price })));

    if (data.prev_close) {
      areaSeries.createPriceLine({
        price: data.prev_close, color: cssVar("--text-muted"), lineWidth: 1,
        lineStyle: LightweightCharts.LineStyle.Dashed, title: `昨收 ${fmtNum(data.prev_close)}`,
      });
    }

    chart.timeScale().fitContent();

    const pointByTime = new Map(points.map((p) => [toTimestamp(p.time), p]));
    chart.subscribeCrosshairMove((param) => {
      if (!param.time || !param.point) { tooltip.style.display = "none"; return; }
      const p = pointByTime.get(param.time);
      if (!p) { tooltip.style.display = "none"; return; }

      tooltip.style.display = "block";
      tooltip.innerHTML = "";
      const dEl = document.createElement("div");
      dEl.className = "t-date";
      dEl.textContent = p.time.slice(0, 5);
      const vEl = document.createElement("div");
      vEl.className = "t-row";
      const valSpan = document.createElement("span");
      valSpan.className = "val";
      valSpan.textContent = fmtNum(p.price);
      vEl.appendChild(valSpan);
      tooltip.append(dEl, vEl);

      const wrapRect = $("#chartWrap").getBoundingClientRect();
      const containerRect = container.getBoundingClientRect();
      const screenX = containerRect.left + param.point.x - wrapRect.left;
      const tw = tooltip.offsetWidth;
      const onRightHalf = param.point.x > container.clientWidth / 2;
      let left = onRightHalf ? screenX - tw - 14 : screenX + 14;
      left = Math.max(4, Math.min(left, wrapRect.width - tw - 4));
      tooltip.style.left = left + "px";
      tooltip.style.top = "8px";
    });

    const resizeObserver = new ResizeObserver((entries) => {
      const w = entries[0].contentRect.width;
      if (w > 0) chart.applyOptions({ width: w });
    });
    resizeObserver.observe(container);
    const originalRemove = chart.remove.bind(chart);
    chart.remove = () => { resizeObserver.disconnect(); originalRemove(); };

    priceChartRedraw = () => renderIntradayChart();
    activeChartRedraws.add(priceChartRedraw);

    const last = points[points.length - 1];
    const base = data.prev_close || points[0].price;
    const pct = ((last.price - base) / base) * 100;
    chartMeta.innerHTML = "";
    const span = document.createElement("span");
    span.className = directionClass(pct);
    span.textContent = `${directionArrow(pct)} ${fmtNum(Math.abs(pct))}%（較昨收，資料來源 Yahoo Finance，每 30 秒更新一次快取）`;
    chartMeta.appendChild(span);
  }

  // keepList：從清單點進來的，關掉走勢圖要回到清單，才能一檔一檔看
  function selectStock(code, name, keepList = false) {
    if (!keepList) closeModal();
    state.selectedCode = code;
    state.selectedName = name;
    state.selectedIsIndex = false;
    state.selectedIndexKey = null;
    renderTiles();
    openChartModal();
    applyRangeButtons();
    clearSignals();
    loadSignals(code);
    showChartView();
  }

  // 依目前選的週期畫圖
  function showChartView() {
    if (!state.selectedCode) return;
    if (state.viewMode === "intraday") renderIntradayChart();
    else if (state.viewMode in TF_VISIBLE_BARS) renderTfChart();
    else loadChart(state.selectedCode);
  }

  function applyRangeButtons() {
    document.querySelectorAll(".ranges button[data-months]").forEach((b) => {
      b.classList.toggle("active", parseInt(b.dataset.months, 10) === state.months);
    });
    const view = state.viewMode === "daily" ? "1d" : state.viewMode;
    document.querySelectorAll("#chartTf button").forEach((b) => b.classList.toggle("active", b.dataset.tf === view));
    $("#chartTf").style.display = state.selectedIsIndex ? "none" : ""; // 指數只有日K，也沒有進出場訊號
    $("#signalToggle").closest("label").style.display = state.selectedIsIndex ? "none" : "";
    $("#chartRanges").style.display = state.viewMode === "daily" ? "" : "none";
  }

  function switchToMonths(months) {
    state.viewMode = "daily";
    state.months = months;
    applyRangeButtons();
    // 資料整批早就抓回來了（loadChart／loadIndexChart 一律抓全部歷史），按鈕只是把
    // 可視範圍移過去，純前端操作；真的還沒有圖（例如切換到別的視圖後第一次點）
    // 才回頭重新載入一次。
    if (priceChart && priceChartPoints.length) {
      applyVisibleMonths(months);
      if (state.showFib) { drawFib(); renderChartLegend(); } // 波段跟著選的區間換
    } else if (state.selectedIsIndex) {
      loadIndexChart(state.selectedIndexKey, state.selectedName);
    } else if (state.selectedCode) {
      loadChart(state.selectedCode);
    }
  }

  document.querySelectorAll(".ranges button[data-months]").forEach((btn) => {
    btn.addEventListener("click", () => switchToMonths(parseInt(btn.dataset.months, 10)));
  });

  // 區間縮放／平移交給 lightweight-charts 內建的滑鼠滾輪縮放+拖曳平移處理，在
  // 「整批已經抓回來的資料」裡面連續探索，不用再自己刻一套固定階梯＋重新fetch的
  // 邏輯——這就是Yahoo股市那種「一次載入、區間內自由滑動縮放」的體驗；月/年按鈕
  // 則是快速跳到對應範圍的捷徑，一樣不用重新打API（見 applyVisibleMonths）。

  function switchTimeframe(tf) {
    if (state.selectedIsIndex) return; // 指數目前只有日K
    state.viewMode = tf === "1d" ? "daily" : tf;
    applyRangeButtons();
    renderSignals();
    showChartView();
  }
  document.querySelectorAll("#chartTf button").forEach((btn) => {
    btn.addEventListener("click", () => switchTimeframe(btn.dataset.tf));
  });

  $("#fibToggle").addEventListener("change", (e) => {
    state.showFib = e.target.checked;
    if (state.viewMode !== "daily") return; // 分時走勢沒有波段可以量
    drawFib();
    renderChartLegend();
  });

  $("#bollingerToggle").addEventListener("change", (e) => {
    state.showBollinger = e.target.checked;
    if (state.viewMode === "intraday") return; // 分時走勢沒有布林通道可以切換
    renderChartLegend();
    // 布林線早就畫好了，切換只是開關visible，不會把使用者目前縮放/平移的位置弄丟
    if (priceChartBollSeries) {
      priceChartBollSeries.upper.applyOptions({ visible: state.showBollinger });
      priceChartBollSeries.lower.applyOptions({ visible: state.showBollinger });
    }
  });

