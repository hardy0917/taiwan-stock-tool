  // ---------- 大盤預測（怎麼算在 market_forecast.py，係數和過去成績在 forecast_model.json） ----------
  let forecastData = null;
  const forecastPct = (v) => signed(v, 2);
  const upDown = (v) => (v > 0 ? "up" : v < 0 ? "down" : null);
  const forecastDay = (iso) => `${scanDay(iso)}（${"日一二三四五六"[new Date(`${iso}T00:00:00Z`).getUTCDay()]}）`;
  const forecastWord = (d) => (d.unclear ? "方向不明" : d.pct > 0 ? "偏漲" : "偏跌");

  async function loadMarketForecast() {
    try {
      const d = await (await fetch("/api/market_forecast")).json();
      if (d.error) throw new Error(d.error);
      forecastData = d;
      const box = $("#homeForecast");
      box.innerHTML = "";
      box.append(make("small", null, `${forecastDay(d.target)}大盤預測`));
      if (d.pct == null) box.append(make("b", null, "夜盤開始後才有"));
      else {
        box.append(make("b", d.unclear ? null : upDown(d.pct), `${forecastWord(d)} ${forecastPct(d.pct)}`),
          make("small", null, d.live ? "暫時的，清晨 5 點才算數" : `約 ${fmtNum(d.level, 0)} 點`));
      }
    } catch (err) {
      console.error("loadMarketForecast failed", err);
    }
  }

  function openForecastModal() {
    openModal("大盤預測", $("#forecastCard"), renderForecast);
  }
  $("#navForecastBtn").addEventListener("click", openForecastModal);
  $("#homeForecast").addEventListener("click", openForecastModal);

  // 表格：heads 是欄名，rows 每格可以是文字或 [文字, class]
  function forecastTable(heads, rows) {
    const wrap = make("div", "scroll-x"), table = make("table", "sig-stats"), thead = make("thead"), tb = make("tbody"), hr = make("tr");
    hr.append(...heads.map((h) => make("th", null, h)));
    thead.appendChild(hr);
    for (const cells of rows) {
      const tr = make("tr");
      tr.append(...cells.map((c) => (Array.isArray(c) ? make("td", c[1], c[0]) : make("td", null, c))));
      tb.appendChild(tr);
    }
    table.append(thead, tb);
    wrap.appendChild(table);
    return wrap;
  }

  function renderForecast() {
    const box = $("#forecastBody"), d = forecastData;
    box.innerHTML = "";
    if (!d) {
      box.appendChild(make("div", "empty", "載入中…"));
      loadMarketForecast().then(() => { if (forecastData) renderForecast(); else box.firstChild.textContent = "資料還沒準備好，請稍後再試"; });
      return;
    }
    const top = make("div", "sig-top"), lead = make("p", "sig-summary");
    const say = (text, bold) => lead.appendChild(bold ? make("b", null, text) : document.createTextNode(text));
    const stage = d.stages.find((s) => s.key === d.stage);
    if (stage) {
      say(`${forecastDay(d.target)}加權指數預估 `);
      say(`${forecastPct(d.pct)}，約 ${fmtNum(d.level, 0)} 點`, true);
      say(`。八成機會收在 ${fmtNum(d.low, 0)}～${fmtNum(d.high, 0)}。`);
      if (!d.live) say(d.unclear ? `預估幅度太小，過去這種時候只猜對 ${d.hit}%，不要當成有方向。` : `過去預估幅度差不多大的時候，方向猜對 ${d.hit}%。`);
      top.append(make("span", `sig-chip big ${d.unclear ? "warn" : d.pct > 0 ? "long" : "short"}`, forecastWord(d)), lead);
    } else {
      say(`${forecastDay(d.target)}的預測要等台指期夜盤開始（下午 3 點）才有。`);
      top.append(make("span", "sig-chip big idle", "還沒有"), lead);
    }
    box.appendChild(top);
    if (d.note) box.appendChild(make("p", "scan-warn", d.note));
    if (d.actual) box.appendChild(make("p", "sig-note", `${d.actual.done ? "實際收盤" : "現在"} ${fmtNum(d.actual.price, 0)} 點，${forecastPct(d.actual.pct)}。`));

    const seen = [];
    if (stage && stage.key !== "us") seen.push([`${stage.name.replace("收盤", d.live ? "" : "收盤")}（${d.at}）`, d.x]);
    for (const u of d.us || []) seen.push([`${u.name}（${scanDay(u.day)} 收盤）`, u.pct]);
    if (seen.length) box.append(make("h4", null, "看了什麼"), forecastTable(["", "漲跌"], seen.map(([name, v]) => [name, [forecastPct(v), upDown(v)]])),
      make("p", "sig-note muted", stage && stage.key !== "us" ? "只用台指期算。美股列出來給你對照，它的漲跌期貨已經反映了，加進去沒有更準。" : "三個美股一起算。"));

    box.append(make("h4", null, "過去準不準"),
      forecastTable(["什麼時候、看什麼", ...d.stages[0].record.map((r) => r.period)], [
        ...d.stages.map((s) => [`${s.when}，${s.name}`, ...s.record.map((r) => [`${fmtNum(r.hit, 1)}%`, s.key === d.stage ? "strong" : null])]),
        ["每天都猜漲", ...d.stages[1].record.map((r) => `${fmtNum(r.up, 1)}%`)],
      ]),
      make("p", "sig-note muted", "數字是猜對漲跌方向的比例。算法只看前兩段決定，最後一段定案後才拿出來考。"),
      make("p", "scan-warn", "猜得準，不等於可以拿來賺錢。期貨 8:45 一開盤，價格就已經反映了這些消息；照著清晨的預測在開盤買賣、收盤出場，過去平均每天是小賠。適合拿來做開盤前的心理準備，不適合拿來當沖。"));

    if (d.history.length) {
      const right = (k) => { const x = d.history.filter((r) => r[k] != null); return `${x.filter((r) => (r[k] > 0) === (r.real > 0)).length}／${x.length} 天`; };
      const cell = (r, k) => (r[k] == null ? "—" : [`${forecastPct(r[k])} ${(r[k] > 0) === (r.real > 0) ? "✓" : "✗"}`, (r[k] > 0) === (r.real > 0) ? null : "muted"]);
      box.append(make("h4", null, "最近 10 天"),
        forecastTable(["日期", "清晨預估", "8:45 預估", "實際"], d.history.slice(-10).reverse().map((r) => [scanDay(r.date), cell(r, "night"), cell(r, "open"), [forecastPct(r.real), upDown(r.real)]])),
        make("p", "sig-note muted", `最近 ${d.history.length} 個交易日，清晨猜對 ${right("night")}，8:45 猜對 ${right("open")}。每天傍晚補上當天結果。`));
    }

    if (d.ranges.length) {
      const at = (p) => fmtNum(d.base.close * (1 + p / 100), 0);
      box.append(make("h4", null, "再往後看"),
        forecastTable(["", "可能落在", "過去真的落在裡面"], d.ranges.map((r) => [`${r.days} 個交易日後`, `${at(r.low)}～${at(r.high)}（${signed(r.low, 1)}～${signed(r.high, 1)}）`, `${r.cover}%`])),
        make("p", "sig-note muted", `從 ${scanDay(d.base.date)} 收盤 ${fmtNum(d.base.close, 0)} 點算起。這麼遠的漲跌方向猜不準，所以只給範圍；範圍寬代表最近波動大。`));
    }

    if (d.kronos) {
      const more = make("details"), k = d.kronos;
      more.append(make("summary", null, "Kronos 模型（看 K 線的 AI）測過了，沒有用它"), ...k.text.map((t) => make("p", "sig-note", t)),
        forecastTable([`${k.period} 猜對方向`, "Kronos 原版", "用台股再訓練", "每天都猜漲"], k.rows.map((r) => [`${r.days} 個交易日後`, ...[r.original, r.tuned, r.up].map((v) => `${fmtNum(v, 1)}%`)])));
      box.appendChild(more);
    }
  }
