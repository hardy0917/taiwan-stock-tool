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
      const tr = make("tr");
      tr.append(textCell(r.code, true), textCell(r.name, true), textCell(r.industry, true), textCell(fmtNum(r.close)),
        textCell(r.inst_streak_days > 0 ? `${r.inst_streak_days}` : "-"),
        textCell(r.inst_streak_net_lots != null ? r.inst_streak_net_lots.toLocaleString("zh-TW") : "-"),
        textCell(r.trust_streak_days > 0 ? `${r.trust_streak_days}` : "-"),
        textCell(r.trust_streak_net_lots != null ? r.trust_streak_net_lots.toLocaleString("zh-TW") : "-"),
        textCell(r.pe_ratio != null ? fmtNum(r.pe_ratio) : "-"),
        textCell(r.dividend_yield != null ? `${fmtNum(r.dividend_yield)}%` : "-"));
      const yoyTd = make("td");
      if (r.revenue_yoy_pct === null || r.revenue_yoy_pct === undefined) {
        yoyTd.textContent = "-";
      } else {
        yoyTd.className = r.revenue_yoy_pct > 0 ? "up" : r.revenue_yoy_pct < 0 ? "down" : "";
        yoyTd.textContent = `${r.revenue_yoy_pct > 0 ? "+" : ""}${r.revenue_yoy_pct.toFixed(1)}%`;
      }
      tr.append(yoyTd, textCell(r.eps !== null && r.eps !== undefined ? `${fmtNum(r.eps)}（${r.eps_period}）` : "-"),
        textCell(r.avg_trade_value_wan != null ? r.avg_trade_value_wan.toLocaleString("zh-TW") : "-"));

      const entryTypeCell = make("td");
      entryTypeCell.style.textAlign = "left";
      (r.entry_type || []).forEach((t) => {
        entryTypeCell.appendChild(make("span", "badge category-trend", entryTypeLabels[t] || t));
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

