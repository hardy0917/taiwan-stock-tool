  // ---------- 個股策略回測 ----------
  function backtestRatioSpan(v) {
    if (v === null || v === undefined) return "-";
    const cls = v > 0 ? "up" : v < 0 ? "down" : "";
    return `<span class="${cls}">${v > 0 ? "+" : ""}${v}</span>`;
  }

  function backtestFieldsHtml(strategy) {
    if (strategy === "ma_cross") {
      return `
        <div class="bt-field"><label for="btShortPeriod">短均線(根)</label><input type="number" id="btShortPeriod" value="5" min="2" max="120" step="1"></div>
        <div class="bt-field"><label for="btLongPeriod">長均線(根)</label><input type="number" id="btLongPeriod" value="20" min="3" max="240" step="1"></div>
      `;
    }
    if (strategy === "bollinger") {
      return `
        <div class="bt-field"><label for="btBollPeriod">布林週期(根)</label><input type="number" id="btBollPeriod" value="20" min="5" max="120" step="1"></div>
        <div class="bt-field"><label for="btBollK">布林倍數(k)</label><input type="number" id="btBollK" value="2" min="0.5" max="4" step="0.1"></div>
      `;
    }
    if (strategy === "breakout") {
      return `<div class="bt-field"><label for="btBreakoutPeriod">突破週期(根)</label><input type="number" id="btBreakoutPeriod" value="20" min="5" max="120" step="1"></div>`;
    }
    if (strategy === "macd") {
      return `
        <div class="bt-field"><label for="btMacdFast">快線EMA</label><input type="number" id="btMacdFast" value="12" min="2" max="60" step="1"></div>
        <div class="bt-field"><label for="btMacdSlow">慢線EMA</label><input type="number" id="btMacdSlow" value="26" min="3" max="120" step="1"></div>
        <div class="bt-field"><label for="btMacdSignal">訊號線EMA</label><input type="number" id="btMacdSignal" value="9" min="2" max="60" step="1"></div>
      `;
    }
    if (strategy === "kd") {
      return `
        <div class="bt-field"><label for="btKdPeriod">KD週期(根)</label><input type="number" id="btKdPeriod" value="9" min="3" max="60" step="1"></div>
        <div class="bt-field"><label for="btKdOversold">超賣門檻(&lt;)</label><input type="number" id="btKdOversold" value="20" min="5" max="40" step="1"></div>
        <div class="bt-field"><label for="btKdOverbought">超買門檻(&gt;)</label><input type="number" id="btKdOverbought" value="80" min="60" max="95" step="1"></div>
      `;
    }
    if (strategy === "rsi") {
      return `
        <div class="bt-field"><label for="btRsiPeriod">RSI週期(根)</label><input type="number" id="btRsiPeriod" value="14" min="3" max="60" step="1"></div>
        <div class="bt-field"><label for="btRsiBuy">買進門檻(&lt;)</label><input type="number" id="btRsiBuy" value="30" min="5" max="45" step="1"></div>
        <div class="bt-field"><label for="btRsiSell">賣出門檻(&gt;)</label><input type="number" id="btRsiSell" value="70" min="55" max="95" step="1"></div>
      `;
    }
    return `
      <div class="bt-field"><label for="btTrendBollPeriod">布林週期(根)</label><input type="number" id="btTrendBollPeriod" value="20" min="5" max="120" step="1"></div>
      <div class="bt-field"><label for="btTrendBollK">布林倍數(k)</label><input type="number" id="btTrendBollK" value="2" min="0.5" max="4" step="0.1"></div>
      <div class="bt-field"><label for="btTrendDays">月線走勢確認(根)</label><input type="number" id="btTrendDays" value="10" min="3" max="60" step="1"></div>
      <div class="bt-field"><label for="btFlatSlope">走平門檻%(&gt;=)</label><input type="number" id="btFlatSlope" value="-1" min="-10" max="5" step="0.5"></div>
    `;
  }

  function backtestRangeFieldHtml(timeframe) {
    if (timeframe === "60m") {
      return `
        <div class="bt-field">
          <label for="btDays">回測天數（60分K，Yahoo最長約2年）</label>
          <select id="btDays">
            <option value="90">90天</option>
            <option value="180" selected>180天</option>
            <option value="365">365天</option>
            <option value="729">2年（上限）</option>
          </select>
        </div>`;
    }
    if (timeframe === "5m") {
      return `
        <div class="bt-field">
          <label for="btDays">回測天數（5分K，Yahoo最長約60天）</label>
          <select id="btDays">
            <option value="10">10天</option>
            <option value="20" selected>20天</option>
            <option value="30">30天</option>
            <option value="59">60天（上限）</option>
          </select>
        </div>`;
    }
    return `
      <div class="bt-field">
        <label for="btMonths">回測期間</label>
        <select id="btMonths">
          <option value="6">6個月</option>
          <option value="12">1年</option>
          <option value="24" selected>2年</option>
          <option value="36">3年</option>
          <option value="60">5年</option>
          <option value="120">10年</option>
        </select>
      </div>`;
  }

  function buildBacktestContainer() {
    const wrap = document.createElement("div");
    wrap.className = "backtest-modal";
    wrap.innerHTML = `
      <div class="bt-form">
        <div class="bt-field">
          <label for="btStrategy">策略</label>
          <select id="btStrategy">
            <option value="ma_cross">均線黃金/死亡交叉</option>
            <option value="bollinger">布林通道回歸（John Bollinger）</option>
            <option value="breakout">唐奇安通道突破（海龜交易法則）</option>
            <option value="macd">MACD 指標交叉（Gerald Appel）</option>
            <option value="kd">KD 隨機指標（George Lane）</option>
            <option value="rsi">RSI 相對強弱指標（J. Welles Wilder）</option>
            <option value="ma_trend_boll">月線多頭 + 布林通道進出場</option>
          </select>
        </div>
        <div id="btParamFields" style="display:flex; gap:10px 16px;"></div>
        <div class="bt-field">
          <label for="btTimeframe">K線週期</label>
          <select id="btTimeframe">
            <option value="daily" selected>日K</option>
            <option value="60m">60分K</option>
            <option value="5m">5分K</option>
          </select>
        </div>
        <div id="btRangeField"></div>
        <div class="bt-field">
          <label for="btCapital">初始資金</label>
          <input type="number" id="btCapital" value="100000" min="1000" step="10000">
        </div>
        <div class="bt-field checkbox">
          <input type="checkbox" id="btFee" checked>
          <label for="btFee" style="margin:0">計入手續費/證交稅</label>
        </div>
        <button id="btRunBtn" class="primary" type="button">執行回測</button>
        <button id="btCompareBtn" type="button">🏆 比較所有策略</button>
        <button id="btLiveBtn" type="button">⚡ 即時訊號判斷</button>
        <button id="btOptimizeBtn" type="button">🎯 參數優化（樣本外驗證）</button>
      </div>
      <div id="btLiveResult"></div>
      <div id="btOptimizeResult"></div>
      <div id="btResults"><p class="empty">設定策略參數後按「執行回測」</p></div>
    `;
    return wrap;
  }

  function buildLiveSignalContent(data) {
    const box = document.createElement("div");
    box.className = "bt-live-box";
    const timeLabel = data.timeframe === "daily" ? "日K" : data.timeframe === "60m" ? "60分K" : "5分K";
    const barNote = data.is_live_bar_synthetic
      ? `（最新一根是用目前報價試算出的「假設現在收盤」臨時K棒，盤中價格還會變動，正式訊號要等這根K棒真的收盤才算數）`
      : `（最新一根是已經收盤確定的K棒）`;

    let verdict, verdictClass;
    if (!data.pending_signal) {
      verdict = `目前沒有新訊號，維持${data.currently_holding ? "持有" : "空手"}`;
      verdictClass = "";
    } else if (data.pending_signal === "buy") {
      verdict = data.will_execute
        ? `觸發【買進】訊號 → 將於下一根${timeLabel}開盤進場（不是這根K棒的收盤價）`
        : `出現買進訊號，但目前已持有部位，策略不會加碼（訊號被忽略）`;
      verdictClass = data.will_execute ? "up" : "";
    } else {
      verdict = data.will_execute
        ? `觸發【賣出】訊號 → 將於下一根${timeLabel}開盤出場（不是這根K棒的收盤價）`
        : `出現賣出訊號，但目前空手，訊號被忽略`;
      verdictClass = data.will_execute ? "down" : "";
    }

    box.innerHTML = `
      <div class="bt-live-verdict ${verdictClass}">${verdict}</div>
      <div class="bt-live-meta">
        依據「${escapeHtml(data.strategy_name)}」・${timeLabel}・截至 ${escapeHtml(data.as_of_date)}（價格 ${fmtNum(data.as_of_price, 2)}）${barNote}
      </div>
    `;
    return box;
  }

  function fmtParams(params) {
    const labels = {
      short_period: "短均線", long_period: "長均線", boll_period: "布林週期", boll_k: "布林倍數",
      breakout_period: "突破週期", macd_fast: "快線EMA", macd_slow: "慢線EMA", macd_signal: "訊號線EMA",
      kd_period: "KD週期", kd_oversold: "超賣門檻", kd_overbought: "超買門檻",
      rsi_period: "RSI週期", rsi_buy: "買進門檻", rsi_sell: "賣出門檻",
      trend_days: "月線走勢確認", flat_slope_pct: "走平門檻%",
    };
    return Object.entries(params).map(([k, v]) => `${labels[k] || k}=${v}`).join("・");
  }

  function buildOptimizeResultContent(data) {
    const box = document.createElement("div");
    box.className = "bt-optimize-box";

    const note = document.createElement("p");
    note.className = "note";
    note.innerHTML =
      `把整段歷史資料切成前後兩段：` +
      `<strong>訓練期（${escapeHtml(data.train_period.from)} ~ ${escapeHtml(data.train_period.to)}，共${data.train_period.days}根）</strong>` +
      `用來從 ${data.grid_size} 組候選參數裡挑出訓練期報酬率最高的一組；` +
      `<strong>測試期（${escapeHtml(data.test_period.from)} ~ ${escapeHtml(data.test_period.to)}，共${data.test_period.days}根）</strong>` +
      `是訓練時完全沒看過的資料，拿「訓練期挑出的最佳參數」跟「原本的預設參數」在這段資料上正面對決——` +
      `<strong>測試期的結果才是比較誠實的參考</strong>，訓練期報酬率再高都可能只是剛好對到那段歷史的「事後諸葛」，不是真本事。`;
    box.appendChild(note);

    const better = (data.out_of_sample_optimized.total_return_pct ?? -Infinity) > (data.out_of_sample_default.total_return_pct ?? -Infinity);
    const verdict = document.createElement("p");
    verdict.className = `bt-live-verdict ${better ? "up" : "down"}`;
    verdict.textContent = better
      ? `✓ 這組最佳化參數在測試期（沒看過的資料）贏過預設參數，比較值得參考`
      : `✗ 這組訓練期表現最好的參數，到測試期反而沒贏過（或打平）預設參數——這就是「樣本內最佳」不等於「樣本外有效」的常見陷阱，結果照實顯示，不是要騙你`;
    box.appendChild(verdict);

    const paramsP = document.createElement("p");
    paramsP.className = "bt-live-meta";
    paramsP.innerHTML = `<strong>最佳化參數：</strong>${escapeHtml(fmtParams(data.best_params))}　　<strong>預設參數：</strong>${escapeHtml(fmtParams(data.default_params))}`;
    box.appendChild(paramsP);

    const table = document.createElement("table");
    const metricRow = (label, key, isPct, tip) => {
      const o = data.out_of_sample_optimized[key];
      const d = data.out_of_sample_default[key];
      const fmtCell = (v) => {
        if (v === null || v === undefined) return "-";
        if (isPct) return `${v > 0 ? "+" : ""}${v}%`;
        return v;
      };
      return `<tr><td style="text-align:left">${label}${tip ? infoIcon(tip) : ""}</td><td>${fmtCell(o)}</td><td>${fmtCell(d)}</td></tr>`;
    };
    table.innerHTML = `
      <thead><tr><th style="text-align:left">指標（測試期）</th><th>最佳化參數</th><th>預設參數</th></tr></thead>
      <tbody>
        ${metricRow("總報酬率", "total_return_pct", true)}
        ${metricRow("最大回撤", "max_drawdown_pct", true)}
        ${metricRow("交易次數", "trade_count", false)}
        ${metricRow("勝率", "win_rate_pct", true)}
        ${metricRow("Sharpe ratio（年化）", "sharpe_ratio", false, "報酬拿波動度打折之後的分數，同樣報酬率過程越平穩分數越高，假設無風險利率為0。")}
        ${metricRow("獲利因子", "profit_factor", false, "總獲利÷總虧損，越大代表賺的比賠的多很多。")}
      </tbody>
    `;
    box.appendChild(table);

    const h5 = document.createElement("h4");
    h5.textContent = "訓練期候選參數排名（僅供參考，不代表測試期表現）";
    box.appendChild(h5);
    const topTable = document.createElement("table");
    topTable.innerHTML = `
      <thead><tr><th style="text-align:left">參數</th><th>訓練期總報酬率</th><th>訓練期Sharpe</th></tr></thead>
      <tbody>
        ${data.top_in_sample_results.map((r) => `
          <tr>
            <td style="text-align:left">${escapeHtml(fmtParams(r.params))}</td>
            <td class="${r.total_return_pct > 0 ? "up" : r.total_return_pct < 0 ? "down" : ""}">${r.total_return_pct > 0 ? "+" : ""}${r.total_return_pct}%</td>
            <td>${backtestRatioSpan(r.sharpe_ratio)}</td>
          </tr>
        `).join("")}
      </tbody>
    `;
    box.appendChild(topTable);

    const disclaimer = document.createElement("p");
    disclaimer.className = "disclaimer";
    disclaimer.textContent = "參數優化是對歷史資料的統計搜尋，測試期贏過預設參數不代表真正的未來也會贏，更不是投資建議；訓練/測試期切分越短，結果越容易被單一段特殊走勢主導，建議搭配較長的回測期間（如5年以上）一起看。";
    box.appendChild(disclaimer);

    return box;
  }

  function buildCompareTable(data, onPickStrategy) {
    const wrap = document.createElement("div");
    const note = document.createElement("p");
    note.className = "note";
    note.innerHTML = `同一段歷史資料（<strong>${escapeHtml(data.period.from)} ~ ${escapeHtml(data.period.to)}</strong>），六種策略都用預設參數各跑一次，` +
      `依總報酬率排序，買進持有報酬率為 <strong>${data.buy_hold_return_pct > 0 ? "+" : ""}${data.buy_hold_return_pct}%</strong>。` +
      `這只是這檔股票、這段期間、這個K線週期下的歷史排名，不是「哪種策略比較好」的通用結論，點一列可以直接切換到該策略看完整K線圖。`;
    wrap.appendChild(note);

    const table = document.createElement("table");
    table.innerHTML = `
      <thead><tr><th>策略</th><th>總報酬率</th><th>最大回撤</th><th>交易次數</th><th>勝率</th><th>平均每筆</th><th>Sharpe${infoIcon("風險調整後報酬（年化），同樣報酬率過程越平穩分數越高，假設無風險利率為0")}</th><th>獲利因子${infoIcon("總獲利÷總虧損，越大代表賺的比賠的多很多")}</th></tr></thead>
      <tbody>
        ${data.results.map((r, i) => {
          if (r.error) {
            return `<tr data-strategy="${escapeHtml(r.strategy)}"><td>${escapeHtml(r.strategy_name)}</td><td colspan="7" class="empty">${escapeHtml(r.error)}</td></tr>`;
          }
          const retClass = r.total_return_pct > 0 ? "up" : r.total_return_pct < 0 ? "down" : "";
          return `
            <tr data-strategy="${escapeHtml(r.strategy)}" style="cursor:pointer">
              <td>${i === 0 ? "🏆 " : ""}${escapeHtml(r.strategy_name)}</td>
              <td class="${retClass}">${r.total_return_pct > 0 ? "+" : ""}${r.total_return_pct}%</td>
              <td class="down">${r.max_drawdown_pct}%</td>
              <td>${r.trade_count}</td>
              <td>${r.win_rate_pct === null ? "-" : r.win_rate_pct + "%"}</td>
              <td>${r.avg_return_pct === null ? "-" : (r.avg_return_pct > 0 ? "+" : "") + r.avg_return_pct + "%"}</td>
              <td>${backtestRatioSpan(r.sharpe_ratio)}</td>
              <td>${r.profit_factor === null ? "-" : r.profit_factor}</td>
            </tr>
          `;
        }).join("")}
      </tbody>
    `;
    table.querySelectorAll("tbody tr[data-strategy]").forEach((tr) => {
      tr.addEventListener("click", () => onPickStrategy(tr.dataset.strategy));
    });
    wrap.appendChild(table);
    return wrap;
  }

  function rocToBusinessDay(d) {
    // 回測資料的日期是民國年格式（如 "113/09/24"），+1911 轉西元年給 lightweight-charts 用
    const [y, m, day] = d.split("/").map(Number);
    return `${y + 1911}-${String(m).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
  }

  function drawEquityCompareChart(container, strategyCurve, buyHoldCurve, initialCapital) {
    // 兩條線都換算成「相對起始資金的報酬率%」再畫，不是原始資產金額——這樣不管
    // 初始資金設多少，策略線跟買進持有線永遠在同一個尺度上，才疊得起來比較。
    container.innerHTML = "";
    if (!strategyCurve.length || !initialCapital) return;
    const chart = LightweightCharts.createChart(container, {
      width: container.clientWidth, height: 160,
      layout: { background: { color: "transparent" }, textColor: cssVar("--text-muted") },
      grid: { vertLines: { color: cssVar("--gridline") }, horzLines: { color: cssVar("--gridline") } },
      rightPriceScale: { borderColor: cssVar("--border") },
      timeScale: { borderColor: cssVar("--border"), fixLeftEdge: true, fixRightEdge: true },
      crosshair: { mode: LightweightCharts.CrosshairMode.Magnet },
    });
    const toPct = (curve) => curve.map((p) => ({ time: rocToBusinessDay(p.date), value: (p.equity / initialCapital - 1) * 100 }));
    const stratSeries = chart.addSeries(LightweightCharts.LineSeries, {
      color: cssVar("--series-1"), lineWidth: 2, priceLineVisible: false, lastValueVisible: false,
    });
    stratSeries.setData(toPct(strategyCurve));
    if (buyHoldCurve && buyHoldCurve.length === strategyCurve.length) {
      const bhSeries = chart.addSeries(LightweightCharts.LineSeries, {
        color: cssVar("--text-muted"), lineWidth: 1.3, lineStyle: LightweightCharts.LineStyle.Dashed,
        priceLineVisible: false, lastValueVisible: false,
      });
      bhSeries.setData(toPct(buyHoldCurve));
    }
    chart.timeScale().fitContent();
    watchChartResize(chart, container);
    return chart;
  }

  function drawDrawdownChart(container, curve) {
    // 回撤＝目前資產相對「歷史最高點」跌了幾%，永遠 <= 0，用面積圖畫出「曾經套牢多深」。
    container.innerHTML = "";
    if (!curve.length) return;
    let peak = -Infinity;
    const dd = curve.map((p) => {
      peak = Math.max(peak, p.equity);
      return { time: rocToBusinessDay(p.date), value: peak > 0 ? (p.equity - peak) / peak * 100 : 0 };
    });
    const chart = LightweightCharts.createChart(container, {
      width: container.clientWidth, height: 90,
      layout: { background: { color: "transparent" }, textColor: cssVar("--text-muted") },
      grid: { vertLines: { color: cssVar("--gridline") }, horzLines: { color: cssVar("--gridline") } },
      rightPriceScale: { borderColor: cssVar("--border") },
      timeScale: { borderColor: cssVar("--border"), fixLeftEdge: true, fixRightEdge: true },
      crosshair: { mode: LightweightCharts.CrosshairMode.Magnet },
    });
    const ddColor = hexAlpha(cssVar("--down"), "2e");
    const series = chart.addSeries(LightweightCharts.BaselineSeries, {
      baseValue: { type: "price", price: 0 },
      topLineColor: cssVar("--down"), topFillColor1: ddColor, topFillColor2: ddColor,
      bottomLineColor: cssVar("--down"), bottomFillColor1: ddColor, bottomFillColor2: ddColor,
      lineWidth: 1.2, priceLineVisible: false, lastValueVisible: false,
    });
    series.setData(dd);
    chart.timeScale().fitContent();
    watchChartResize(chart, container);
    return chart;
  }

  function watchChartResize(chart, container) {
    const resizeObserver = new ResizeObserver((entries) => {
      const w = entries[0].contentRect.width;
      if (w > 0) chart.applyOptions({ width: w });
    });
    resizeObserver.observe(container);
    const originalRemove = chart.remove.bind(chart);
    chart.remove = () => { resizeObserver.disconnect(); originalRemove(); };
  }

  function buildYearlyReturns(curve, initialCapital) {
    // 逐筆權益曲線依「西元年」分組，取每年最後一筆對比前一年最後一筆（第一年對比初始資金），
    // 算出逐年報酬率——日期是民國年格式（如 "113/09/24"），+1911 轉西元年。
    if (!curve.length) return [];
    const yearOf = (d) => 1911 + parseInt(d.split("/")[0], 10);
    const lastEquityByYear = new Map();
    for (const p of curve) lastEquityByYear.set(yearOf(p.date), p.equity);
    const years = [...lastEquityByYear.keys()].sort((a, b) => a - b);
    const out = [];
    let prevEquity = initialCapital;
    for (const y of years) {
      const endEquity = lastEquityByYear.get(y);
      out.push({ year: y, pct: prevEquity ? (endEquity / prevEquity - 1) * 100 : 0 });
      prevEquity = endEquity;
    }
    return out;
  }

  function drawBacktestCandleChart(container, candles, trades, openPosition, showBollinger) {
    container.innerHTML = "";
    if (!candles.length) return null;

    const chart = LightweightCharts.createChart(container, {
      width: container.clientWidth, height: 320,
      layout: { background: { color: "transparent" }, textColor: cssVar("--text-muted") },
      grid: { vertLines: { color: cssVar("--gridline") }, horzLines: { color: cssVar("--gridline") } },
      rightPriceScale: { borderColor: cssVar("--border") },
      timeScale: {
        borderColor: cssVar("--border"),
        fixLeftEdge: true, fixRightEdge: true,
        tickMarkFormatter: (time) => { const [, m, d] = time.split("-"); return `${parseInt(m, 10)}/${parseInt(d, 10)}`; },
      },
      crosshair: { mode: LightweightCharts.CrosshairMode.Magnet },
    });

    const candleSeries = chart.addSeries(LightweightCharts.CandlestickSeries, {
      upColor: cssVar("--up"), downColor: cssVar("--down"), borderVisible: false,
      wickUpColor: cssVar("--up"), wickDownColor: cssVar("--down"),
    });
    candleSeries.setData(candles.map((c) => ({
      time: rocToBusinessDay(c.date), open: c.open, high: c.high, low: c.low, close: c.close,
    })));

    const bollOpts = {
      color: hexAlpha(cssVar("--text-muted"), "cc"), lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dashed, priceLineVisible: false, lastValueVisible: false,
      visible: showBollinger,
    };
    const bollUpperSeries = chart.addSeries(LightweightCharts.LineSeries, bollOpts);
    const bollLowerSeries = chart.addSeries(LightweightCharts.LineSeries, { ...bollOpts });
    bollUpperSeries.setData(candles.filter((c) => c.boll_upper != null).map((c) => ({ time: rocToBusinessDay(c.date), value: c.boll_upper })));
    bollLowerSeries.setData(candles.filter((c) => c.boll_lower != null).map((c) => ({ time: rocToBusinessDay(c.date), value: c.boll_lower })));

    const markers = [];
    for (const t of trades) {
      markers.push({ time: rocToBusinessDay(t.buy_date), position: "belowBar", shape: "arrowUp", color: cssVar("--series-1") });
      markers.push({ time: rocToBusinessDay(t.sell_date), position: "aboveBar", shape: "arrowDown", color: "#a855f7" });
    }
    if (openPosition) {
      markers.push({ time: rocToBusinessDay(openPosition.buy_date), position: "belowBar", shape: "arrowUp", color: cssVar("--series-1") });
    }
    markers.sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
    const seriesMarkers = LightweightCharts.createSeriesMarkers(candleSeries, markers);

    chart.timeScale().fitContent();
    watchChartResize(chart, container);
    return { chart, candleSeries, bollUpperSeries, bollLowerSeries, seriesMarkers };
  }

  function buildBacktestResults(data) {
    const wrap = document.createElement("div");
    const unit = data.timeframe === "daily" ? "根日K" : data.timeframe === "60m" ? "根60分K" : "根5分K";

    const note = document.createElement("p");
    note.className = "note";
    note.innerHTML =
      `以下是「${escapeHtml(data.strategy_name)}」策略在 <strong>${escapeHtml(data.period.from)} ~ ${escapeHtml(data.period.to)}</strong>` +
      `（共 ${data.period.days} ${unit}）的歷史回溯模擬結果——訊號用當根收盤後算出、下一根開盤才進出場，` +
      `避免用到當下還沒發生的價格。<strong>這是歷史資料統計，不是未來報酬的保證</strong>，也沒有考慮滑價、跌停鎖死無法成交等實務限制，請自行判斷風險。`;
    wrap.appendChild(note);

    const candleH1 = document.createElement("h4");
    candleH1.textContent = "K線圖（買賣點位標記，圖上可滾輪縮放、拖曳平移）";
    wrap.appendChild(candleH1);
    const legend = document.createElement("div");
    legend.className = "bt-candle-legend";
    legend.innerHTML = `
      <div class="item"><span class="swatch buy"></span>買進</div>
      <div class="item"><span class="swatch sell"></span>賣出</div>
      <label class="item" style="cursor:pointer">
        <input type="checkbox" id="btShowBoll" checked style="margin:0">布林通道（20,2）
      </label>
    `;
    wrap.appendChild(legend);
    const candleWrap = document.createElement("div");
    candleWrap.className = "bt-candle-wrap";
    wrap.appendChild(candleWrap);
    // lightweight-charts 建圖時要讀容器的實際像素寬度，但這個函式回傳的 wrap 這時候
    // 還是一棵沒接上文件的分支（呼叫端等這個函式return之後才會整棵接上DOM），容器寬度
    // 會量到0——用 requestAnimationFrame 延到下一個畫面週期才真的建圖，那時候
    // wrap 已經接上真正的文件，量得到正確寬度。三張圖（K線、資產曲線、回撤）都一樣處理。
    let candleChart = null;
    requestAnimationFrame(() => {
      candleChart = drawBacktestCandleChart(
        candleWrap, data.candles, data.trades, data.open_position,
        legend.querySelector("#btShowBoll").checked,
      );
    });
    legend.querySelector("#btShowBoll").addEventListener("change", (e) => {
      if (!candleChart) return;
      candleChart.bollUpperSeries.applyOptions({ visible: e.target.checked });
      candleChart.bollLowerSeries.applyOptions({ visible: e.target.checked });
    });

    const grid = document.createElement("div");
    grid.className = "ref-grid";
    const retClass = data.total_return_pct > 0 ? "up" : data.total_return_pct < 0 ? "down" : "";
    const bhClass = data.buy_hold_return_pct > 0 ? "up" : data.buy_hold_return_pct < 0 ? "down" : "";
    const items = [
      ["策略總報酬率", `<span class="${retClass}">${data.total_return_pct > 0 ? "+" : ""}${data.total_return_pct}%</span>`],
      ["買進持有報酬率", `<span class="${bhClass}">${data.buy_hold_return_pct > 0 ? "+" : ""}${data.buy_hold_return_pct}%</span>`],
      ["最大回撤", `<span class="down">${data.max_drawdown_pct}%</span>`],
      ["最終資產", fmtNum(data.final_equity, 0)],
      ["交易次數", data.trade_count],
      ["勝率", data.win_rate_pct === null ? "-" : `${data.win_rate_pct}%`],
      ["平均每筆報酬", data.avg_return_pct === null ? "-" : `${data.avg_return_pct > 0 ? "+" : ""}${data.avg_return_pct}%`],
      [`獲利因子${infoIcon("總獲利÷總虧損，越大代表賺的比賠的多很多。「-」代表沒有虧損交易可以除（不是0）。")}`,
        data.profit_factor === null ? "-" : data.profit_factor],
      [`Sharpe ratio（年化）${infoIcon("報酬拿波動度打折之後的分數：同樣報酬率，過程越平穩分數越高。假設無風險利率為0，只在同一檔股票、同一段期間內比較才有意義。")}`,
        backtestRatioSpan(data.sharpe_ratio)],
      [`Sortino ratio（年化）${infoIcon("跟 Sharpe 一樣，但只計入下跌時的波動（上漲的波動不扣分），通常比 Sharpe 更能反映交易策略真正該在意的風險。")}`,
        backtestRatioSpan(data.sortino_ratio)],
    ];
    for (const [label, value] of items) {
      const item = document.createElement("div");
      item.className = "ref-item";
      item.innerHTML = `<div class="label">${label}</div><div class="value">${value}</div>`;
      grid.appendChild(item);
    }
    wrap.appendChild(grid);

    if (data.open_position) {
      const op = document.createElement("p");
      op.className = "note";
      const opClass = data.open_position.unrealized_return_pct > 0 ? "up" : "down";
      op.innerHTML = `目前仍持有中（${escapeHtml(data.open_position.buy_date)} 進場 @ ${fmtNum(data.open_position.buy_price, 2)}），` +
        `未實現報酬 <span class="${opClass}">${data.open_position.unrealized_return_pct > 0 ? "+" : ""}${data.open_position.unrealized_return_pct}%</span>（已計入上方統計）。`;
      wrap.appendChild(op);
    }

    const h1 = document.createElement("h4");
    h1.textContent = "累積報酬走勢（vs. 買進持有）";
    wrap.appendChild(h1);
    const equityLegend = document.createElement("div");
    equityLegend.className = "bt-candle-legend";
    equityLegend.innerHTML = `
      <div class="item"><span class="line-swatch strat"></span>策略</div>
      <div class="item"><span class="line-swatch bh"></span>買進持有</div>
    `;
    wrap.appendChild(equityLegend);
    const equityWrap = document.createElement("div");
    equityWrap.className = "bt-equity-wrap";
    wrap.appendChild(equityWrap);

    const ddH = document.createElement("h4");
    ddH.innerHTML = `回撤%${infoIcon("資產相對「歷史最高點」跌了幾%，越接近0代表越貼近前波高點，數字越負代表曾經套牢越深。")}`;
    wrap.appendChild(ddH);
    const ddWrap = document.createElement("div");
    ddWrap.className = "bt-dd-wrap";
    wrap.appendChild(ddWrap);
    requestAnimationFrame(() => {
      drawEquityCompareChart(equityWrap, data.equity_curve, data.buy_hold_equity_curve, data.initial_capital);
      drawDrawdownChart(ddWrap, data.equity_curve);
    });

    const yearlyReturns = buildYearlyReturns(data.equity_curve, data.initial_capital);
    if (yearlyReturns.length > 1) {
      const yH = document.createElement("h4");
      yH.textContent = "年度報酬";
      wrap.appendChild(yH);
      const yearGrid = document.createElement("div");
      yearGrid.className = "bt-year-grid";
      yearGrid.innerHTML = yearlyReturns.map((y) => `
        <div class="bt-year-item">
          <div class="year">${y.year}</div>
          <div class="pct ${y.pct > 0 ? "up" : y.pct < 0 ? "down" : ""}">${y.pct > 0 ? "+" : ""}${y.pct.toFixed(1)}%</div>
        </div>
      `).join("");
      wrap.appendChild(yearGrid);
    }

    const h2 = document.createElement("h4");
    h2.textContent = `交易紀錄（共 ${data.trades.length} 筆）`;
    wrap.appendChild(h2);
    if (!data.trades.length) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = "回測期間內沒有出現進出場訊號";
      wrap.appendChild(empty);
    } else {
      const table = document.createElement("table");
      table.innerHTML = `
        <thead><tr><th>買進日</th><th>買進價</th><th>賣出日</th><th>賣出價</th><th>報酬率</th></tr></thead>
        <tbody>
          ${[...data.trades].reverse().map((t) => `
            <tr>
              <td>${escapeHtml(t.buy_date)}</td>
              <td>${fmtNum(t.buy_price, 2)}</td>
              <td>${escapeHtml(t.sell_date)}</td>
              <td>${fmtNum(t.sell_price, 2)}</td>
              <td class="${t.return_pct > 0 ? "up" : t.return_pct < 0 ? "down" : ""}">${t.return_pct > 0 ? "+" : ""}${t.return_pct}%</td>
            </tr>
          `).join("")}
        </tbody>
      `;
      wrap.appendChild(table);
    }

    const disclaimer = document.createElement("p");
    disclaimer.className = "disclaimer";
    disclaimer.textContent = "回測未考慮實際成交量能否吃單、除權息調整、融資融券等因素，僅為策略邏輯的歷史參考，不構成投資建議。";
    wrap.appendChild(disclaimer);

    return wrap;
  }

  function wireBacktestContainer(container) {
    const updateParamFields = () => {
      const strategy = container.querySelector("#btStrategy").value;
      container.querySelector("#btParamFields").innerHTML = backtestFieldsHtml(strategy);
    };
    updateParamFields();
    container.querySelector("#btStrategy").addEventListener("change", updateParamFields);

    const updateRangeField = () => {
      const timeframe = container.querySelector("#btTimeframe").value;
      container.querySelector("#btRangeField").innerHTML = backtestRangeFieldHtml(timeframe);
    };
    updateRangeField();
    container.querySelector("#btTimeframe").addEventListener("change", updateRangeField);

    const collectStrategyParams = (strategy, target) => {
      if (strategy === "ma_cross") {
        target.set("short_period", container.querySelector("#btShortPeriod").value);
        target.set("long_period", container.querySelector("#btLongPeriod").value);
      } else if (strategy === "bollinger") {
        target.set("boll_period", container.querySelector("#btBollPeriod").value);
        target.set("boll_k", container.querySelector("#btBollK").value);
      } else if (strategy === "breakout") {
        target.set("breakout_period", container.querySelector("#btBreakoutPeriod").value);
      } else if (strategy === "macd") {
        target.set("macd_fast", container.querySelector("#btMacdFast").value);
        target.set("macd_slow", container.querySelector("#btMacdSlow").value);
        target.set("macd_signal", container.querySelector("#btMacdSignal").value);
      } else if (strategy === "kd") {
        target.set("kd_period", container.querySelector("#btKdPeriod").value);
        target.set("kd_oversold", container.querySelector("#btKdOversold").value);
        target.set("kd_overbought", container.querySelector("#btKdOverbought").value);
      } else if (strategy === "rsi") {
        target.set("rsi_period", container.querySelector("#btRsiPeriod").value);
        target.set("rsi_buy", container.querySelector("#btRsiBuy").value);
        target.set("rsi_sell", container.querySelector("#btRsiSell").value);
      } else {
        target.set("boll_period", container.querySelector("#btTrendBollPeriod").value);
        target.set("boll_k", container.querySelector("#btTrendBollK").value);
        target.set("trend_days", container.querySelector("#btTrendDays").value);
        target.set("flat_slope_pct", container.querySelector("#btFlatSlope").value);
      }
    };

    const collectRangeParams = (target) => {
      const timeframe = container.querySelector("#btTimeframe").value;
      if (timeframe === "daily") {
        target.set("months", container.querySelector("#btMonths").value);
      } else {
        target.set("days", container.querySelector("#btDays").value);
      }
    };

    const runFullBacktest = async () => {
      const resultsEl = container.querySelector("#btResults");
      const strategy = container.querySelector("#btStrategy").value;
      const timeframe = container.querySelector("#btTimeframe").value;
      const params = new URLSearchParams({
        code: state.selectedCode,
        strategy,
        timeframe,
        initial_capital: container.querySelector("#btCapital").value,
        include_fee: container.querySelector("#btFee").checked ? "1" : "0",
      });
      collectRangeParams(params);
      collectStrategyParams(strategy, params);
      resultsEl.innerHTML = `<p class="empty"><span class="spinner"></span>回測執行中…</p>`;
      try {
        const res = await fetch(`/api/backtest?${params.toString()}`);
        const data = await res.json();
        if (modalBody.firstElementChild !== container) return; // 使用者已關閉或切換
        if (data.error) {
          resultsEl.innerHTML = `<p class="empty">${escapeHtml(data.error)}</p>`;
          return;
        }
        resultsEl.innerHTML = "";
        resultsEl.appendChild(buildBacktestResults(data));
      } catch (err) {
        console.error(err);
        if (modalBody.firstElementChild === container) {
          resultsEl.innerHTML = `<p class="empty">回測失敗，請稍後再試</p>`;
        }
      }
    };
    container.querySelector("#btRunBtn").addEventListener("click", runFullBacktest);

    container.querySelector("#btCompareBtn").addEventListener("click", async () => {
      const resultsEl = container.querySelector("#btResults");
      const timeframe = container.querySelector("#btTimeframe").value;
      const params = new URLSearchParams({
        code: state.selectedCode,
        timeframe,
        initial_capital: container.querySelector("#btCapital").value,
        include_fee: container.querySelector("#btFee").checked ? "1" : "0",
      });
      collectRangeParams(params);
      resultsEl.innerHTML = `<p class="empty"><span class="spinner"></span>比較六種策略中…（要跑六次回測，稍等一下）</p>`;
      try {
        const res = await fetch(`/api/backtest_compare?${params.toString()}`);
        const data = await res.json();
        if (modalBody.firstElementChild !== container) return;
        if (data.error) {
          resultsEl.innerHTML = `<p class="empty">${escapeHtml(data.error)}</p>`;
          return;
        }
        resultsEl.innerHTML = "";
        resultsEl.appendChild(buildCompareTable(data, (strategy) => {
          container.querySelector("#btStrategy").value = strategy;
          updateParamFields();
          runFullBacktest();
        }));
      } catch (err) {
        console.error(err);
        if (modalBody.firstElementChild === container) {
          resultsEl.innerHTML = `<p class="empty">比較失敗，請稍後再試</p>`;
        }
      }
    });

    container.querySelector("#btLiveBtn").addEventListener("click", async () => {
      const liveEl = container.querySelector("#btLiveResult");
      const strategy = container.querySelector("#btStrategy").value;
      const timeframe = container.querySelector("#btTimeframe").value;
      const params = new URLSearchParams({ code: state.selectedCode, strategy, timeframe });
      collectRangeParams(params);
      collectStrategyParams(strategy, params);
      liveEl.innerHTML = `<p class="empty"><span class="spinner"></span>即時判斷中…</p>`;
      try {
        const res = await fetch(`/api/backtest_live?${params.toString()}`);
        const data = await res.json();
        if (modalBody.firstElementChild !== container) return;
        if (data.error) {
          liveEl.innerHTML = `<p class="empty">${escapeHtml(data.error)}</p>`;
          return;
        }
        liveEl.innerHTML = "";
        liveEl.appendChild(buildLiveSignalContent(data));
      } catch (err) {
        console.error(err);
        if (modalBody.firstElementChild === container) {
          liveEl.innerHTML = `<p class="empty">即時判斷失敗，請稍後再試</p>`;
        }
      }
    });

    container.querySelector("#btOptimizeBtn").addEventListener("click", async () => {
      const optEl = container.querySelector("#btOptimizeResult");
      const strategy = container.querySelector("#btStrategy").value;
      const timeframe = container.querySelector("#btTimeframe").value;
      const params = new URLSearchParams({
        code: state.selectedCode,
        strategy,
        timeframe,
        initial_capital: container.querySelector("#btCapital").value,
        include_fee: container.querySelector("#btFee").checked ? "1" : "0",
      });
      collectRangeParams(params);
      optEl.innerHTML = `<p class="empty"><span class="spinner"></span>參數優化中…（要跑完一組參數網格，稍等一下）</p>`;
      try {
        const res = await fetch(`/api/backtest_optimize?${params.toString()}`);
        const data = await res.json();
        if (modalBody.firstElementChild !== container) return;
        if (data.error) {
          optEl.innerHTML = `<p class="empty">${escapeHtml(data.error)}</p>`;
          return;
        }
        optEl.innerHTML = "";
        optEl.appendChild(buildOptimizeResultContent(data));
      } catch (err) {
        console.error(err);
        if (modalBody.firstElementChild === container) {
          optEl.innerHTML = `<p class="empty">參數優化失敗，請稍後再試</p>`;
        }
      }
    });
  }

  $("#backtestBtn").addEventListener("click", () => {
    if (state.selectedIsIndex || !state.selectedCode) {
      const container = document.createElement("div");
      container.innerHTML = `<p class="empty">請先從觀察清單、選股結果或漲跌排行點選一檔個股（回測不支援大盤指數）</p>`;
      openModal("策略回測", container);
      return;
    }
    const name = state.selectedName || state.selectedCode;
    const container = buildBacktestContainer();
    openModal(`策略回測：${name}`, container);
    wireBacktestContainer(container);
  });

