/* Reading themes, repository filters and accessible copy controls. */
(function () {
  "use strict";

  const root = document.documentElement;
  const $ = (selector, scope = document) => scope.querySelector(selector);
  const $$ = (selector, scope = document) => scope.querySelectorAll(selector);
  const pressed = (node, value) => node.setAttribute("aria-pressed", String(value));
  root.classList.add("js");

  // Theme
  var toggle = $("[data-theme-toggle]");
  if (toggle) {
    function labelTheme(isLight) {
      toggle.textContent = isLight ? "Theme: Paper" : "Theme: Sky";
      pressed(toggle, isLight);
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

  // Filter
  function setupFilter() {
    const form = $("[data-filter]");
    const input = form && $("input[type=search]", form);
    const rows = Array.from($$("[data-filter-row]"), node => {
      const { search, type } = node.dataset;
      return { node, search, type };
    });
    if (!input || !rows.length) return;
    const chips = [...$$("[data-type]", form)];
    const count = $("[data-result-count]"), empty = $("[data-filter-empty]");
    const params = new URLSearchParams(window.location.search), initialType = params.get("type");
    let active = chips.some(chip => chip.dataset.type === initialType) ? initialType : "all";
    form.hidden = false;
    if (params.get("q")) input.value = params.get("q");

    function apply(push) {
      var q = input.value.trim().toLowerCase();
      var terms = q ? q.split(/\s+/) : [];
      var shown = 0;
      for (const { node, search, type } of rows) {
        const visible = (active === "all" || type === active) && terms.every(term => search.includes(term));
        if (node.hidden === visible) node.hidden = !visible;
        if (visible) shown++;
      }
      chips.forEach(chip => pressed(chip, chip.dataset.type === active));
      if (count) count.textContent = `${shown} of ${rows.length} entries shown`;
      if (empty) empty.hidden = shown !== 0;
      if (push) {
        var p = new URLSearchParams();
        if (q) p.set("q", input.value.trim());
        if (active !== "all") p.set("type", active);
        var qs = p.toString();
        history.replaceState(null, "", window.location.pathname + (qs ? "?" + qs : ""));
      }
    }
    input.addEventListener("input", () => apply(true));
    for (const chip of chips) chip.addEventListener("click", () => { active = chip.dataset.type; apply(true); });
    form.addEventListener("submit", e => { e.preventDefault(); apply(true); });
    document.addEventListener("keydown", function (e) {
      if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
      var focused = document.activeElement;
      if (focused && (focused.matches("input, textarea, select") || focused.isContentEditable)) return;
      e.preventDefault();
      input.focus();
      input.select();
    });
    apply(false);
  }
  setupFilter();

  function hashTarget(hash) {
    try {
      return document.getElementById(decodeURIComponent(hash.slice(1)));
    } catch (e) {
      return null;
    }
  }

  // Methods definition view
  var refreshToc;
  var methodModes = $("[data-methods-modes]");
  if (methodModes) {
    const modeButtons = $$("[data-methods-mode]", methodModes);
    const methodPanels = $$("[data-methods-panel]");
    const methodTocs = $$("[data-methods-toc]");
    const panelFor = target => target?.closest("[data-methods-panel]");
    function setMethodsMode(mode) {
      modeButtons.forEach(button => pressed(button, button.dataset.methodsMode === mode));
      methodPanels.forEach(panel => { panel.hidden = panel.dataset.methodsPanel !== mode; });
      methodTocs.forEach(function (toc) {
        toc.hidden = toc.dataset.methodsToc !== mode;
      });
      if (refreshToc) refreshToc();
    }

    function syncMethodsHash() {
      var target = hashTarget(window.location.hash);
      const panel = panelFor(target);
      if (!panel) return false;
      setMethodsMode(panel.dataset.methodsPanel);
      var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      target.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "start" });
      return true;
    }

    const methodsModeKey = "cygnus-methods-mode";
    for (const button of modeButtons) {
      button.addEventListener("click", () => {
        var mode = button.dataset.methodsMode;
        setMethodsMode(mode);
        if (window.location.hash) {
          const panel = panelFor(hashTarget(window.location.hash));
          if (!panel || panel.dataset.methodsPanel !== mode) {
            history.replaceState(null, "", window.location.pathname + window.location.search);
          }
        }
        try {
          sessionStorage.setItem(methodsModeKey, mode);
        } catch (e) { /* The current page keeps the chosen mode. */ }
      });
    }
    if (!syncMethodsHash()) {
      var savedMode;
      try {
        savedMode = sessionStorage.getItem(methodsModeKey);
      } catch (e) { /* Use the default mode. */ }
      setMethodsMode(savedMode === "full" ? "full" : "compact");
    }
    window.addEventListener("hashchange", syncMethodsHash);
  }

  // Table of contents
  refreshToc = (function () {
    var toc = $(".toc");
    var docBody = $(".doc-body");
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
      const next = sections.findIndex(({ heading }, index) => index > 0 && heading.getBoundingClientRect().top > readingLine);
      return sections[next < 0 ? sections.length - 1 : next - 1];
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
      const target = hashTarget(window.location.hash);
      const section = sections.find(({ heading }) => heading === target);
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
      const section = sections.find(section => section.link === link);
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

  // Copy
  var copyButtons = $$("[data-copy]");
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
      let copied = true;
      try {
        await navigator.clipboard.writeText(btn.dataset.copy);
      } catch {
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
