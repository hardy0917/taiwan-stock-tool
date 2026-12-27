  // ---------- 個股籌碼分析（三大法人買賣超歷史 + 融資融券 + 價籌背離判斷） ----------
  const CHIPS_DAYS_OPTIONS = [
    { days: 5, label: "5日（極短線）" },
    { days: 10, label: "10日（短線）" },
    { days: 20, label: "20日（預設）" },
    { days: 40, label: "40日（中線）" },
    { days: 60, label: "60日（長線）" },
  ];
  let chipsDays = 20;
  let chipsCurrentCode = null;
  let chipsCurrentName = null;

  function fmtLots(n) {
    if (n === null || n === undefined || Number.isNaN(n)) return "-";
    return `${n > 0 ? "+" : ""}${n.toLocaleString("zh-TW")}`;
  }

  function buildChipsDaysSelector() {
    const row = make("div", "chips-days-selector");
    for (const { days, label } of CHIPS_DAYS_OPTIONS) {
      const btn = make("button");
      btn.type = "button";
      btn.textContent = label;
      btn.className = days === chipsDays ? "active" : "";
      btn.addEventListener("click", () => {
        if (chipsDays === days) return;
        chipsDays = days;
        loadChips(chipsCurrentCode, chipsCurrentName);
      });
      row.appendChild(btn);
    }
    return row;
  }

  function buildChipsContent(data, name) {
    const wrap = make("div", "fundamentals-modal chips-modal");
    wrap.appendChild(buildChipsDaysSelector());

    const div = data.divergence;
    if (div && !div.error) {
      const banner = make("div", `verdict-banner ${div.verdict}`, `${div.verdict_label}（${escapeHtml(div.period_from)} ~ ${escapeHtml(div.period_to)}，共 ${div.days} 個交易日）`);
      wrap.appendChild(banner);

      const thresholdNote = make("p", "note");
      thresholdNote.style.margin = "4px 0 10px";
      thresholdNote.textContent = `本次判斷門檻（隨天數自動調整）：股價變動 ±${fmtNum(div.price_threshold_pct)}%・籌碼佔量比 ±${fmtNum(div.chip_threshold_pct)}%`;
      wrap.appendChild(thresholdNote);

      wrap.appendChild(refGrid([
        ["股價變動%", `${div.price_change_pct > 0 ? "+" : ""}${fmtNum(div.price_change_pct)}%`],
        ["三大法人合計買賣超(張)", fmtLots(div.total_net_lots)],
        ["外資買賣超(張)", fmtLots(div.foreign_net_lots)],
        ["投信買賣超(張)", fmtLots(div.trust_net_lots)],
        ["自營商買賣超(張)", fmtLots(div.dealer_net_lots)],
        ["籌碼佔期間成交量比", `${div.chip_bias_pct > 0 ? "+" : ""}${fmtNum(div.chip_bias_pct)}%`],
      ]));
    } else if (div && div.error) {
      wrap.appendChild(make("p", "note", `背離判斷暫時無法計算：${div.error}`));
    }

    const margin = data.margin;
    if (margin) {
      wrap.appendChild(make("h4", null, "融資融券（最新交易日）"));
      const usageValue = (pct) => pct == null ? "-" : `${pct}%`;
      wrap.appendChild(refGrid([
        ["融資今日餘額(張)", margin.margin_balance != null ? margin.margin_balance.toLocaleString("zh-TW") : "-"],
        ["融資限額(張)", margin.margin_limit != null ? margin.margin_limit.toLocaleString("zh-TW") : "-"],
        ["融資使用率", usageValue(margin.margin_usage_pct)],
        ["融券今日餘額(張)", margin.short_balance != null ? margin.short_balance.toLocaleString("zh-TW") : "-"],
        ["融券限額(張)", margin.short_limit != null ? margin.short_limit.toLocaleString("zh-TW") : "-"],
        ["融券使用率", usageValue(margin.short_usage_pct)],
      ]));
    }

    const marginHistory = data.margin_history || [];
    if (marginHistory.length) {
      wrap.appendChild(make("h4", null, "融資融券每日增減（單位：張，由舊到新）"));
      const mTable = make("table");
      const mThead = make("thead");
      mThead.innerHTML = `<tr><th style="text-align:left">日期</th><th>融資餘額</th><th>融資增減</th><th>融券餘額</th><th>融券增減</th></tr>`;
      mTable.appendChild(mThead);
      const mTbody = make("tbody");
      for (const h of [...marginHistory].reverse()) {
        const tr = make("tr");
        tr.appendChild(textCell(h.date, true));

        for (const [balance, change] of [[h.margin_balance, h.margin_change], [h.short_balance, h.short_change]]) {
          tr.append(make("td", null, balance != null ? balance.toLocaleString("zh-TW") : "-"), make("td", directionClass(change ?? 0), fmtLots(change)));
        }
        mTbody.appendChild(tr);
      }
      mTable.appendChild(mTbody);
      wrap.appendChild(mTable);
    }

    const history = data.history || [];
    wrap.appendChild(make("h4", null, "三大法人買賣超歷史（單位：張，由舊到新）"));
    if (!history.length) {
      wrap.appendChild(make("p", "empty", "查無資料"));
    } else {
      const table = make("table");
      const thead = make("thead");
      thead.innerHTML = `<tr><th style="text-align:left">日期</th><th>外資</th><th>投信</th><th>自營商</th><th>合計</th></tr>`;
      table.appendChild(thead);
      const tbody = make("tbody");
      for (const h of [...history].reverse()) {
        const tr = make("tr");
        tr.appendChild(textCell(h.date, true));
        for (const key of ["foreign_net", "trust_net", "dealer_net", "total_net"]) {
          const td = make("td");
          const lots = h[key] != null ? Math.round(h[key] / 1000) : null;
          td.className = directionClass(lots ?? 0);
          td.textContent = fmtLots(lots);
          tr.appendChild(td);
        }
        tbody.appendChild(tr);
      }
      table.appendChild(tbody);
      wrap.appendChild(table);
    }

    const disclaimer = make("p", "disclaimer", "三大法人買賣超（外資／投信／自營商）是市場上最主流的籌碼指標，但不是「主力」的全部——券商分點進出請看走勢圖上的「🏦 分點籌碼」（每天前 15 大買賣超分點）。背離判斷是對已發生資料的客觀統計比對，不是預測，也不構成投資建議。");
    wrap.appendChild(disclaimer);

    return wrap;
  }

  function loadChips(code, name) {
    chipsCurrentCode = code;
    chipsCurrentName = name;
    const box = make("div");
    openModal(`籌碼分析：${name}`, box);
    loadInto(box, `/api/chips?code=${encodeURIComponent(code)}&days=${chipsDays}`,
      "分析籌碼中…（第一次查某檔股票、或切換到更長的天數，要逐日回溯查詢，可能需要10-30秒；查過的天數之後會秒開）", (d) => buildChipsContent(d, name));
  }

  onStockButton("#chipsBtn", "籌碼分析", loadChips);
