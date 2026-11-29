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
    if (!input) return;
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
    document.addEventListener("keydown", function (e) {
      if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
      var focused = document.activeElement;
      if (focused && (focused.matches("input, textarea, select") || focused.isContentEditable)) return;
      e.preventDefault();
      input.focus();
      input.select();
    });
    apply(false);
  })();

  function hashTarget(hash) {
    try {
      return document.getElementById(decodeURIComponent(hash.slice(1)));
    } catch (e) {
      return null;
    }
  }

  // ------------------------------------------------------ methods definition view
  var refreshToc;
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
      if (refreshToc) refreshToc();
    }

    function syncMethodsHash() {
      var target = hashTarget(window.location.hash);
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
          var target = hashTarget(window.location.hash);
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

  // ------------------------------------------------------ table of contents
  refreshToc = (function () {
    var toc = document.querySelector(".toc");
    var docBody = document.querySelector(".doc-body");
    if (!toc || !docBody) return;

    var sections = [];
    var activeLink;
    var scrollSection;
    var readingLine;
    var observer;
    var scrollFrame;
    var wasAtBottom;
    var anchorScrollTimer;

    function setActive(section) {
      var link = section && section.link;
      if (activeLink === link) return;
      if (activeLink) {
        activeLink.classList.remove("is-active");
        activeLink.removeAttribute("aria-current");
      }
      activeLink = link;
      if (activeLink) {
        activeLink.classList.add("is-active");
        activeLink.setAttribute("aria-current", "location");
      }
    }

    function isAtPageBottom() {
      return window.innerHeight + window.scrollY >= root.scrollHeight - 2 && window.scrollY > 0;
    }

    function sectionAtReadingLine() {
      if (isAtPageBottom()) return sections[sections.length - 1];
      var current = sections[0];
      for (var i = 1; i < sections.length; i++) {
        if (sections[i].heading.getBoundingClientRect().top > readingLine) break;
        current = sections[i];
      }
      return current;
    }

    function syncScroll() {
      if (anchorScrollTimer !== undefined) return;
      var section = sectionAtReadingLine();
      if (section === scrollSection) return;
      scrollSection = section;
      setActive(section);
    }

    function endAnchorScroll() {
      clearTimeout(anchorScrollTimer);
      anchorScrollTimer = undefined;
      document.removeEventListener("scrollend", endAnchorScroll);
      scrollSection = null;
      syncScroll();
    }

    function selectAnchor(section) {
      clearTimeout(anchorScrollTimer);
      anchorScrollTimer = setTimeout(endAnchorScroll, 600);
      if ("onscrollend" in document) document.addEventListener("scrollend", endAnchorScroll);
      setActive(section);
    }

    function syncHash() {
      var target = hashTarget(window.location.hash);
      var section = sections.find(function (section) { return section.heading === target; });
      scrollSection = sectionAtReadingLine();
      if (section) {
        selectAnchor(section);
      } else {
        if (anchorScrollTimer !== undefined) endAnchorScroll();
        setActive(scrollSection);
      }
    }

    function trackScroll() {
      if (scrollFrame !== undefined) return;
      scrollFrame = window.requestAnimationFrame(function () {
        scrollFrame = undefined;
        var atBottom = isAtPageBottom();
        if (!observer || atBottom !== wasAtBottom) syncScroll();
        wasAtBottom = atBottom;
      });
    }

    function observeHeadings() {
      if (observer) observer.disconnect();
      observer = null;
      window.removeEventListener("scroll", trackScroll);
      if (scrollFrame !== undefined) {
        window.cancelAnimationFrame(scrollFrame);
        scrollFrame = undefined;
      }
      var offset = parseFloat(window.getComputedStyle(root).scrollPaddingTop) || 0;
      readingLine = Math.min(window.innerHeight, offset + 1);
      wasAtBottom = isAtPageBottom();
      if (sections.length === 0) return;
      if (typeof IntersectionObserver === "function") {
        // Include the space above the viewport so quick scroll jumps still cross the reading line.
        observer = new IntersectionObserver(function (entries, currentObserver) {
          if (currentObserver === observer) syncScroll();
        }, {
          rootMargin: root.scrollHeight + "px 0px -" + (window.innerHeight - readingLine) + "px 0px"
        });
        sections.forEach(function (section) { observer.observe(section.heading); });
      }
      // A heading can stay below the reading line even at the bottom of the page.
      window.addEventListener("scroll", trackScroll, { passive: true });
    }

    function refresh() {
      sections = [];
      toc.querySelectorAll('ol:not([hidden]) a[href^="#"]').forEach(function (link) {
        var heading = hashTarget(link.hash);
        if (heading && docBody.contains(heading) && heading.matches("h1, h2, h3, h4, h5, h6") &&
            !link.closest("[hidden]") && !heading.closest("[hidden]")) {
          sections.push({ link: link, heading: heading });
        }
      });
      observeHeadings();
      syncHash();
    }

    toc.addEventListener("click", function (e) {
      if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return;
      var link = e.target.closest('a[href^="#"]');
      var section = sections.find(function (section) { return section.link === link; });
      if (section) selectAnchor(section);
    });
    window.addEventListener("hashchange", syncHash);
    window.addEventListener("resize", function () {
      observeHeadings();
      syncScroll();
    });
    refresh();
    return refresh;
  })();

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
