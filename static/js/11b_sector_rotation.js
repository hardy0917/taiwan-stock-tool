  // ---------- 產業資金輪動：會動的泡泡圖（資料在 sector_rotation.py） ----------
  // 橫軸＝近 5 天法人買賣超金額、縱軸＝近 5 天漲跌、泡泡大小＝成交值。按播放看資金這 40 天怎麼換位置。
  // 首頁和「產業資金流向」彈窗共用同一套，各自掛一份。
  let rotationPromise = null;
  function fetchRotation() {
    if (!rotationPromise) {
      rotationPromise = fetch("/api/sector_rotation").then((r) => r.json()).catch((err) => { rotationPromise = null; throw err; });
    }
    return rotationPromise;
  }

  const SVG_NS = "http://www.w3.org/2000/svg";
  const svgEl = (tag, attrs = {}, parent) => {
    const el = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    if (parent) parent.appendChild(el);
    return el;
  };
  const sectorShort = (name) => name.replace(/(工)?業$/, "").replace("電腦及週邊設備", "電腦週邊");
  const fmtYi = (v) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${fmtNum(Math.abs(v), Math.abs(v) >= 10 ? 0 : 1)} 億`;
  const ROT_FRAME_MS = 520;
  const ROT_TRAIL = 10;

  function mountRotation(root, { onEmpty } = {}) {
    root.innerHTML = `
      <div class="rot-bar">
        <button type="button" class="rot-play primary" aria-label="播放">▶ 播放</button>
        <input type="range" class="rot-slider" min="0" value="0" step="1" aria-label="日期">
        <span class="rot-date"></span>
        <button type="button" class="ghost rot-table-btn" aria-pressed="false">看表格</button>
      </div>
      <div class="rot-main">
        <div class="rot-plot"><svg class="rot-svg" role="img" aria-label="產業資金輪動泡泡圖"></svg><div class="rot-tip"></div></div>
        <div class="rot-side"></div>
        <div class="rot-table scroll-x" style="display:none"></div>
      </div>
      <div class="rot-detail"></div>`;
    const q = (s) => root.querySelector(s);
    const svg = q(".rot-svg"), plot = q(".rot-plot"), tip = q(".rot-tip"), slider = q(".rot-slider"), playBtn = q(".rot-play");
    let data = null, pos = 0, target = null, playing = false, last = 0, raf = 0, picked = null, hovered = null, shownFrame = -1;
    let W = 0, H = 0, maxX = 1, maxY = 1, maxA = 1, nodes = [], trail = null, selRing = null;
    const PAD = { l: 44, r: 14, t: 14, b: 34 };

    const sx = (v) => {
      const k = Math.sign(v) * Math.min(1, Math.sqrt(Math.abs(v) / maxX));
      return PAD.l + ((k + 1) / 2) * (W - PAD.l - PAD.r);
    };
    const sy = (v) => PAD.t + ((1 - Math.max(-1, Math.min(1, v / maxY))) / 2) * (H - PAD.t - PAD.b);
    const rad = (a) => 4 + Math.sqrt(Math.max(0, a) / maxA) * Math.min(W, H) * 0.095;
    const at = (s, p) => { // 兩天之間用內插，泡泡才會滑過去而不是跳過去
      const i = Math.floor(p), f = p - i, a = s.frames[i], b = s.frames[Math.min(i + 1, s.frames.length - 1)];
      return a.map((v, k) => v + (b[k] - v) * f);
    };
    const tone = (ret) => (ret > 0.3 ? "var(--up)" : ret < -0.3 ? "var(--down)" : "var(--text-muted)");

    function build() {
      const box = plot.getBoundingClientRect();
      if (box.width < 50 || !data) return;
      W = box.width; H = box.height;
      svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
      svg.innerHTML = "";
      const x0 = sx(0), y0 = sy(0), grid = svgEl("g", {}, svg);
      let lastX = x0;
      for (const v of [10, 50, 200, 500, 1000, 2000]) {
        if (v > maxX * 0.95) break;
        if (sx(v) - lastX < 34) continue; // 太擠就少標幾個刻度
        lastX = sx(v);
        for (const s of [-1, 1]) {
          const x = sx(v * s);
          svgEl("line", { x1: x, x2: x, y1: PAD.t, y2: H - PAD.b, class: "rot-grid" }, grid);
          svgEl("text", { x, y: H - PAD.b + 14, class: "rot-tick", "text-anchor": "middle" }, grid).textContent = `${s > 0 ? "+" : "−"}${v}`;
        }
      }
      const stepY = maxY > 24 ? 10 : maxY > 12 ? 5 : 3;
      for (let v = stepY; v < maxY; v += stepY) {
        for (const s of [-1, 1]) {
          svgEl("line", { x1: PAD.l, x2: W - PAD.r, y1: sy(v * s), y2: sy(v * s), class: "rot-grid" }, grid);
          svgEl("text", { x: PAD.l - 6, y: sy(v * s) + 3, class: "rot-tick", "text-anchor": "end" }, grid).textContent = `${s > 0 ? "+" : "−"}${v}%`;
        }
      }
      svgEl("line", { x1: x0, x2: x0, y1: PAD.t, y2: H - PAD.b, class: "rot-axis" }, grid);
      svgEl("line", { x1: PAD.l, x2: W - PAD.r, y1: y0, y2: y0, class: "rot-axis" }, grid);
      svgEl("text", { x: PAD.l - 6, y: y0 + 3, class: "rot-tick", "text-anchor": "end" }, grid).textContent = "0";
      svgEl("text", { x: (W + PAD.l - PAD.r) / 2, y: H - 5, class: "rot-tick", "text-anchor": "middle" }, grid)
        .textContent = "← 法人賣超　　近 5 天買賣超（億元）　　法人買超 →";
      const corner = (x, y, anchor, text) => { svgEl("text", { x, y, class: "rot-corner", "text-anchor": anchor }, grid).textContent = text; };
      corner(W - PAD.r - 6, PAD.t + 14, "end", "資金推升：法人買、股價漲");
      corner(PAD.l + 6, PAD.t + 14, "start", "法人賣、股價漲");
      corner(W - PAD.r - 6, H - PAD.b - 8, "end", "法人買、股價跌");
      corner(PAD.l + 6, H - PAD.b - 8, "start", "資金撤出：法人賣、股價跌");

      trail = svgEl("g", {}, svg);
      const bubbles = svgEl("g", {}, svg), labels = svgEl("g", { "pointer-events": "none" }, svg);
      nodes = data.sectors.map((s) => { // 資料已依成交值由大到小排，小泡泡後畫、疊在上面才點得到
        const c = svgEl("circle", { class: "rot-bubble" }, bubbles);
        const t = svgEl("text", { class: "rot-label", "text-anchor": "middle" }, labels);
        t.textContent = sectorShort(s.name);
        c.addEventListener("pointerenter", () => { hovered = s; render(); });
        c.addEventListener("pointerleave", () => { hovered = null; tip.style.display = "none"; render(); });
        c.addEventListener("click", () => { picked = picked === s ? null : s; render(); renderDetail(); renderSide(true); });
        return { s, c, t, w: sectorShort(s.name).length * 11.5 + 4 };
      });
      selRing = svgEl("circle", { class: "rot-ring", "pointer-events": "none" }, svg);
      shownFrame = -1;
      render();
    }

    function render() {
      if (!nodes.length) return;
      const focus = hovered || picked, taken = [];
      for (const n of nodes) {
        const [net, ret, amt] = at(n.s, pos);
        n.x = sx(net); n.y = sy(ret); n.r = rad(amt); n.net = net; n.ret = ret; n.amt = amt;
        n.c.setAttribute("cx", n.x); n.c.setAttribute("cy", n.y); n.c.setAttribute("r", n.r);
        n.c.style.fill = tone(ret);
        n.c.classList.toggle("dim", !!focus && focus !== n.s);
      }
      // 名稱只標放得下的：正在看的那個優先，其他依泡泡大小，互相重疊的就先不標
      const order = [...nodes].sort((a, b) => (b.s === focus) - (a.s === focus) || b.r - a.r);
      for (const n of order) {
        const inside = n.r > n.w / 2 + 2, y = inside ? n.y + 4 : n.y - n.r - 4;
        const x = Math.max(PAD.l + n.w / 2, Math.min(W - PAD.r - n.w / 2, n.x));
        const b = { x1: x - n.w / 2, x2: x + n.w / 2, y1: y - 11, y2: y + 3 };
        const show = n.s === focus || (n.r > 6.5 && b.y1 > 2 && !taken.some((o) => b.x1 < o.x2 && b.x2 > o.x1 && b.y1 < o.y2 && b.y2 > o.y1));
        n.t.style.opacity = show ? (focus && n.s !== focus ? 0.35 : 1) : 0;
        n.t.setAttribute("x", x); n.t.setAttribute("y", y);
        if (show) taken.push(b);
      }
      trail.innerHTML = "";
      const f = nodes.find((n) => n.s === focus);
      selRing.style.display = f ? "" : "none";
      if (f) {
        for (const [k, v] of [["cx", f.x], ["cy", f.y], ["r", f.r + 2]]) selRing.setAttribute(k, v);
        const pts = [];
        for (let i = Math.max(0, Math.floor(pos) - ROT_TRAIL); i <= Math.floor(pos); i++) pts.push(f.s.frames[i]);
        svgEl("polyline", { class: "rot-trail", points: [...pts.map((p) => `${sx(p[0])},${sy(p[1])}`), `${f.x},${f.y}`].join(" ") }, trail);
        pts.forEach((p, i) => svgEl("circle", { class: "rot-trail-dot", cx: sx(p[0]), cy: sy(p[1]), r: 1.5 + (i / pts.length) * 2 }, trail));
      }
      if (hovered && f) showTip(f);
      const frame = Math.round(pos);
      if (frame !== shownFrame) {
        shownFrame = frame;
        slider.value = frame;
        q(".rot-date").textContent = data.dates[frame].slice(5).replace("-", "/");
        slider.setAttribute("aria-valuetext", data.dates[frame]);
        renderSide();
        if (q(".rot-table").style.display !== "none") renderTable();
      }
    }

    function showTip(n) {
      tip.innerHTML = "";
      tip.appendChild(make("div", "t", n.s.name));
      for (const [k, v, cls] of [["近 5 天法人", fmtYi(n.net), directionClass(n.net)], ["近 5 天漲跌", signed(n.ret), directionClass(n.ret)],
        ["平均每天成交", `${fmtNum(n.amt, 0)} 億`, ""]]) {
        const row = make("div", "r");
        row.append(make("span", "k", k), make("b", cls, v));
        tip.appendChild(row);
      }
      tip.style.display = "block";
      const left = n.x + n.r + 10 + tip.offsetWidth > W ? n.x - n.r - 10 - tip.offsetWidth : n.x + n.r + 10;
      tip.style.left = `${Math.max(4, left)}px`;
      tip.style.top = `${Math.max(4, Math.min(H - tip.offsetHeight - 4, n.y - tip.offsetHeight / 2))}px`;
    }

    function renderSide() {
      const side = q(".rot-side"), frame = Math.round(pos);
      const rows = data.sectors.map((s) => ({ s, net: s.frames[frame][0] })).sort((a, b) => b.net - a.net);
      const top = Math.max(1, ...rows.map((r) => Math.abs(r.net)));
      side.innerHTML = "";
      const list = (title, items) => {
        side.appendChild(make("h4", null, title));
        for (const { s, net } of items) {
          const b = make("button", "rot-rank" + (picked === s ? " active" : ""));
          b.type = "button";
          const bar = make("span", `bar ${net >= 0 ? "pos" : "neg"}`);
          bar.style.width = `${Math.max(2, (Math.abs(net) / top) * 100)}%`;
          const track = make("span", "track");
          track.appendChild(bar);
          b.append(make("span", "name", sectorShort(s.name)), track, make("span", "num", fmtYi(net)));
          b.addEventListener("click", () => { picked = picked === s ? null : s; render(); renderSide(); renderDetail(); });
          side.appendChild(b);
        }
      };
      list("資金流入", rows.filter((r) => r.net > 0).slice(0, 5));
      list("資金流出", rows.filter((r) => r.net < 0).slice(-5).reverse());
    }

    function renderDetail() {
      const box = q(".rot-detail");
      box.innerHTML = "";
      if (!picked) {
        box.appendChild(make("span", "muted", "點泡泡或右邊的產業，看它最近 10 天怎麼移動、法人在買賣哪些股票。"));
        return;
      }
      const f = picked.frames[picked.frames.length - 1];
      box.append(make("b", null, picked.name), make("span", "muted", `佔大盤成交 ${fmtNum(f[3], 1)}%`));
      const stocks = (label, arr) => {
        if (!arr.length) return;
        box.appendChild(make("span", "muted", label));
        for (const x of arr) {
          const b = make("button", "stock-tag", `${x.name} ${fmtYi(x.net)}`);
          b.type = "button";
          b.addEventListener("click", () => selectStock(x.code, x.name));
          box.appendChild(b);
        }
      };
      stocks("近 5 天法人買最多", picked.buy);
      stocks("賣最多", picked.sell);
      const all = make("button", "ghost", "看全部成分股");
      all.type = "button";
      all.addEventListener("click", () => openSectorStocksModal(picked.name));
      box.appendChild(all);
    }

    function renderTable() {
      const box = q(".rot-table"), frame = Math.round(pos);
      const table = make("table", "sig-stats");
      table.innerHTML = "<thead><tr><th>產業</th><th>近 5 天法人（億）</th><th>近 5 天漲跌</th><th>平均每天成交（億）</th><th>佔大盤成交</th></tr></thead>";
      const tb = make("tbody");
      for (const s of [...data.sectors].sort((a, b) => b.frames[frame][0] - a.frames[frame][0])) {
        const [net, ret, amt, share] = s.frames[frame], tr = make("tr");
        tr.append(make("td", null, s.name), make("td", directionClass(net), fmtNum(net, 1)), make("td", directionClass(ret), signed(ret)),
          make("td", null, fmtNum(amt, 0)), make("td", null, `${fmtNum(share, 1)}%`));
        tr.addEventListener("click", () => openSectorStocksModal(s.name));
        tb.appendChild(tr);
      }
      table.appendChild(tb);
      box.innerHTML = "";
      box.appendChild(table);
    }

    function tick(now) {
      raf = 0;
      const dt = Math.min(80, now - last), end = data.dates.length - 1;
      last = now;
      if (playing) {
        pos = Math.min(end, pos + dt / ROT_FRAME_MS);
        if (pos >= end) setPlaying(false);
      } else if (target != null) {
        const d = target - pos;
        pos = Math.abs(d) < 0.02 ? target : pos + d * Math.min(1, dt / 90);
        if (pos === target) target = null;
      }
      render();
      if (playing || target != null) schedule();
    }
    function schedule() { if (!raf) { last = performance.now(); raf = requestAnimationFrame((t) => { last = Math.min(last, t); tick(t); }); } }
    function setPlaying(on) {
      playing = on;
      target = null;
      playBtn.textContent = on ? "❚❚ 暫停" : "▶ 播放";
      playBtn.setAttribute("aria-label", on ? "暫停" : "播放");
      if (on) schedule();
    }
    function play(from) { pos = from; setPlaying(true); }

    playBtn.addEventListener("click", () => {
      if (playing) setPlaying(false);
      else play(pos >= data.dates.length - 1.01 ? 0 : pos);
    });
    slider.addEventListener("input", () => { setPlaying(false); target = Number(slider.value); schedule(); });
    q(".rot-table-btn").addEventListener("click", (e) => {
      const on = q(".rot-table").style.display === "none";
      q(".rot-table").style.display = on ? "" : "none";
      plot.style.display = on ? "none" : "";
      q(".rot-side").style.display = on ? "none" : "";
      e.currentTarget.textContent = on ? "看泡泡圖" : "看表格";
      e.currentTarget.setAttribute("aria-pressed", String(on));
      if (on) renderTable(); else build();
    });
    let sizeTimer = null;
    new ResizeObserver(() => { clearTimeout(sizeTimer); sizeTimer = setTimeout(() => { if (plot.clientWidth !== Math.round(W) || plot.clientHeight !== Math.round(H)) build(); }, 60); }).observe(plot);

    fetchRotation().then((d) => {
      if (!d.dates?.length) { onEmpty?.(); return; }
      data = d;
      const xs = [], ys = [];
      for (const s of d.sectors) for (const f of s.frames) { xs.push(Math.abs(f[0])); if (f[2] > 3) ys.push(Math.abs(f[1])); maxA = Math.max(maxA, f[2]); }
      const pct = (a, p) => a.sort((m, n) => m - n)[Math.floor(a.length * p)] || 1;
      maxX = Math.max(50, pct(xs, 0.995));
      maxY = Math.max(6, pct(ys, 0.98)); // 超過的貼在邊上，不讓一兩個極端值把其他產業擠成一團
      const end = d.dates.length - 1;
      slider.max = end;
      pos = end;
      build();
      renderDetail();
      // 第一次打開先自動播最近兩週，一眼看出這是會動的；系統設定「減少動態效果」的人不播
      if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) play(Math.max(0, end - 10));
    }).catch((err) => { console.error("rotation failed", err); onEmpty?.(); });
  }

  // ---------- 首頁：資金輪動 ↔ 熱力圖 ----------
  let homeSectorView = "rotation";
  let homeRotationMounted = false;
  try { homeSectorView = localStorage.getItem("homeSectorView") || "rotation"; } catch { /* 無痕模式 */ }

  function showHomeSectorView(view, save) {
    homeSectorView = view;
    if (save) { try { localStorage.setItem("homeSectorView", view); } catch { /* 無痕模式 */ } }
    const rot = view === "rotation";
    $("#homeRotation").style.display = rot ? "" : "none";
    $("#homeTreemapView").style.display = rot ? "none" : "";
    $("#homeViewRotation").classList.toggle("active", rot);
    $("#homeViewTreemap").classList.toggle("active", !rot);
    $("#homeSectorHint").textContent = rot ? "越右邊＝法人買越多，越上面＝漲越多，泡泡越大＝成交越熱" : "面積＝成交值，顏色＝漲跌幅，點格子看成分股";
    if (rot && !homeRotationMounted) {
      homeRotationMounted = true;
      mountRotation($("#homeRotation"), {
        onEmpty: () => { // 還沒有籌碼雷達的資料庫：改用熱力圖，並說明怎麼打開這個功能
          $("#homeViewRotation").disabled = true;
          $("#homeViewRotation").title = "要先到「籌碼 → 隔日沖分點」按一次更新資料，才有產業資金輪動";
          showHomeSectorView("treemap", false);
        },
      });
    }
    if (!rot) loadHomeTreemap();
  }
  $("#homeViewRotation").addEventListener("click", () => showHomeSectorView("rotation", true));
  $("#homeViewTreemap").addEventListener("click", () => showHomeSectorView("treemap", true));

