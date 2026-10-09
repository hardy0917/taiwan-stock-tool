  // ---------- screener: 法人／投信連續買超 + 本益比不高 ----------
  const institutionalScreenerBody = $("#institutionalScreenerBody");
  const institutionalScreenerStatus = $("#institutionalScreenerStatus");

  function renderInstitutionalScreenerTable(results) {
    institutionalScreenerBody.innerHTML = "";
    if (!results.length) {
      institutionalScreenerBody.innerHTML = `<tr><td colspan="14" class="empty">目前沒有符合條件的股票</td></tr>`;
      return;
    }
    const entryTypeLabels = { institutional: "三大法人", trust: "投信" };
    for (const r of results) {
      const tr = document.createElement("tr");
      const textCell = (text, alignLeft) => {
        const td = document.createElement("td");
        if (alignLeft) td.style.textAlign = "left";
        td.textContent = text;
        return td;
      };
      tr.appendChild(textCell(r.code, true));
      tr.appendChild(textCell(r.name, true));
      tr.appendChild(textCell(r.industry, true));
      tr.appendChild(textCell(fmtNum(r.close)));
      tr.appendChild(textCell(r.inst_streak_days > 0 ? `${r.inst_streak_days}` : "-"));
      tr.appendChild(textCell(r.inst_streak_net_lots != null ? r.inst_streak_net_lots.toLocaleString("zh-TW") : "-"));
      tr.appendChild(textCell(r.trust_streak_days > 0 ? `${r.trust_streak_days}` : "-"));
      tr.appendChild(textCell(r.trust_streak_net_lots != null ? r.trust_streak_net_lots.toLocaleString("zh-TW") : "-"));
      tr.appendChild(textCell(r.pe_ratio != null ? fmtNum(r.pe_ratio) : "-"));
      tr.appendChild(textCell(r.dividend_yield != null ? `${fmtNum(r.dividend_yield)}%` : "-"));
      const yoyTd = document.createElement("td");
      if (r.revenue_yoy_pct === null || r.revenue_yoy_pct === undefined) {
        yoyTd.textContent = "-";
      } else {
        yoyTd.className = r.revenue_yoy_pct > 0 ? "up" : r.revenue_yoy_pct < 0 ? "down" : "";
        yoyTd.textContent = `${r.revenue_yoy_pct > 0 ? "+" : ""}${r.revenue_yoy_pct.toFixed(1)}%`;
      }
      tr.appendChild(yoyTd);
      tr.appendChild(textCell(r.eps !== null && r.eps !== undefined ? `${fmtNum(r.eps)}（${r.eps_period}）` : "-"));
      tr.appendChild(textCell(r.avg_trade_value_wan != null ? r.avg_trade_value_wan.toLocaleString("zh-TW") : "-"));

      const entryTypeCell = document.createElement("td");
      entryTypeCell.style.textAlign = "left";
      (r.entry_type || []).forEach((t) => {
        const b = document.createElement("span");
        b.className = "badge category-trend";
        b.textContent = entryTypeLabels[t] || t;
        entryTypeCell.appendChild(b);
      });
      tr.appendChild(entryTypeCell);

      tr.addEventListener("click", () => selectStock(r.code, r.name));
      institutionalScreenerBody.appendChild(tr);
    }
  }

  async function runInstitutionalScreener() {
    const minStreakDays = parseInt($("#institutionalMinStreakDays").value, 10) || 3;
    const maxPe = parseFloat($("#institutionalMaxPe").value) || 0;
    const minTradeValueWan = parseFloat($("#institutionalMinTradeValue").value) || 0;
    const btn = $("#runInstitutionalScreenerBtn");
    btn.disabled = true;
    institutionalScreenerStatus.innerHTML = `<span class="spinner"></span>掃描全市場籌碼資料中，首次掃描可能需要 20-40 秒…`;
    institutionalScreenerBody.innerHTML = `<tr><td colspan="14" class="empty">掃描中…</td></tr>`;
    try {
      const res = await fetch(`/api/institutional_screener?min_streak_days=${minStreakDays}&max_pe=${maxPe}&min_trade_value_wan=${minTradeValueWan}`);
      const data = await res.json();
      const results = data.results || [];
      renderInstitutionalScreenerTable(results);
      institutionalScreenerStatus.textContent =
        `掃描 ${data.candidates_scanned} 檔有籌碼資料的股票，符合條件 ${results.length} 檔・更新於 ${data.generated_at}`;
    } catch (err) {
      institutionalScreenerStatus.textContent = "掃描失敗，請稍後再試";
      institutionalScreenerBody.innerHTML = `<tr><td colspan="14" class="empty">掃描失敗</td></tr>`;
      console.error(err);
    } finally {
      btn.disabled = false;
    }
  }

  $("#runInstitutionalScreenerBtn").addEventListener("click", runInstitutionalScreener);

