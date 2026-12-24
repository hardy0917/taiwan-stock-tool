  // ---------- 個股量化評估（全市場排名 + 風險 + 未來波動區間，每一項都附歷史驗證；計算在 radar/quant.py） ----------
  const pctText = (x, digits = 1) => (x == null ? "-" : `${x > 0 ? "+" : ""}${(x * 100).toFixed(digits)}%`);
  const quintile = (r) => Math.min(5, Math.max(1, Math.ceil(r * 5)));

  function quantTile(label, value, note) {
    return `<div class="ref-item"><div class="label">${escapeHtml(label)}</div><div class="value">${escapeHtml(value)}</div>`
      + (note ? `<div class="label">${escapeHtml(note)}</div>` : "") + `</div>`;
  }

  function quantMeter(r) {
    if (r == null) return `<span class="flat">資料不足</span>`;
    return `<span class="quant-meter"><i style="width:${(r * 100).toFixed(0)}%"></i></span> ${Math.round(r * 100)}`;
  }

  function quantRawText(dim, raw) {
    if (dim === "動能") return `20日 ${pctText(raw.mom20)}、60日 ${pctText(raw.mom60)}`;
    if (dim === "趨勢位置") return `離60日高 ${pctText(raw.high60)}、離月線 ${pctText(raw.ma20gap)}`;
    if (dim === "資金關注") return `日均 ${(raw.amt / 1e8).toFixed(raw.amt >= 1e9 ? 0 : 1)} 億、量比 ${raw.volr == null ? "-" : raw.volr.toFixed(2)}`;
    return raw.finuse == null ? "沒有融資資料" : `融資使用率 ${(raw.finuse * 100).toFixed(1)}%`;
  }

  function quantVerdict(q) {
    const score = q.rank["綜合"], v = q.valid["綜合"];
    if (!q.uni) return "這檔成交太少或上市未滿 60 個交易日，不在統計母體裡，只列出風險數字。";
    if (score == null) return "這檔沒有融資資料，四個面向湊不齊，不算綜合分數。";
    const k = quintile(score), g = v.groups[k - 1];
    const head = `綜合分數 ${Math.round(score * 100)}（${q.universe} 檔裡的第 ${k} 組，5 最高）。`;
    if (v.t == null || g.ex == null) return `${head}資料天數還不夠，這個分數沒有驗證過，只能當排名看。`;
    return `${head}過去在這一組的股票，之後 ${q.hold} 天平均比同期全部股票${g.ex >= 0 ? "多" : "少"} ${Math.abs(g.ex * 100).toFixed(1)}%，`
      + `${(g.win * 100).toFixed(0)}% 的股票贏過平均（隨便挑一檔是 ${(q.base_win * 100).toFixed(0)}%）。`
      + (v.sig ? "高分組和低分組的差距在統計上顯著，但資料期間短，仍要保守看待。"
        : `高分組和低分組的差距在統計上不顯著（只有 ${v.periods} 段資料），請當成現況排名，不要當成預測。`);
  }

  function buildQuantContent(q) {
    const r = q.risk, close = q.close;
    const wrap = document.createElement("div");
    wrap.className = "fundamentals-modal quant-modal";
    const range = (h) => {
      const m = q.range[String(h)], s = r.vol_d == null ? null : r.vol_d * Math.sqrt(h);
      return s == null || !m.ok ? "-" : `${fmtNum(close * (1 + m.lo * s))} ～ ${fmtNum(close * (1 + m.hi * s))}`;
    };
    const cover = (h) => { const c = q.range[String(h)].coverage; return c == null ? "資料不足" : `${(c * 100).toFixed(0)}%`; };
    const rangeOk = q.range["5"].ok && q.range["20"].ok;
    const dimRows = [...Object.keys(q.dims), "綜合"].map((d) => {
      const rk = q.rank[d], v = q.valid[d], g = rk == null ? null : v.groups[quintile(rk) - 1];
      return `<tr><td>${d}${q.dims[d] ? `<div class="quant-sub">${escapeHtml(q.dims[d])}</div>` : ""}</td><td>${quantMeter(rk)}</td>`
        + `<td>${d === "綜合" ? "四項平均後再排名" : escapeHtml(quantRawText(d, q.raw))}</td>`
        + `<td class="num ${g ? directionClass(g.ex) : ""}">${g ? pctText(g.ex) : "-"}</td><td class="num">${g && g.win != null ? (g.win * 100).toFixed(0) + "%" : "-"}</td>`
        + `<td>${v.t == null ? "資料不足" : `${v.sig ? "✔ 有顯著差異" : "✕ 不顯著"}<div class="quant-sub">t=${v.t.toFixed(2)}，${v.periods} 段</div>`}</td></tr>`;
    }).join("");
    const valueRows = q.value.map((x) => `<tr><td>${x.key}</td><td>${quantMeter(x.pct)}</td><td class="num">${x.value == null ? "-" : fmtNum(x.value) + (/率/.test(x.key) ? "%" : "")}</td></tr>`).join("");
    const f = q.fib;
    wrap.innerHTML = `
      <p class="note"><strong>${escapeHtml(quantVerdict(q))}</strong></p>
      <h4>四個面向（在全市場的排名，0～100）</h4>
      <div style="overflow-x:auto"><table>
        <thead><tr><th>面向</th><th>排名</th><th>目前數字</th><th class="num">同組之後${q.hold}天<br>超額報酬</th><th class="num">贏過平均<br>的比例</th><th>高分組 vs 低分組</th></tr></thead>
        <tbody>${dimRows}</tbody></table></div>
      <h4>風險</h4>
      <div class="ref-grid">
        ${quantTile("年化波動", r.vol == null ? "-" : (r.vol * 100).toFixed(0) + "%", r.vol == null ? "近 20 日有幾天沒成交，算不出來" : r.vol_rank == null ? "近 20 日" : `比 ${(r.vol_rank * 100).toFixed(0)}% 的股票高`)}
        ${quantTile("Beta", r.beta == null ? "-" : r.beta.toFixed(2), "近 120 日，相對全部股票平均")}
        ${quantTile("最大回落", pctText(r.mdd), "近 120 日")}
        ${quantTile("單日大跌參考", pctText(r.var95), "近 120 日最差 5% 的門檻")}
        ${quantTile("ATR（14日）", r.atr == null ? "-" : (r.atr * 100).toFixed(1) + "%", r.atr == null ? "" : `每天平均振幅約 ${fmtNum(close * r.atr)} 元`)}
      </div>
      <h4>未來價格區間（以八成機率為目標）</h4>
      <div class="ref-grid">
        ${quantTile("5 個交易日", range(5), `以 ${q.date} 收盤 ${fmtNum(close)} 計算`)}
        ${quantTile("20 個交易日", range(20), "沒有方向的意思，只是波動範圍")}
      </div>
      <p class="note">用前半段資料訂的八成區間，拿後半段檢查，實際落在裡面的比例是 5 日 ${cover(5)}、20 日 ${cover(20)}。
        ${rangeOk ? `這是這一頁最可靠的部分：波動高的股票通常會繼續高（20 天後的排名相關 ${fmtNum(q.range.vol_persist)}）。大盤劇烈波動時，會有更多股票跑出區間。`
          : "跟八成差太多的不顯示，等資料累積夠了再看。"}</p>
      <h4>估值與營收（只給排名，沒有歷史資料可以回測，不計入分數）</h4>
      ${q.value.every((x) => x.value == null) ? `<p class="note">這檔沒有資料（證交所這兩份彙總表只有上市公司）。</p>`
        : `<div style="overflow-x:auto"><table><thead><tr><th>項目</th><th>比多少％的上市公司高</th><th class="num">數字</th></tr></thead><tbody>${valueRows}</tbody></table></div>`}
      <h4>費波納契線有沒有用？</h4>
      <p class="note">${!f.fib.n || !f.plain.n ? "資料還不夠測試。" : `測試：60 天內漲過 15% 以上的股票，回檔碰到某個價位（前一天還沒到）後隔天買進、放 5 天。碰到費波納契位（23.6%～78.6%）平均超額 ${pctText(f.fib.ex, 2)}、
        ${(f.fib.win * 100).toFixed(1)}% 贏過平均（${f.fib.n.toLocaleString()} 次）；碰到旁邊的普通價位是 ${pctText(f.plain.ex, 2)}、${(f.plain.win * 100).toFixed(1)}%（${f.plain.n.toLocaleString()} 次）。
        ${Math.abs(f.fib.ex - f.plain.ex) < 0.003 ? "兩邊差不多，可以當看圖的刻度，不適合單獨當買賣理由。" : "兩邊有差距，但還沒扣交易成本，仍要小心解讀。"}`}</p>
      <p class="disclaimer">統計期間 ${q.period[0]} ~ ${q.period[1]}，母體是 20 日均成交額 2,000 萬以上的上市櫃股票；報酬從隔天開盤算起、沒扣交易成本。
        「段」是不重疊的 ${q.hold} 天持有期間有幾個，越少越不可靠（融資資料比較短，所以「籌碼穩定」和「綜合」的段數少很多）；
        因子也是看過這段資料才選的，所以就算「有顯著差異」也可能偏樂觀，換一種行情不一定成立。
        排名是相對其他股票，不是漲跌預測，也不構成投資建議。</p>`;
    return wrap;
  }

  async function openQuant(code, name) {
    const container = document.createElement("div");
    container.innerHTML = `<p class="empty"><span class="spinner"></span>載入中…</p>`;
    openModal(`量化評估：${name}`, container);
    const show = (el) => { if (modalBody.firstElementChild === container) container.replaceChildren(el); };
    const message = (text) => { const p = document.createElement("p"); p.className = "empty"; p.textContent = text; return p; };
    try {
      const res = await fetch(`/radar/api/quant?code=${encodeURIComponent(code)}`);
      const data = await res.json();
      show(data.ok ? buildQuantContent(data) : message(data.error || "載入失敗，請稍後再試"));
    } catch (err) {
      console.error(err);
      show(message("載入失敗，請稍後再試"));
    }
  }

  $("#quantBtn").addEventListener("click", () => {
    if (state.selectedIsIndex || !state.selectedCode) {
      const p = document.createElement("div");
      p.innerHTML = `<p class="empty">請先點選一檔個股（不支援大盤指數）</p>`;
      openModal("量化評估", p);
      return;
    }
    openQuant(state.selectedCode, state.selectedName || state.selectedCode);
  });

