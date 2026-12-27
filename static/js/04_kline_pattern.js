  // ---------- K棒型態分析（多空型態辨識＋量價分析，個股／指數都支援）----------
  function buildPatternAnalysisContent(data, name) {
    const wrap = make("div", "pattern-modal");

    const note = make("p", "note");
    note.innerHTML =
      `以下是對<strong>${escapeHtml(name)}</strong>最近K線的技術型態辨識與量價分析——全部是對「已經發生的K棒」做客觀分類，` +
      `型態本身在傳統技術分析裡代表什麼意思會如實說明，但<strong>不是對明天走勢的預測</strong>，請自行判斷風險。`;
    wrap.appendChild(note);

    if (data.volume) {
      wrap.appendChild(make("h4", null, "近期量價關係"));
      const v = data.volume;
      wrap.appendChild(refGrid([
        ["量價分類", escapeHtml(v.label)],
        ["近5日漲跌", `${v.price_chg_5_pct > 0 ? "+" : ""}${v.price_chg_5_pct}%`],
        ["近5日均量 vs 近20日均量", `${v.vol_ratio_pct > 0 ? "+" : ""}${v.vol_ratio_pct}%（${escapeHtml(v.vol_trend)}）`],
      ]));
      wrap.appendChild(make("p", "note", v.desc));
    }

    wrap.appendChild(make("h4", null, "偵測到的K棒型態（近5個交易日）"));
    if (!data.patterns || !data.patterns.length) {
      wrap.appendChild(make("p", "empty", "近5個交易日沒有偵測到明確定義的型態"));
    } else {
      for (const p of data.patterns) {
        const row = make("div", "candle-pattern-row");
        const dateEl = make("div", "cp-date", p.date);
        const nameEl = make("div", `cp-name ${p.bias}`, p.name);
        const descEl = make("div", "cp-desc", p.desc);
        row.append(dateEl, nameEl, descEl);
        wrap.appendChild(row);
      }
    }

    return wrap;
  }

  // 大盤指數也能看型態，所以不用 onStockButton
  $("#patternAnalysisBtn").addEventListener("click", () => {
    const box = make("div"), isIndex = state.selectedIsIndex, id = isIndex ? state.selectedIndexKey : state.selectedCode;
    if (!id) {
      box.appendChild(make("p", "empty", "請先從觀察清單、選股結果或大盤指數點選一個標的"));
      openModal("K棒型態分析", box);
      return;
    }
    const name = state.selectedName || id;
    openModal(`K棒型態分析：${name}`, box);
    loadInto(box, `/api/pattern_analysis?${isIndex ? "key" : "code"}=${encodeURIComponent(id)}`, "分析K棒型態中…", (d) => buildPatternAnalysisContent(d, name));
  });

