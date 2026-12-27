  // ---------- init ----------
  renderTiles();
  refreshQuotes();
  fitHomeHeight();
  loadIndices().then(fitHomeHeight); // 指數列非同步載入完會改變上方高度，載完要重新量一次
  showHomeSectorView(homeSectorView, false);
  loadMarketBottom();
  loadMarketForecast();
  loadNews();
  loadSignalScan(); // 之後自己排下一次更新
  loadHomeToday();
  monitorHealth();
  setInterval(refreshQuotes, 15000);
  setInterval(loadIndices, 15000);
  setInterval(() => { if (homeSectorView === "treemap") loadHomeTreemap(); }, 60000);
  setInterval(loadMarketBottom, 300000);
  setInterval(loadMarketForecast, 60000);
  setInterval(loadHomeToday, 300000);
  setInterval(loadNews, 300000);
  setInterval(monitorHealth, 20000);
})();
