"""Publication checks for the Cygnus live observatory."""

from __future__ import annotations

import io
import json
import re
import runpy
import shutil
import subprocess
from html.parser import HTMLParser
from http.client import HTTPResponse
from pathlib import Path

import pytest

from cygnus.publish.build import BuildConfig, build_site
from cygnus.publish.serve import SECURITY_HEADERS, Handler


class LivePage(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    @property
    def csp(self):
        return next(attrs["content"] for tag, attrs in self.tags
                    if tag == "meta" and attrs.get("http-equiv") == "Content-Security-Policy")


@pytest.fixture
def built_live(tmp_path):
    publish = tmp_path / "publish"
    (publish / "collections").mkdir(parents=True)
    (publish / "site.json").write_text(json.dumps({
        "title": "Test Cygnus", "short_title": "Cygnus", "tagline": "Test fixture",
        "headline": "Test fixture", "subtitle": "Test fixture", "footer_note": "Test fixture", "base_path": "/",
    }), encoding="utf-8")
    history = publish / "data" / "live-history"
    history.mkdir(parents=True)
    (history / "manifest.json").write_text('{"schema":"cygnus.live_history/1"}', encoding="utf-8")
    (history / "v6-001.json").write_text('{"schema":"cygnus.live_history_chunk/1"}', encoding="utf-8")
    return build_site(BuildConfig(worktree=tmp_path, ledger=tmp_path / "absent.sqlite"))


def test_live_page_build(built_live):
    assert "live/index.html" in built_live.pages
    out = built_live.out_dir
    live = LivePage((out / "live" / "index.html").read_text(encoding="utf-8"))
    home = LivePage((out / "index.html").read_text(encoding="utf-8"))
    assert ("main", {
        "id": "main", "tabindex": "-1",
        "data-cygnus-live": None, "data-mode": "full",
        "data-stream-url": "https://d6c4b80a4762861813d7.agent37.app/events",
        "data-history-url": "/data/live-history/manifest.json",
        "data-audio-url": "/static/audio/cygnus-nocturne",
        "data-audio-manifest": "/static/audio/manifest.json",
    }) in live.tags
    for name in ("manifest.json", "cygnus-nocturne.mid", "cygnus-nocturne.musicxml", "cygnus-nocturne.ogg", "cygnus-nocturne.m4a"):
        assert (out / "static" / "audio" / name).stat().st_size > 0
    for rel in ("sky/catalogue.json", "sky/stars.bin", "sky/milkyway.bin", "vendor/three.module.min.js"):
        assert (out / "static" / rel).stat().st_size > 0
    assert ("html", {"lang": "en", "class": "cl-page"}) in live.tags
    assert ("body", {"class": "cl-page"}) in live.tags
    assert sum(tag == "h1" for tag, _ in live.tags) == 1
    assert ("a", {"class": "skip", "href": "#main"}) in live.tags
    assert ("a", {"href": "/", "class": "cl-back"}) in live.tags
    assert ("a", {"href": "/campaigns/"}) in live.tags
    assert ("a", {"href": "https://mariyaholic.github.io/cygnus-live.html", "class": "cl-mirror"}) in live.tags
    assert ("a", {"href": "/live/"}) in home.tags
    assert [attrs for tag, attrs in live.tags if tag == "script"] == [
        {"type": "module", "src": "/static/cygnus-live-diagrams.js"},
    ]
    assert [attrs["href"] for tag, attrs in live.tags if tag == "link" and attrs.get("rel") == "stylesheet"] == [
        "/static/cygnus-live-font.css",
        "/static/cygnus-live.css",
    ]
    for name in ("Strait-Regular.woff2", "Dosis-ExtraLight.woff2", "MeasureSymbols-Regular.woff2"):
        font = "static/fonts/" + name
        assert ("link", {
            "rel": "preload", "href": "/" + font, "as": "font", "type": "font/woff2", "crossorigin": None,
        }) in live.tags
        assert (out / font).read_bytes().startswith(b"wOF2")
    assert all(tag != "style" and (tag != "script" or attrs.get("src")) and "style" not in attrs
               for tag, attrs in live.tags)
    assert live.csp.split("; ") == home.csp.split("; ")[:4] + [
        "connect-src 'self' https://ntfy.sh https://d6c4b80a4762861813d7.agent37.app", "base-uri 'none'", "form-action 'none'",
    ]
    assert home.csp == ("default-src 'self'; img-src 'self' data:; style-src 'self'; "
                        "script-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'")
    for name in ("manifest.json", "v6-001.json"):
        rel = "data/live-history/" + name
        assert (out / rel).read_bytes() == (out.parent.parent / "publish" / rel).read_bytes()


class MemoryRequest:
    def __init__(self, path):
        self.request = io.BytesIO(f"GET {path} HTTP/1.0\r\n\r\n".encode("ascii"))
        self.response = io.BytesIO()

    def makefile(self, *_args):
        return self.request

    def sendall(self, contents):
        self.response.write(contents)


@pytest.mark.parametrize(("path", "base", "status", "live"), [
    ("/live/", "/", 200, True),
    ("/live/index.html", "/", 200, True),
    ("/live", "/", 301, True),
    ("/live-copy/", "/", 404, False),
    ("/about/?redirect=/live/", "/", 200, False),
    ("/", "/", 200, False),
    ("/static/cygnus-live-diagrams.js", "/", 200, False),
    ("/static/cygnus-live-anim.js", "/", 200, False),
    ("/cygnus/live/", "/cygnus/", 200, True),
    ("/cygnus/live", "/cygnus/", 301, True),
    ("/cygnus/about/", "/cygnus/", 200, False),
])
def test_live_connection_policy_is_path_scoped(built_live, path, base, status, live):
    request = MemoryRequest(path)
    handler = type("TestHandler", (Handler,), {"root": built_live.out_dir, "base_path": base})
    handler(request, ("127.0.0.1", 0), None)

    request.request = request.response
    request.request.seek(0)
    response = HTTPResponse(request)
    response.begin()
    assert response.status == status
    strict = SECURITY_HEADERS["Content-Security-Policy"]
    expected = "connect-src 'self' https://ntfy.sh https://d6c4b80a4762861813d7.agent37.app" if live else "connect-src 'self'"
    policies = response.headers.get_all("Content-Security-Policy")
    assert policies == [strict.replace("connect-src 'self'", expected, 1)]
    assert [directive for directive in policies[0].split("; ") if directive.startswith("connect-src")] == [expected]


def test_pages_routes_replace_the_default_connection_policy_for_live():
    script = Path(__file__).resolve().parents[1] / "tools" / "build_pages_bundle.py"
    headers = runpy.run_path(str(script))["HEADERS"]
    blocks = {}
    for block in headers.strip().split("\n\n"):
        path, *rules = block.splitlines()
        blocks[path] = [rule.strip() for rule in rules]

    strict = SECURITY_HEADERS["Content-Security-Policy"]
    assert f"Content-Security-Policy: {strict}" in blocks["/*"]
    live = strict.replace("connect-src 'self'", "connect-src 'self' https://ntfy.sh https://d6c4b80a4762861813d7.agent37.app", 1)
    assert blocks["/live"] == blocks["/live/*"] == [
        "! Content-Security-Policy", f"Content-Security-Policy: {live}",
    ]
    paths = list(blocks)
    assert all(paths.index("/*") < paths.index(path) for path in ("/live", "/live/*"))


def test_live_css_keeps_the_grid_shrinkable_and_styles_forced_colors(built_live):
    css = (built_live.out_dir / "static" / "cygnus-live.css").read_text(encoding="utf-8")
    font_css = (built_live.out_dir / "static" / "cygnus-live-font.css").read_text(encoding="utf-8")
    assert re.search(r"\.cl-console\s*\{[^}]*grid-template-columns: minmax\(0, 1fr\);", css)
    assert re.search(r"\.cl-console > \*\s*\{[^}]*min-width: 0;", css)
    assert "@font-face" not in css
    for name in ("Strait-Regular.woff2", "Dosis-ExtraLight.woff2", "MeasureSymbols-Regular.woff2"):
        assert re.search(r"@font-face\s*\{[^}]*fonts/" + re.escape(name), font_css)
    backdrop = re.search(r"\.cl-backdrop\s*\{([^}]+)\}", css)
    assert backdrop is not None
    for declaration in ("position: fixed;", "inset: 0;", "width: 100%;", "height: 100%;",
                        "z-index: 0;", "pointer-events: none;"):
        assert declaration in backdrop[1]
    for selector in (r"body\.cl-page \.cl-masthead", r"\.cl-console"):
        rule = re.search(selector + r"\s*\{([^}]+)\}", css)
        assert rule is not None
        assert "position: relative;" in rule[1]
        assert "z-index: 1;" in rule[1]
    assert re.search(r"@media \(max-width: 760px\)\s*\{[^}]*\.cl-toolbar\s*\{\s*position: static;\s*\}", css)
    assert "@media (prefers-reduced-motion: reduce)" in css

    forced = css.split("@media (forced-colors: active) {", 1)[1]
    rules = {
        selector.strip(): declarations
        for selectors, declarations in re.findall(r"([^{}]+)\{([^{}]+)\}", forced)
        for selector in selectors.split(",")
    }
    assert "display: none;" in rules[".cl-layer"]
    assert "display: none;" in rules[".cl-backdrop"]
    for selector in (".cl-card[data-drawn] .cl-punch-cell", ".cl-card[data-drawn] .cl-punch-cell:hover"):
        assert "color: ButtonText;" in rules[selector]
        assert "border-color: ButtonBorder;" in rules[selector]
    for selector in ('.cl-console [aria-pressed="true"]',
                     '.cl-console .cl-mode-switch[data-mode="live"] button[aria-pressed="true"]',
                     '.cl-console [data-health="fresh"]', '.cl-card[data-drawn] .cl-punch-cell[aria-pressed="true"]'):
        assert "background: Highlight;" in rules[selector]
        assert "color: HighlightText;" in rules[selector]
        assert "forced-color-adjust: none;" in rules[selector]
    lit = rules['.cl-bus[data-drawn] .cl-register[data-lit="true"]']
    assert "background: Highlight;" in lit
    assert "forced-color-adjust: none;" in lit
    selected_unlit = rules['.cl-bus[data-drawn] .cl-lane[aria-pressed="true"] .cl-register']
    assert "background: transparent;" in selected_unlit
    assert "border-color: HighlightText;" in selected_unlit
    selected_lit = rules['.cl-bus[data-drawn] .cl-lane[aria-pressed="true"] .cl-register[data-lit="true"]']
    assert "background: HighlightText;" in selected_lit
    assert "border-color: HighlightText;" in selected_lit
    assert "forced-color-adjust: none;" in selected_lit


def test_published_inspector_reserves_space_for_each_measurement_layout(built_live):
    css = (built_live.out_dir / "static" / "cygnus-live.css").read_text(encoding="utf-8")
    assert re.search(r"\.cl-inspector\s*\{[^}]*container-type: inline-size;[^}]*container-name: cl-inspector-readout;", css)
    assert re.search(r"^\.cl-inspector-readout\s*\{[^}]*block-size: 13\.5rem;[^}]*overflow: hidden;", css, re.M)
    assert re.search(r"^\.cl-measurements\s*\{[^}]*grid-template-columns: repeat\(4, minmax\(0, 1fr\)\);", css, re.M)
    for width, viewport, height, columns in ((33, 1120, 15.75, 3), (24.75, 520, 18, 2)):
        layout = (rf"\s*\{{\s*\.cl-inspector-readout\s*\{{\s*block-size: {re.escape(str(height))}rem;\s*\}}"
                  rf"\s*\.cl-measurements\s*\{{\s*grid-template-columns: repeat\({columns}, minmax\(0, 1fr\)\);\s*\}}")
        assert re.search(rf"@container cl-inspector-readout \(width < {re.escape(str(width))}rem\)" + layout, css)
        assert re.search(rf"@media \(max-width: {viewport}px\)" + layout, css)
    assert re.search(r"@supports not \(container-type: inline-size\)\s*\{\s*@media \(max-width: 1120px\)", css)


def test_published_diagrams_parse_as_javascript(built_live):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for the JavaScript syntax check")
    static = built_live.out_dir / "static"
    diagrams = (static / "cygnus-live-diagrams.js").read_text(encoding="utf-8")
    for module in ("anim", "audio", "wiki", "analytics", "xo"):
        assert f"from './cygnus-live-{module}.js'" in diagrams
    for module in ("diagrams", "anim", "audio", "cupola", "engine", "wiki", "analytics", "xo"):
        name = f"cygnus-live-{module}.js"
        script = static / name
        assert "innerHTML" not in script.read_text(encoding="utf-8")
        subprocess.run([node, "--check", script], check=True)
