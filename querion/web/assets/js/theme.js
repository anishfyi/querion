// Runs before the page is drawn, so that a chosen theme never flashes the other one.
(function () {
  try {
    var kept = localStorage.getItem('querion-theme')
    if (kept === 'light' || kept === 'dark') document.documentElement.dataset.theme = kept
  } catch (e) { /* storage can be switched off; the system's theme is fine */ }
})()
