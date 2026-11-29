/* Loaded synchronously in <head> so a saved theme applies before first paint. */
(function () {
  try {
    if (localStorage.getItem("cygnus-theme") === "light") {
      document.documentElement.setAttribute("data-theme", "light");
    }
  } catch (e) { /* Sky remains the default when storage is unavailable. */ }
})();
