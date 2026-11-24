/* Progressive enhancement only: every page is complete without this file.
   - Sky and Paper reading themes, remembered per browser
   - repository filter: text + type chips, synced to ?q=&type= for shareable views
   - copy buttons for checksums and citations */
(function () {
  "use strict";

  document.documentElement.classList.add("js");

  // ---------------------------------------------------------------- theme
  var root = document.documentElement;
  var toggle = document.querySelector("[data-theme-toggle]");
  if (toggle) {
    function labelTheme(isLight) {
      toggle.textContent = isLight ? "Theme: Paper" : "Theme: Sky";
      toggle.setAttribute("aria-pressed", String(isLight));
    }
    labelTheme(root.getAttribute("data-theme") === "light");
    toggle.hidden = false;
    toggle.addEventListener("click", function () {
      var isLight = root.getAttribute("data-theme") !== "light";
      if (isLight) root.setAttribute("data-theme", "light");
      else root.removeAttribute("data-theme");
      labelTheme(isLight);
      try {
        localStorage.setItem("cygnus-theme", isLight ? "light" : "dark");
      } catch (e) { /* The current page keeps the chosen theme. */ }
    });
  }

  // --------------------------------------------------------------- filter
  (function () {
    var form = document.querySelector("[data-filter]");
    if (!form) return;
    var rows = Array.prototype.slice.call(document.querySelectorAll("[data-filter-row]"));
    if (rows.length === 0) return;
    var input = form.querySelector("input[type=search]");
    var chips = Array.prototype.slice.call(form.querySelectorAll("[data-type]"));
    var count = document.querySelector("[data-result-count]");
    var empty = document.querySelector("[data-filter-empty]");
    var active = "all";
    form.hidden = false;

    var params = new URLSearchParams(window.location.search);
    if (params.get("q")) input.value = params.get("q");
    if (params.get("type") && chips.some(function (c) { return c.dataset.type === params.get("type"); })) {
      active = params.get("type");
    }

    function apply(push) {
      var q = input.value.trim().toLowerCase();
      var terms = q ? q.split(/\s+/) : [];
      var shown = 0;
      rows.forEach(function (row) {
        var hay = row.getAttribute("data-search");
        var okType = active === "all" || row.getAttribute("data-type") === active;
        var okText = terms.every(function (t) { return hay.indexOf(t) !== -1; });
        row.hidden = !(okType && okText);
        if (!row.hidden) shown++;
      });
      chips.forEach(function (c) { c.setAttribute("aria-pressed", String(c.dataset.type === active)); });
      if (count) count.textContent = shown + " of " + rows.length + " entries shown";
      if (empty) empty.hidden = shown !== 0;
      if (push) {
        var p = new URLSearchParams();
        if (q) p.set("q", input.value.trim());
        if (active !== "all") p.set("type", active);
        var qs = p.toString();
        history.replaceState(null, "", window.location.pathname + (qs ? "?" + qs : ""));
      }
    }
    input.addEventListener("input", function () { apply(true); });
    chips.forEach(function (c) {
      c.addEventListener("click", function () { active = c.dataset.type; apply(true); });
    });
    form.addEventListener("submit", function (e) { e.preventDefault(); apply(true); });
    apply(false);
  })();

  // ------------------------------------------------------ methods definition view
  var methodModes = document.querySelector("[data-methods-modes]");
  if (methodModes) {
    var modeButtons = Array.prototype.slice.call(methodModes.querySelectorAll("[data-methods-mode]"));
    var methodPanels = Array.prototype.slice.call(document.querySelectorAll("[data-methods-panel]"));
    var methodTocs = Array.prototype.slice.call(document.querySelectorAll("[data-methods-toc]"));
    function setMethodsMode(mode) {
      modeButtons.forEach(function (button) {
        button.setAttribute("aria-pressed", String(button.dataset.methodsMode === mode));
      });
      methodPanels.forEach(function (panel) {
        panel.hidden = panel.dataset.methodsPanel !== mode;
      });
      methodTocs.forEach(function (toc) {
        toc.hidden = toc.dataset.methodsToc !== mode;
      });
    }

    function methodsHashTarget() {
      try {
        return document.getElementById(decodeURIComponent(window.location.hash.slice(1)));
      } catch (e) {
        return null;
      }
    }

    function syncMethodsHash() {
      var target = methodsHashTarget();
      var panel = target && target.closest("[data-methods-panel]");
      if (!panel) return false;
      setMethodsMode(panel.dataset.methodsPanel);
      var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      target.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "start" });
      return true;
    }

    var methodsModeKey = "cygnus-methods-mode";
    modeButtons.forEach(function (button) {
      button.addEventListener("click", function () {
        var mode = button.dataset.methodsMode;
        setMethodsMode(mode);
        if (window.location.hash) {
          var target = methodsHashTarget();
          var panel = target && target.closest("[data-methods-panel]");
          if (!panel || panel.dataset.methodsPanel !== mode) {
            history.replaceState(null, "", window.location.pathname + window.location.search);
          }
        }
        try {
          sessionStorage.setItem(methodsModeKey, mode);
        } catch (e) { /* The current page keeps the chosen mode. */ }
      });
    });
    if (!syncMethodsHash()) {
      var savedMode;
      try {
        savedMode = sessionStorage.getItem(methodsModeKey);
      } catch (e) { /* Use the default mode. */ }
      setMethodsMode(savedMode === "full" ? "full" : "compact");
    }
    window.addEventListener("hashchange", syncMethodsHash);
  }

  // ----------------------------------------------------------------- copy
  var copyButtons = document.querySelectorAll("[data-copy]");
  if (copyButtons.length === 0 || !navigator.clipboard) return;
  var copyStatus = document.createElement("span");
  copyStatus.className = "visually-hidden";
  copyStatus.setAttribute("role", "status");
  copyStatus.setAttribute("aria-live", "polite");
  copyStatus.dataset.copyStatus = "";
  document.body.appendChild(copyStatus);

  var statusTimer;
  var latestCopy = 0;
  copyButtons.forEach(function (btn) {
    var resetTimer;
    var latestClick = 0;
    btn.dataset.copyLabel = btn.textContent;
    btn.hidden = false;
    btn.addEventListener("click", async function () {
      var click = ++latestCopy;
      latestClick = click;
      clearTimeout(statusTimer);
      copyStatus.textContent = "";
      var copied;
      try {
        await navigator.clipboard.writeText(btn.dataset.copy);
        copied = true;
      } catch (e) {
        copied = false;
      }
      if (click !== latestClick) return;
      clearTimeout(resetTimer);
      btn.textContent = copied ? "copied" : "copy failed";
      resetTimer = setTimeout(function () { btn.textContent = btn.dataset.copyLabel; }, 1400);
      if (click !== latestCopy) return;
      copyStatus.textContent = copied ? "Copied to clipboard." : "Copy failed.";
      statusTimer = setTimeout(function () { copyStatus.textContent = ""; }, 1400);
    });
  });
})();
