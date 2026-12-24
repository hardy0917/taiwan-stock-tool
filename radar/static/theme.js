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
