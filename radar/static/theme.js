// 籌碼雷達頁面跟主站共用深／淺色設定（localStorage 的 theme，沒設過就跟系統）。放在 <head>，畫面出來前就套用。
(() => {
  let saved = null;
  try { saved = localStorage.getItem("theme"); } catch {}
  const dark = saved ? saved === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  // 主站切換主題時重新載入，圖表顏色才會跟著換
  addEventListener("storage", (e) => { if (e.key === "theme") location.reload(); });
  // 在主站的彈窗（iframe）裡：焦點在這一頁時按 Esc 也要能關掉彈窗
  if (window.parent !== window) {
    addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      try { parent.document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })); } catch {}
    });
  }
})();

// 「檢查更新」：頁面放一個 <span id="upd"></span> 就會出現，更新完自動重新整理
addEventListener("DOMContentLoaded", () => {
  const el = document.getElementById("upd");
  if (!el) return;
  const text = (t, warn) => { const s = document.createElement("span"); s.textContent = t; if (warn) s.className = "warn"; return s; };
  let updating = false;
  const tick = () => fetch("/radar/api/status").then((r) => r.json()).then((s) => {
    if (s.state === "updating") {
      updating = true;
      el.replaceChildren(text(`更新中（${s.step}/${s.total}）${s.message}…完成後會自動重新整理`, true));
      setTimeout(tick, 2000);
      return;
    }
    if (updating && s.state === "idle" && s.message !== "已是最新資料") { location.reload(); return; }
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "upd-btn";
    btn.textContent = "檢查更新";
    btn.onclick = () => fetch("/radar/api/update").then(() => { updating = true; setTimeout(tick, 500); });
    el.replaceChildren(...(s.state === "error" ? [text(`更新失敗：${s.error} `, true)] : updating ? [text("已是最新資料 ")] : []), btn);
  }).catch(() => {});
  tick();
});
if (window.parent !== window) document.documentElement.classList.add("framed");
