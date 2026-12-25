  // ---------- 重點新聞（過濾、合併、分類在 key_news.py） ----------
  const NEWS_TONES = { "1": { text: "利多", cls: "up" }, "-1": { text: "利空", cls: "down" }, "0": { text: "中性", cls: "flat" } };
  let keyNews = null;
  let newsFilter = "all";

  function newsAgo(ts) {
    const min = Math.max(1, Math.round((Date.now() / 1000 - ts) / 60));
    return min < 60 ? `${min} 分鐘前` : min < 1440 ? `${Math.round(min / 60)} 小時前` : `${Math.round(min / 1440)} 天前`;
  }

  function newsItem(n, { stocks = true } = {}) {
    const li = make("li");
    const row = make("a", "kn-row");
    if (/^https:\/\//.test(n.link)) row.href = n.link;
    row.target = "_blank";
    row.rel = "noopener noreferrer";
    const tone = NEWS_TONES[n.tone];
    row.append(make("span", `kn-tone ${tone.cls}`, tone.text), make("span", "kn-title", n.title));
    const meta = make("div", "kn-meta");
    meta.appendChild(make("span", "kn-topic", n.topic));
    if (stocks) {
      for (const s of n.stocks) {
        const b = make("button", "stock-tag", s.name);
        b.type = "button";
        b.title = `看 ${s.name}（${s.code}）的走勢圖和進出場訊號`;
        b.addEventListener("click", () => selectStock(s.code, s.name));
        meta.appendChild(b);
      }
    }
    meta.appendChild(make("span", null, `${n.sources.length > 1 ? `${n.sources.length} 家媒體都在報` : n.source}・${newsAgo(n.ts)}`));
    li.append(row, meta);
    return li;
  }

  function renderNewsList() {
    const list = $("#newsList");
    list.innerHTML = "";
    const items = keyNews.items.filter((n) => newsFilter === "all" || String(n.tone) === newsFilter || n.topic === newsFilter);
    for (const n of items) list.appendChild(newsItem(n));
    $("#newsStatus").style.display = items.length ? "none" : "block";
    $("#newsStatus").textContent = "這個分類目前沒有重點新聞";
  }

  function renderNewsFilters() {
    const bar = $("#newsFilters");
    bar.innerHTML = "";
    const count = (f) => keyNews.items.filter(f).length;
    const opts = [["all", "全部", keyNews.items.length], ["1", "利多", count((n) => n.tone > 0)], ["-1", "利空", count((n) => n.tone < 0)]];
    for (const t of new Set(keyNews.items.map((n) => n.topic))) opts.push([t, t, count((n) => n.topic === t)]);
    for (const [key, label, n] of opts) {
      const b = make("button", key === newsFilter ? "active" : "", `${label} ${n}`);
      b.type = "button";
      b.addEventListener("click", () => { newsFilter = key; renderNewsFilters(); renderNewsList(); });
      bar.appendChild(b);
    }
  }

  async function loadNews() {
    const home = $("#homeNewsList"), homeStatus = $("#homeNewsStatus");
    try {
      const d = await (await fetch("/api/news")).json();
      if (!d.items?.length) throw new Error("目前抓不到新聞");
      keyNews = d;
      home.innerHTML = "";
      for (const n of d.items.slice(0, 10)) home.appendChild(newsItem(n));
      homeStatus.style.display = "none";
      $("#newsMeta").textContent = `看了 ${d.scanned} 則，濾掉 ${d.noise} 則雜訊，同一件事已合併（${newsAgo(d.generated)}更新${d.missing?.length ? `；${d.missing.join("、")}這次沒抓到` : ""}）`;
      renderNewsFilters();
      renderNewsList();
    } catch (err) {
      if (!keyNews) {
        homeStatus.textContent = "新聞暫時抓不到，稍後會自動再試";
        homeStatus.style.display = $("#newsStatus").style.display = "block";
        $("#newsStatus").textContent = homeStatus.textContent;
      }
      console.error("loadNews failed", err);
    }
  }

  function openNewsModal() {
    openModal("重點新聞", $("#newsCard"));
  }
  $("#navNewsBtn").addEventListener("click", openNewsModal);
  $("#homeNewsMore").addEventListener("click", openNewsModal);

