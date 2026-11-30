"""Publication boundary, metadata mapping, access control and built-site UI checks.

All scientific content here is synthetic test fixture data inside ``tmp_path``;
nothing from these tests reaches the real ``publish/`` tree or the real site.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

import pytest

try:
    import jinja2  # noqa: F401  (imported for its absence check)
    import yaml  # noqa: F401
except ImportError as exc:  # pragma: no cover
    if os.environ.get("CYGNUS_REQUIRE_SITE"):
        raise
    pytest.skip(f"site extra not installed ({exc}); set CYGNUS_REQUIRE_SITE=1 to fail instead",
                allow_module_level=True)

from cygnus.candidate_record import CandidateRecord  # noqa: E402
from cygnus.ledger import Ledger  # noqa: E402
from cygnus.publish import atlas, depiction, markdown  # noqa: E402
from cygnus.publish.build import BuildConfig, build_site  # noqa: E402
from cygnus.publish.safety import redact, resolve_source, scan_for_leaks, scan_text  # noqa: E402
from cygnus.publish.schema import PublicationError, parse_collection  # noqa: E402
from cygnus.publish.serve import make_server, safe_resolve  # noqa: E402
from cygnus.publish.snapshot import sanitize_row  # noqa: E402

PRIVATE_DOC = """# Fixture spec

Maintained: 2026-01-02 (UTC).

Bulk data goes to D:\\AO_Artifacts\\cygnus_scratch\\ and reports to cygnus:Cygnus/reports.
Contact someone@example.com. Archive: https://mast.stsci.edu/portal/Mashup/Clients/Mast/Portal.html

## Layer-2 module register

| Module | Function | Status |
| --- | --- | --- |
| `ingest/mast.py` | archive client | **implemented; live-verified 2026-01-01** |
| `domains/timeseries/detrend_lab.py` | detrending | designed — Sprint 1 |
"""

CAMPAIGN = """campaign: fx-01
domain: worlds.planetary.monotransit
status: draft          # queued; not yet executed
target_pool:
  source: manual
  targets: []
steps:
  - ingest.mast        # fetch
  - detrend_lab        # robustness
thresholds:
  fa_alpha: null       # calibrated later
storage:
  persistent: cygnus:Cygnus/
"""


def coll(cid: str, **kw) -> dict:
    base = {"id": cid, "title": f"Title {cid}", "type": "documents", "status": "published",
            "published": "2026-01-02", "summary": f"Summary {cid}", "items": []}
    base.update(kw)
    return base


# ------------------------------------------------------------------ fixtures
@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    wt = tmp_path / "wt"
    (wt / "campaigns").mkdir(parents=True)
    (wt / "state").mkdir()
    (wt / "publish" / "collections").mkdir(parents=True)
    (wt / "publish" / "pages").mkdir()
    (wt / "publish" / "files").mkdir()
    (wt / "publish" / "candidates").mkdir()
    (wt / "SPEC.md").write_text(PRIVATE_DOC, encoding="utf-8")
    (wt / "campaigns" / "fx-01.yaml").write_text(CAMPAIGN, encoding="utf-8")
    (wt / "publish" / "pages" / "methods.md").write_text(
        "# Methods\n\n## Publication boundary\n\nSee [catalog](/data/catalog.json).\n", encoding="utf-8")
    (wt / "publish" / "pages" / "methods-full.md").write_text(
        "# Full methods\n\n## Complete definition\n\nThe full fixture definition.\n", encoding="utf-8")
    (wt / "publish" / "files" / "table.csv").write_bytes(b"a,b\n1,2\n")
    (wt / "publish" / "files" / "secret.csv").write_text("x\n", encoding="utf-8")
    (wt / "publish" / "data" / "tier1-pack").mkdir(parents=True)
    (wt / "publish" / "data" / "tier1-pack" / "early.json").write_text(json.dumps({
        "service": "MAST", "pack_dir": "early", "source_manifest": "early/MANIFEST.json",
        "source_sha256": "0" * 64, "source_modified_utc": "2026-01-01T00:00:00Z",
        "snapshot_utc": "2026-01-02T00:00:00Z", "rows": [], "counts": {}, "held_bytes": 0,
    }), encoding="utf-8")
    (wt / "publish" / "site.json").write_text(json.dumps({
        "title": "Fixture Site", "short_title": "Fx", "subtitle": "test", "headline": "Fixture",
        "tagline": "Fixture tagline", "footer_note": "Fixture footer", "base_path": "/"}), encoding="utf-8")

    led = Ledger(wt / "state" / "ledger.sqlite")
    led.add_product("MAST", "prod-A", url="https://mast.stsci.edu/x", local_path=str(tmp_path / "private.fits"),
                    checksum="ab" * 32, license_="public MAST")
    run = led.log_run("fixture.run")
    led.add_measurement(run, "depth", "1200", unit="ppm", uncertainty="±150", method="box fit",
                        candidate_id="CYG-FX-0001", product_ids=["prod-A"])
    led.add_measurement(run, "rows", "10", unit="cadences", product_ids=["prod-A-missing"])
    led.close_run(run, "completed", summary="fixture")
    led.add_candidate("CYG-FX-0001", evidence_level="unverified_lead", summary="fixture dip")
    led.add_prior_art("VSX", "no match within 10\" as of 2026-01-01", gate="catalog",
                      query="cone 10as", candidate_id="CYG-FX-0001")
    led.close()

    CandidateRecord(
        candidate_id="CYG-FX-0001",
        provenance={"product": "MAST prod-A"},
        measured={"depth": {"value": 1200, "unit": "ppm", "uncertainty": "±150", "method": "box fit"}},
        audit={"centroid_shift": "passed", "scattered_light": "not_tested", "detrend_robustness": "inconclusive"},
        competing=["background eclipsing binary", "systematic"],
        reproduction={"code": "tests/fixture"},
        next_test="difference-image centroid",
        bottom_line="Synthetic fixture signal.",
    ).save(wt / "publish" / "candidates" / "CYG-FX-0001.json")

    colls = [
        coll("docs", items=[{"id": "spec", "kind": "document", "source": "SPEC.md", "download": True}],
             related=["campaign:fx-01", "collection:ghost"]),
        coll("camp", type="campaign", items=[{"id": "fx", "kind": "campaign", "source": "campaigns/fx-01.yaml", "download": True}]),
        coll("soft", type="software", items=[
            {"id": "reg", "kind": "module_register", "source": "SPEC.md"},
            {"id": "tbl", "kind": "file", "source": "publish/files/table.csv", "download": True},
            {"id": "sec", "kind": "file", "source": "publish/files/secret.csv", "access": "restricted",
             "access_note": "license pending"},
            {"id": "early", "kind": "archive_manifest", "source": "publish/data/tier1-pack/early.json",
             "access": "restricted", "access_note": "superseded by the later run"},
        ]),
        coll("runs", type="measurements", items=[{"id": "r1", "kind": "ledger_run", "params": {"run_id": 1}, "download": True}]),
        coll("cands", type="candidates", items=[{"id": "c1", "kind": "candidate",
                                                 "source": "publish/candidates/CYG-FX-0001.json", "download": True}]),
        coll("hidden-draft", status="draft", items=[{"id": "dd", "kind": "file", "source": "publish/files/secret.csv", "download": True}]),
        coll("gone", status="withdrawn", withdrawn={"date": "2026-01-03", "reason": "superseded"},
             items=[{"id": "gg", "kind": "file", "source": "publish/files/secret.csv", "download": True}]),
    ]
    for c in colls:
        (wt / "publish" / "collections" / f"{c['id']}.json").write_text(json.dumps(c), encoding="utf-8")
    return wt


def do_build(wt: Path) -> tuple[Path, object]:
    out = wt.parent / "site"
    res = build_site(BuildConfig(worktree=wt, out_dir=out, ledger=wt / "state" / "ledger.sqlite",
                                 build_utc="2026-01-04T00:00:00Z"))
    return out, res


@pytest.fixture
def built(worktree: Path):
    return (worktree, *do_build(worktree))


# ---------------------------------------------------------------- schema
@pytest.mark.parametrize("bad, needle", [
    (coll("Bad_ID"), "lowercase slug"),
    (coll("x1", status="live"), "status"),
    (coll("x1", published=None), "published"),
    (coll("x1", status="withdrawn"), "withdrawn.date"),
    (coll("x1", extra=1), "unknown keys"),
    (coll("x1", items=[{"id": "ff", "kind": "file", "source": "publish/files/a.exe"}]), "extension"),
    (coll("x1", items=[{"id": "ff", "kind": "file", "source": "publish/files/a.csv", "access": "restricted"}]), "access_note"),
    (coll("x1", items=[{"id": "ff", "kind": "file", "source": "publish/files/a.csv", "origin": "third_party", "download": True}]),
     "redistribution_ok"),
    (coll("x1", items=[{"id": "ff", "kind": "file", "source": "publish/files/a.csv"},
                       {"id": "ff", "kind": "file", "source": "publish/files/b.csv"}]), "duplicate"),
])
def test_schema_rejects(bad, needle):
    with pytest.raises(PublicationError, match=needle):
        parse_collection(bad)


def test_schema_accepts_third_party_with_recorded_redistribution():
    c = parse_collection(coll("x1", items=[{"id": "ff", "kind": "file", "source": "publish/files/a.csv",
                                            "origin": "third_party", "download": True, "redistribution_ok": True}]))
    assert c.items[0].redistribution_ok


# ---------------------------------------------------------------- path confinement
@pytest.mark.parametrize("kind, src", [
    ("document", "../outside.md"),
    ("document", "C:/Windows/win.md"),
    ("document", "/etc/passwd.md"),
    ("file", "state/ledger.sqlite"),
    ("file", "publish/files/../../SPEC.md"),
    ("document", "campaigns/nested.md"),          # documents: top level only
    ("file", "SPEC.md"),                           # files: publish/files only
    ("file", "publish/files/.env"),
    ("file", "publish/files/missing.csv"),
])
def test_resolve_source_rejects(worktree, kind, src):
    with pytest.raises(PublicationError):
        resolve_source(worktree, kind, src)


def test_resolve_source_allows_confined(worktree):
    assert resolve_source(worktree, "document", "SPEC.md").name == "SPEC.md"
    assert resolve_source(worktree, "file", "publish/files/table.csv").name == "table.csv"


# ---------------------------------------------------------------- redaction and leak scan
def test_redact_private_locations_but_not_urls():
    text = redact(PRIVATE_DOC + "\nworktree D:\\Ad Astra\\src and D:/AO_Artifacts/cygnus_scratch/venv\n")
    assert "AO_Artifacts" not in text and "cygnus:Cygnus" not in text and "Ad Astra" not in text
    assert "example.com" not in text
    assert "https://mast.stsci.edu/portal/Mashup/Clients/Mast/Portal.html" in text
    assert scan_text(text) == []


@pytest.mark.parametrize("leak", [
    r"C:\Users\x", "D:/AO_Artifacts/x", "cygnus:Cygnus/data", "client_secret = 'x'",
    "refresh_token: abc", "a@b.com",
])
def test_scan_text_flags(leak):
    assert scan_text(f"prefix {leak} suffix")


def test_scan_text_ignores_urls():
    assert scan_text("see https://gea.esac.esa.int/archive/ and mast:TESS/product/x") == []


# ---------------------------------------------------------------- markdown safety
def test_markdown_escapes_html_and_unsafe_links():
    r = markdown.render("# T\n\n<script>alert(1)</script> [x](javascript:alert(1)) **b** `<i>`")
    assert "<script>" not in r.html and "&lt;script&gt;" in r.html
    assert "javascript:" not in r.html
    assert "<strong>b</strong>" in r.html and "<code>&lt;i&gt;</code>" in r.html


def test_markdown_hides_standalone_comments_but_preserves_code_examples():
    result = markdown.render(
        '# Status\n\n<!-- sync-marker -->\n\nVisible status.\n\n'
        '```text\n<!-- sync-marker -->\n```\n'
    )
    assert '<p>&lt;!-- sync-marker --&gt;</p>' not in result.html
    assert '<p>Visible status.</p>' in result.html
    assert '<pre><code class="lang-text">&lt;!-- sync-marker --&gt;</code></pre>' in result.html


def test_markdown_tables_lists_and_toc():
    r = markdown.render("# Title\n\n## A\n\n- one\n  - nested\n- two\n\n| h | k |\n| --- | --- |\n| `a|b` | 2 |\n",
                        demote_h1=True)
    assert r.title == "Title" and "<h1" not in r.html
    assert r.toc == [(2, "a", "A")]
    assert r.html.count("<ul>") == 2
    assert '<td data-label="h"><span class="cell-val"><code>a|b</code></span></td>' in r.html


def test_markdown_tables_expose_cell_labels_for_narrow_layouts():
    r = markdown.render("| Target | Blocker |\n| --- | --- |\n| TOI-1 | none |")
    assert 'data-responsive="cards"' in r.html
    assert 'data-label="Target"' in r.html
    assert 'data-label="Blocker"' in r.html


def test_markdown_tables_wrap_mixed_inline_content_in_one_cell_child():
    r = markdown.render("| Status |\n| --- |\n| **bold** trailing text |")
    assert '<td data-label="Status"><span class="cell-val"><strong>bold</strong> trailing text</span></td>' in r.html


# ---------------------------------------------------------------- snapshot mapping
def test_snapshot_row_sanitized():
    row = {"service": "gaia", "pack_dir": "gaia", "product_id": "p1", "dest_rel": "x\\y.csv", "state": "drive_only",
           "bytes": "123", "sha256": "", "url": "https://gea.esac.esa.int/", "extra_json": json.dumps({"dest_rel": "a", "nrows": 5}),
           "note": "verified_md5@cygnus:Cygnus/data/tier1/02_gaia; local_deleted@2026-09-23T22:32:45Z"}
    out = sanitize_row(row)
    assert "dest_rel" not in out and "dest_rel" not in out["extra"]
    assert out["bytes"] == 123 and out["sha256"] is None           # missing stays missing
    assert out["extra"] == {"nrows": 5}
    assert out["note"].startswith("Upload verified") and "cygnus:" not in out["note"]


# ---------------------------------------------------------------- build: boundary
def test_build_publication_boundary(built):
    wt, out, res = built
    catalog = json.loads((out / "data" / "catalog.json").read_text(encoding="utf-8"))
    ids = {c["id"] for c in catalog["collections"]}
    assert ids == {"docs", "camp", "soft", "runs", "cands"}
    assert [w["id"] for w in catalog["withdrawn"]] == ["gone"]
    # draft: no page, no files, not in catalog
    assert not (out / "collections" / "hidden-draft").exists()
    assert not (out / "files" / "hidden-draft").exists()
    # withdrawn: tombstone page only
    tomb = (out / "collections" / "gone" / "index.html").read_text(encoding="utf-8")
    assert "withdrawn on" in tomb and "superseded" in tomb
    assert not (out / "files" / "gone").exists()
    # restricted file listed but never copied
    assert (out / "files" / "soft" / "tbl" / "table.csv").is_file()
    assert not list(out.rglob("secret.csv"))
    soft = (out / "collections" / "soft" / "index.html").read_text(encoding="utf-8")
    assert "license pending" in soft
    # unresolved related ref is dropped with a warning, not rendered
    assert any("collection:ghost" in w for w in res.warnings)


def test_empty_repository_omits_filter_controls(worktree):
    for manifest in (worktree / "publish" / "collections").glob("*.json"):
        manifest.unlink()
    out, _ = do_build(worktree)
    html = (out / "repository" / "index.html").read_text(encoding="utf-8")
    assert "No repository entries published" in html
    assert "data-filter" not in html
    assert "data-result-count" not in html
    assert "search-wrap" not in html
    assert "kbd-hint" not in html


def test_repository_search_shows_keyboard_hint(built):
    _, out, _ = built
    html = (out / "repository" / "index.html").read_text(encoding="utf-8")
    assert re.search(
        r'<div class="search-wrap">\s*<input id="q" type="search"[^>]*>\s*'
        r'<kbd class="kbd-hint" aria-hidden="true">/</kbd>\s*</div>',
        html,
    )


def test_home_status_shows_build_timestamp(built):
    _, out, _ = built
    html = (out / "about" / "index.html").read_text(encoding="utf-8")
    assert 'Status at build time <span class="count">read 2026-01-04T00:00:00Z</span>' in html


def test_methods_page_offers_compact_and_full_definition_modes(built):
    _, out, _ = built
    html = (out / "methods" / "index.html").read_text(encoding="utf-8")
    assert 'data-methods-mode="compact"' in html
    assert 'data-methods-mode="full"' in html
    assert 'data-methods-panel="compact"' in html
    assert 'data-methods-panel="full"' in html
    assert "The full fixture definition." in html


def test_methods_script_clears_stale_anchors_and_respects_reduced_motion(built):
    _, out, _ = built
    js = (out / "static" / "site.js").read_text(encoding="utf-8")
    assert 'behavior: reduceMotion ? "auto" : "smooth"' in js
    assert '"instant"' not in js
    assert re.search(
        r'if \(!panel \|\| panel\.dataset\.methodsPanel !== mode\)\s*\{\s*'
        r'history\.replaceState\(null, "", window\.location\.pathname \+ window\.location\.search\)',
        js,
    )


def test_site_script_supports_repository_shortcut_and_toc_tracking(built):
    _, out, _ = built
    js = (out / "static" / "site.js").read_text(encoding="utf-8")
    assert 'document.addEventListener("keydown"' in js
    assert 'e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey' in js
    assert 'focused.matches("input, textarea, select") || focused.isContentEditable' in js
    assert re.search(r"e\.preventDefault\(\);\s*input\.focus\(\);\s*input\.select\(\);", js)
    assert 'typeof IntersectionObserver === "function"' in js
    assert 'toc.querySelectorAll(\'ol:not([hidden]) a[href^="#"]\')' in js
    assert 'activeLink.setAttribute("aria-current", "location")' in js
    assert 'activeLink.removeAttribute("aria-current")' in js
    assert "observer.disconnect();" in js
    assert "observer.observe(section.heading);" in js
    assert re.search(
        r'toc\.hidden = toc\.dataset\.methodsToc !== mode;\s*\}\);\s*if \(refreshToc\) refreshToc\(\);',
        js,
    )
    assert 'toc.addEventListener("click"' in js
    assert 'window.addEventListener("hashchange", syncHash)' in js


def test_site_script_tracks_toc_at_page_bottom_and_without_observer(built):
    _, out, _ = built
    js = (out / "static" / "site.js").read_text(encoding="utf-8")
    assert "window.innerHeight + window.scrollY >= root.scrollHeight - 2 && window.scrollY > 0" in js
    assert "if (isAtPageBottom()) return sections[sections.length - 1];" in js
    assert 'window.addEventListener("scroll", trackScroll, { passive: true })' in js
    assert 'window.removeEventListener("scroll", trackScroll)' in js
    assert "scrollFrame = window.requestAnimationFrame(" in js
    assert "window.cancelAnimationFrame(scrollFrame)" in js
    assert "if (!observer || atBottom !== wasAtBottom) syncScroll();" in js


def test_site_script_keeps_anchor_active_during_smooth_scroll(built):
    _, out, _ = built
    js = (out / "static" / "site.js").read_text(encoding="utf-8")
    assert re.search(r"function syncScroll\(\) \{\s*if \(anchorScrollTimer !== undefined\) return;", js)
    assert re.search(
        r"function selectAnchor\(section\) \{\s*clearTimeout\(anchorScrollTimer\);\s*"
        r"anchorScrollTimer = setTimeout\(endAnchorScroll, 600\);",
        js,
    )
    assert 'if ("onscrollend" in document) document.addEventListener("scrollend", endAnchorScroll)' in js
    assert 'document.removeEventListener("scrollend", endAnchorScroll)' in js
    assert re.search(r"if \(section\) \{\s*selectAnchor\(section\);\s*\} else", js)
    assert "if (section) selectAnchor(section);" in js


def test_site_script_passes_node_syntax_check(built):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for the JavaScript syntax check")
    _, out, _ = built
    subprocess.run([node, "--check", str(out / "static" / "site.js")], check=True)


def test_copy_script_uses_shared_live_status(built):
    _, out, _ = built
    js = (out / "static" / "site.js").read_text(encoding="utf-8")
    assert not re.search(r'btn\.setAttribute\(\s*[\'\"]aria-live', js)
    assert 'copyStatus.setAttribute("role", "status")' in js
    assert 'copyStatus.setAttribute("aria-live", "polite")' in js
    assert "document.body.appendChild(copyStatus)" in js


def test_document_table_css_fits_wide_and_narrow_views(built):
    _, out, _ = built
    css = (out / "static" / "site.css").read_text(encoding="utf-8")
    assert ".doc-body table { font-size: var(--fs-sm); table-layout: fixed;" in css
    assert ".doc-body td { min-width: 0;" in css
    assert ".doc-body thead th { white-space: normal;" in css


def test_card_table_css_supports_site_tables(built):
    _, out, _ = built
    css = (out / "static" / "site.css").read_text(encoding="utf-8")
    mobile = re.search(r'@media screen and \(max-width: 759px\) \{(.*?)^\}', css, re.DOTALL | re.MULTILINE)
    assert mobile
    cards = mobile[1]
    wrapper = '.table-wrap[data-responsive="cards"]'
    assert re.search(rf"(?m)^\s*{re.escape(wrapper)}\s*\{{", cards)
    cells = re.search(
        rf"{re.escape(wrapper)} td,\s*{re.escape(wrapper)} \.measured-table td\s*\{{([^}}]*)\}}",
        cards,
    )
    assert cells
    for rule in ("display: grid;", "grid-template-columns: minmax(7.5rem, 34%) minmax(0, 1fr);",
                 "min-width: 0;", "max-width: none;", "white-space: normal;", "text-align: left;",
                 "overflow-wrap: anywhere;", "border-bottom: 1px solid var(--grid);"):
        assert rule in cells[1]
    assert f"{wrapper} caption," in cards
    assert f"{wrapper} td:last-child {{ border-bottom: 0; }}" in cards


def test_measured_table_css_preserves_desktop_column_widths(built):
    _, out, _ = built
    css = (out / "static" / "site.css").read_text(encoding="utf-8")
    for rule in (
        ".measured-table th { white-space: nowrap; }",
        ".measured-table td.id { min-width: 14ch; max-width: 22ch; }",
        ".measured-table td.small { white-space: normal; overflow-wrap: break-word; }",
        ".measured-table td:nth-child(3) { min-width: 8ch; }",
        ".measured-table td:nth-child(4) { min-width: 11ch; }",
        ".measured-table td:nth-child(5) { min-width: 16ch; }",
    ):
        assert rule in css
    value = re.search(r"\.measured-table td\.measured-val\s*\{([^}]*)\}", css)
    assert value
    for rule in ("min-width: 24ch;", "text-align: left;", "font-family: var(--font-mono);", "font-size: var(--fs-sm);",
                 "white-space: normal;", "overflow-wrap: anywhere;"):
        assert rule in value[1]


def test_print_table_css_resets_measured_column_widths(built):
    _, out, _ = built
    css = (out / "static" / "site.css").read_text(encoding="utf-8")
    printed = re.search(r"@media print \{(.*?)^\}", css, re.DOTALL | re.MULTILINE)
    assert printed
    assert "table { table-layout: fixed; }" in printed[1]
    reset = re.search(r"^\s*(th, td,[^{}]+)\{([^{}]+)\}", printed[1], re.MULTILINE)
    assert reset
    selectors = {selector.strip() for selector in reset[1].split(",")}
    assert {
        ".measured-table th", ".measured-table td", ".measured-table td.id", ".measured-table td.measured-val",
        ".measured-table td:nth-child(3)", ".measured-table td:nth-child(4)", ".measured-table td:nth-child(5)",
        "td.id", "td.wrap-any", ".candidates-table td.id", ".nowrap", ".state",
    } <= selectors
    for rule in ("min-width: 0;", "max-width: none;", "white-space: normal;", "overflow-wrap: anywhere;"):
        assert rule in reset[2]


def test_atlas_all_sky_plate_draws_concentric_markers_for_active_leads():
    plate = atlas.render_all_sky_plate({
        "lead-one": {"name": "Lead one", "ra": 0, "dec": 0, "kind": "lead"},
        "lead-two": {"name": "Lead two", "ra": 120, "dec": 40, "kind": "lead"},
        "known": {"name": "Known", "ra": 80, "dec": 10, "kind": "known"},
        "survey": {"name": "Survey", "ra": 300, "dec": -20, "kind": "survey"},
    })
    assert plate["lead_count"] == 2
    svg = ElementTree.fromstring(plate["svg"])
    rings = svg.findall("circle[@class='atlas-reticle']")
    dots = svg.findall("circle[@class='atlas-pt-lead']")
    assert [ring.get("r") for ring in rings] == ["5.5", "5.5"]
    assert [dot.get("r") for dot in dots] == ["2.2", "2.2"]
    ring_centers = {(ring.get("cx"), ring.get("cy")) for ring in rings}
    assert len(ring_centers) == 2
    assert ring_centers == {(dot.get("cx"), dot.get("cy")) for dot in dots}


def test_atlas_locator_plate_escapes_its_label_and_omits_inline_styles():
    name = 'Fixture "<target>" & companion'
    frame = "ICRS <epoch> 'quoted' & frame"
    markup = atlas.render_locator_plate(name, 15, -30, frame=frame, is_lead=True)
    svg = ElementTree.fromstring(markup)
    assert svg.get("aria-label") == f"Sky position of {name} ({frame})"
    assert "style=" not in markup


def test_atlas_audit_and_navigation_css_contract(built):
    _, out, _ = built
    css = (out / "static" / "site.css").read_text(encoding="utf-8")
    for selector in (".atlas-plate", ".audit-bar", ".toc a.is-active", '.kbd-hint[aria-hidden="true"]'):
        assert re.search(rf"(?m)^\s*{re.escape(selector)}\s*\{{", css), selector


def test_sky_theme_defines_one_palette_per_theme_and_rescopes_aliases(built):
    _, out, _ = built
    css = (out / "static" / "sky-theme.css").read_text(encoding="utf-8")
    rules = re.findall(r'(?m)^(:root[^\n{]*)\s*\{([^{}]*)\}', css)
    assert [selector.strip() for selector, _ in rules] == [":root", ':root[data-theme="light"]']
    aliases = {
        "bg": "var(--sky-0)", "surface": "var(--solid)", "surface-sunk": "var(--solid-2)",
        "rule": "var(--line)", "rule-strong": "var(--line-2)", "grid": "var(--line)",
        "s-passed": "var(--pass)", "s-failed": "var(--fail)", "s-inconclusive": "var(--warn)",
        "s-not_tested": "var(--none)", "font-ui": "var(--sans)", "font-mono": "var(--mono)",
        "font-serif": "var(--serif)", "focus": "0 0 0 2px var(--surface), 0 0 0 4px var(--accent)",
    }
    for (_, declarations), scheme, accent, accent_on in zip(
        rules, ("dark", "light"), ("#e8bc72", "#7b4b14"), ("#161108", "#fbf9f4"), strict=True
    ):
        pairs = re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", declarations)
        tokens = dict(pairs)
        assert len(tokens) == len(pairs)
        assert f"color-scheme: {scheme};" in declarations
        assert tokens["--accent"] == tokens["--accent-ink"] == accent
        assert tokens["--accent-on"] == accent_on
        assert {name: tokens[f"--{name}"] for name in aliases} == aliases
        assert "--shadow" in tokens


def test_site_serves_self_hosted_strait_and_dosis_fonts(built):
    _, out, _ = built
    font_css = (out / "static" / "cygnus-fonts.css").read_text(encoding="utf-8")
    theme_css = (out / "static" / "sky-theme.css").read_text(encoding="utf-8")
    page = (out / "about" / "index.html").read_text(encoding="utf-8")
    for name in ("Strait-Regular.woff2", "Dosis-ExtraLight.woff2", "MeasureSymbols-Regular.woff2"):
        assert re.search(r"@font-face\s*\{[^}]*fonts/" + re.escape(name), font_css)
        assert (out / "static" / "fonts" / name).read_bytes().startswith(b"wOF2")
    assert '--serif: "Strait",' in theme_css
    assert '--sans: "Strait",' in theme_css
    assert '--mono: "Dosis",' in theme_css
    assert "static/cygnus-fonts.css" in page
    assert "static/fonts/Strait-Regular.woff2" in page
    assert "static/fonts/Dosis-ExtraLight.woff2" in page


def test_build_never_leaks_private_values(built):
    wt, out, _ = built
    assert scan_for_leaks(out) == []
    everything = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in out.rglob("*") if p.is_file())
    assert "private.fits" not in everything          # ledger local_path never exported
    assert "local_path" not in everything
    doc = (out / "files" / "docs" / "spec" / "SPEC.md").read_text(encoding="utf-8")
    assert "[private path]" in doc and "[private Drive store]" in doc


def test_download_checksums_match_catalog(built):
    _, out, _ = built
    catalog = json.loads((out / "data" / "catalog.json").read_text(encoding="utf-8"))
    files = [f for c in catalog["collections"] for i in c["items"] for f in i["files"]]
    assert files
    for f in files:
        data = (out / f["url"].lstrip("/")).read_bytes()
        assert hashlib.sha256(data).hexdigest() == f["sha256"] and len(data) == f["bytes"]


def test_leak_in_unredacted_config_aborts_build(worktree):
    site = json.loads((worktree / "publish" / "site.json").read_text(encoding="utf-8"))
    site["footer_note"] = "mirror at D:\\AO_Artifacts\\x"
    (worktree / "publish" / "site.json").write_text(json.dumps(site), encoding="utf-8")
    with pytest.raises(PublicationError, match="leak scan failed"):
        do_build(worktree)
    assert not (worktree.parent / "site").exists()


def test_build_opens_ledger_read_only(worktree):
    path = worktree / "state" / "ledger.sqlite"
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    do_build(worktree)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    led = Ledger.open_readonly(path)
    try:
        with pytest.raises(Exception):
            led.add_product("X", "y")
    finally:
        led.close()


def test_duplicate_page_ids_rejected(worktree):
    extra = coll("docs2", items=[{"id": "spec", "kind": "document", "source": "SPEC.md"}])
    (worktree / "publish" / "collections" / "docs2.json").write_text(json.dumps(extra), encoding="utf-8")
    with pytest.raises(PublicationError, match="claimed by both"):
        do_build(worktree)


# ---------------------------------------------------------------- build: candidate rules
@pytest.mark.parametrize("candidate_id", [
    "CYG-2026-09-TOI224.01", "CYG-2026-09-TOI2666.01", "CYG-2026-09-TOI3500.02",
])
def test_published_candidate_record_validates_strictly(candidate_id):
    path = Path(__file__).resolve().parents[1] / "publish" / "candidates" / f"{candidate_id}.json"
    CandidateRecord.load(path).validate_strict()


def test_candidate_page_preserves_claim_rules(built):
    _, out, _ = built
    html = (out / "candidates" / "CYG-FX-0001" / "index.html").read_text(encoding="utf-8")
    assert "not an official" in html
    assert "depiction-section" not in html and "t4-system-plate" not in html
    assert 'aria-current="step">Unverified lead' in html
    for state in ("state--passed", "state--not_tested", "state--inconclusive"):
        assert state in html
    assert "Not tested" in html and "Inconclusive" in html
    assert "±150" in html and "ppm" in html
    assert "VSX" in html and "as of" in html.lower()
    dossier = (out / "files" / "cands" / "c1" / "CYG-FX-0001-dossier.md").read_text(encoding="utf-8")
    assert "CYGNUS CANDIDATE DOSSIER" in dossier and "not an official designation" in dossier


def test_candidate_audit_bar_uses_non_scaling_strokes(built):
    _, out, _ = built
    html = (out / "candidates" / "CYG-FX-0001" / "index.html").read_text(encoding="utf-8")
    audit_bar = re.search(r'<svg class="audit-bar"[^>]*>.*?</svg>', html, re.DOTALL)
    assert audit_bar is not None
    segments = ElementTree.fromstring(audit_bar.group()).findall("rect")
    assert {segment.get("class") for segment in segments} == {"seg-passed", "seg-inconclusive", "seg-not-tested"}
    assert all(segment.get("vector-effect") == "non-scaling-stroke" for segment in segments)


def test_candidate_promotion_with_untested_audit_is_refused(worktree):
    path = worktree / "publish" / "candidates" / "CYG-FX-0001.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["evidence_level"] = "vetted_candidate"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(Exception, match="unverified_lead"):
        do_build(worktree)


def test_candidate_ledger_disagreement_is_refused(worktree):
    path = worktree / "publish" / "candidates" / "CYG-FX-0001.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["evidence_level"] = "vetted_candidate"
    raw["audit"] = {k: "passed" for k in raw["audit"]}
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(PublicationError, match="ledger says"):
        do_build(worktree)


def _attach_depiction(worktree, **depiction_params):
    manifest = worktree / "publish/collections/cands.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["items"][0]["params"] = {"depiction": {"spec": "publish/files/depiction_spec.json", **depiction_params}}
    manifest.write_text(json.dumps(data), encoding="utf-8")


def _depiction_record(worktree, evidence_level="independently_supported_candidate"):
    path = worktree / "publish/candidates/CYG-FX-0001.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw.update(evidence_level=evidence_level, audit={"centroid_shift": "passed", "repeat_epoch": "passed"})
    path.write_text(json.dumps(raw), encoding="utf-8")
    led = Ledger(worktree / "state/ledger.sqlite")
    try:
        led.add_candidate(raw["candidate_id"], evidence_level=evidence_level)
    finally:
        led.close()
    if evidence_level == "independently_supported_candidate":
        spec = depiction.build_depiction_spec(raw, {"teff_k": 5800, "a_rstar": 30, "rp_rearth": 2})
        (worktree / "publish/files/depiction_spec.json").write_text(json.dumps(spec), encoding="utf-8")
    return raw


@pytest.mark.parametrize("evidence", ["unverified_lead", "vetted_candidate"])
def test_candidate_depiction_refuses_lower_evidence_before_reading_spec(worktree, evidence):
    _depiction_record(worktree, evidence)
    _attach_depiction(worktree)
    with pytest.raises(PublicationError, match=f"T4 depiction requires.*{evidence}"):
        do_build(worktree)


def test_candidate_depiction_refuses_nonpassed_audit(worktree):
    _depiction_record(worktree)
    path = worktree / "publish/candidates/CYG-FX-0001.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["audit"]["centroid_shift"] = "inconclusive"
    path.write_text(json.dumps(raw), encoding="utf-8")
    _attach_depiction(worktree)
    with pytest.raises(PublicationError, match="centroid_shift"):
        do_build(worktree)


def test_candidate_depiction_refuses_spec_for_another_object(worktree):
    raw = _depiction_record(worktree)
    path = worktree / "publish/files/depiction_spec.json"
    path.write_text(json.dumps(depiction.build_depiction_spec(raw | {"candidate_id": "CYG-OTHER"})), encoding="utf-8")
    _attach_depiction(worktree)
    with pytest.raises(PublicationError, match="candidate_id"):
        do_build(worktree)


@pytest.mark.parametrize("image", ["publish/files/../escape.png", "reports/escape.png"])
def test_candidate_depiction_refuses_escaping_concept_image(worktree, image):
    _depiction_record(worktree)
    _attach_depiction(worktree, concept_image=image)
    with pytest.raises(PublicationError, match="relative path|publish/files"):
        do_build(worktree)


@pytest.mark.parametrize("in_worktree", [False, True])
def test_candidate_depiction_refuses_symlinks_outside_public_files(worktree, in_worktree):
    _depiction_record(worktree)
    outside = (worktree / "reports" if in_worktree else worktree.parent) / "escape.png"
    outside.parent.mkdir(exist_ok=True)
    outside.write_bytes(b"fixture")
    try:
        (worktree / "publish/files/symlink.png").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable in this environment")
    _attach_depiction(worktree, concept_image="publish/files/symlink.png")
    with pytest.raises(PublicationError, match="publish/files"):
        do_build(worktree)


def test_candidate_depiction_builds_plate_and_concept_provenance(worktree):
    _depiction_record(worktree)
    image = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLttAAAAABJRU5ErkJggg=="
    )
    (worktree / "publish/files/concept.png").write_bytes(image)
    _attach_depiction(worktree, concept_image="publish/files/concept.png", concept_caption="A schematic <view>.")
    out, result = do_build(worktree)
    html = (out / "candidates/CYG-FX-0001/index.html").read_text(encoding="utf-8")
    assert 'class="section depiction-section"' in html and 'class="t4-system-plate"' in html
    assert "T4 system plate drawn from measured geometry without unmeasured surface detail." in html
    assert "5800 K" in html
    assert "Artist's impression · model-constrained" in html
    assert "A schematic &lt;view&gt;." in html
    assert "Measured constraints vs. Unmeasured artistic choices" in html
    assert "Stellar effective temperature" in html and "exact albedo" in html
    url = "/files/cands/c1/concept.png"
    assert f'src="{url}"' in html
    assert (out / url.lstrip("/")).read_bytes() == image
    assert any(f["url"] == url and f["media"] == "image/png" for f in result.files)
    assert scan_for_leaks(out) == []

    _attach_depiction(worktree)
    out, _ = do_build(worktree)
    html = (out / "candidates/CYG-FX-0001/index.html").read_text(encoding="utf-8")
    assert 'class="t4-system-plate"' in html
    assert "Artist's impression" not in html and not (out / url.lstrip("/")).exists()


def test_empty_candidates_state(worktree):
    (worktree / "publish" / "collections" / "cands.json").unlink()
    out, _ = do_build(worktree)
    html = (out / "candidates" / "index.html").read_text(encoding="utf-8")
    assert "No candidate dossiers have been published" in html
    assert "<strong>1</strong> candidate record" in html   # ledger count, reported not invented


# ---------------------------------------------------------------- build: metadata mapping
def test_campaign_draft_and_step_status(built):
    _, out, _ = built
    html = (out / "campaigns" / "fx-01" / "index.html").read_text(encoding="utf-8")
    assert "Draft campaign — no results" in html
    assert "queued; not yet executed" in html            # comment preserved from YAML
    assert "state--verified" in html and "state--planned" in html   # from module register
    assert "not set" in html                             # null threshold not invented


def test_restricted_archive_manifest_builds_without_a_manifest_bar(built):
    """A restricted manifest is listed with its note but must not crash or render as retrieved."""
    _, out, _ = built
    home = (out / "index.html").read_text(encoding="utf-8")
    assert ">early</a>" not in home
    soft = (out / "collections" / "soft" / "index.html").read_text(encoding="utf-8")
    assert "superseded by the later run" in soft


def test_every_published_campaign_step_resolves_to_a_register_row():
    """Executed steps must not render as "status unknown" on the public campaign pages."""
    from cygnus.publish import safety, sources

    wt = Path(__file__).resolve().parents[1]
    register = sources.load_module_register(wt / "ANALYSIS_STACK.md", "Layer-2 module register")
    unresolved = []
    checked = 0
    for coll in sorted((wt / "publish" / "collections").glob("*.json")):
        manifest = json.loads(coll.read_text(encoding="utf-8"))
        if manifest.get("status") != "published":
            continue                                     # drafts are not built into pages
        for item in manifest.get("items", []):
            if item.get("kind") != "campaign":
                continue
            path = safety.resolve_source(wt, "campaign", item["source"])
            camp = sources.load_campaign(path)
            for step in camp["steps"]:
                checked += 1
                if sources.module_for_step(step["name"], register) is None:
                    unresolved.append(f"{coll.name}: {item['id']}: {step['name']}")
    assert checked > 0
    assert unresolved == [], "campaign steps with no register row:\n" + "\n".join(unresolved)


def test_run_measurements_and_unresolved_products(built):
    _, out, _ = built
    html = (out / "collections" / "runs" / "index.html").read_text(encoding="utf-8")
    assert "prod-A-missing" in html and "unresolved" in html
    assert "https://mast.stsci.edu/x" in html


# ---------------------------------------------------------------- built UI: structure
def _card_tables(out, page):
    html = (out / page).read_text(encoding="utf-8")
    tables = re.findall(r'<div\b[^>]*\bdata-responsive="cards"[^>]*>\s*(<table\b.*?</table>)',
                        html, re.DOTALL)
    return [ElementTree.fromstring(table) for table in tables]


def _assert_card_rows(table, labels):
    headers = table.findall("./thead/tr/th")
    assert [header.text for header in headers] == labels
    assert all(header.get("scope") == "col" for header in headers)
    rows = table.findall("./tbody/tr")
    assert rows
    for row in rows:
        cells = row.findall("td")
        assert [cell.get("data-label") for cell in cells] == labels
        for cell in cells:
            assert len(cell) <= 1
            if len(cell):
                assert not (cell.text or "").strip()
                assert not (cell[0].tail or "").strip()


def test_candidate_measured_signal_uses_wrapping_card_cells(worktree):
    record = worktree / "publish/candidates/CYG-FX-0001.json"
    data = json.loads(record.read_text(encoding="utf-8"))
    historical_value = ("The original event was recorded before the localization review. " * 11).strip()
    data["measured"]["superseded_bottom_line_2026-09-27"] = {"value": historical_value}
    record.write_text(json.dumps(data), encoding="utf-8")
    out, _ = do_build(worktree)

    page = "candidates/CYG-FX-0001/index.html"
    measured, = _card_tables(out, page)
    assert measured.get("class") == "measured-table"
    _assert_card_rows(measured, ["Quantity", "Value", "Unit", "Uncertainty", "Method"])
    assert measured.find("./thead/tr/th[2]").attrib == {"scope": "col"}
    values = measured.findall("./tbody/tr/td[@data-label='Value']")
    assert [value.text for value in values] == ["1200", historical_value]
    assert all(value.get("class") == "measured-val" for value in values)
    assert '<td class="num">1200' in (out / page).read_text(encoding="utf-8")


def test_ranked_leads_cards_keep_audit_badges_in_one_cell(built):
    _, out, _ = built
    ranked, = _card_tables(out, "candidates/index.html")
    assert ranked.get("class") == "candidates-table"
    assert ranked.find("caption") is not None
    _assert_card_rows(ranked, ["Working ID", "Evidence", "Audit", "Bottom line", "Next test"])
    audit = ranked.find("./tbody/tr/td[@data-label='Audit']")
    badges, = audit
    assert badges.get("class") == "audit-badges"
    assert [badge.text for badge in badges] == ["1 passed", "1 inconclusive", "1 not tested"]


def test_search_log_tables_use_labeled_cards(worktree):
    manifest = worktree / "publish/data/tier1-pack/early.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["rows"] = [{
        "product_id": "prod-B", "state": "excluded", "note": "Outside the fixture footprint.",
        "retrieved_utc": None, "bytes": None, "sha256": None, "endpoint": None, "query": None,
    }]
    manifest.write_text(json.dumps(data), encoding="utf-8")
    collection = worktree / "publish/collections/soft.json"
    data = json.loads(collection.read_text(encoding="utf-8"))
    item = next(item for item in data["items"] if item["id"] == "early")
    del item["access"], item["access_note"]
    collection.write_text(json.dumps(data), encoding="utf-8")
    out, _ = do_build(worktree)

    runs, exclusions = _card_tables(out, "log/index.html")
    _assert_card_rows(runs, ["Run", "Script", "Status", "Started (UTC)", "Finished (UTC)", "Recorded summary"])
    _assert_card_rows(exclusions, ["Pack", "Product / probe", "State", "When (UTC)", "Recorded reason"])
    assert exclusions.find("./tbody/tr/td[@data-label='Product / probe']").text == "prod-B"


def test_explorer_closes_target_filters_at_tour_start_and_on_manual_selection():
    path = Path(__file__).resolve().parents[1] / "design-system/mockups/explorer/explorer.js"
    source = path.read_text(encoding="utf-8")
    tour = re.search(r"^  async function startTour\(\) \{\n(.*?)^  \}", source, re.DOTALL | re.MULTILINE)
    assert tour
    before_loop, _, loop = tour[1].partition("for (const t of order)")
    assert "const tf = $('#target-filters');" in before_loop
    assert "if (tf) tf.open = false;" in before_loop
    assert tour[1].count("tf.open = false;") == 1
    assert "await select(t, { fromTour: true });" in loop
    select = re.search(r"^  function select\(t, [^\n]+\n(.*?)^  \}", source, re.DOTALL | re.MULTILINE)
    assert select
    assert "const tf = $('#target-filters');" in select[1]
    assert "if (tf && !fromTour) tf.open = false;" in select[1]
    assert select[1].count("tf.open = false;") == 1
    assert "showPanel(trigger, !fromTour);" in select[1]


class _PageAudit(HTMLParser):
    def __init__(self):
        super().__init__()
        self.h1 = 0
        self.links: list[str] = []
        self.ids: set[str] = set()
        self.lang = None
        self.main = False
        self.skip = False
        self.imgs_without_alt = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "html":
            self.lang = a.get("lang")
        if tag == "h1":
            self.h1 += 1
        if tag == "main":
            self.main = True
        if "id" in a:
            self.ids.add(a["id"])
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
            if a.get("class") == "skip" and a["href"] == "#main":
                self.skip = True
        if tag == "img" and "alt" not in a:
            self.imgs_without_alt += 1


def test_every_page_is_structurally_sound_and_links_resolve(built):
    _, out, _ = built
    pages = sorted(out.rglob("*.html"))
    assert len(pages) >= 10
    for page in pages:
        audit = _PageAudit()
        audit.feed(page.read_text(encoding="utf-8"))
        rel = page.relative_to(out).as_posix()
        assert audit.lang == "en", rel
        assert audit.h1 == 1, rel
        assert audit.main and audit.skip, rel
        assert audit.imgs_without_alt == 0, rel
        for href in audit.links:
            if href.startswith(("http://", "https://", "mailto:")):
                continue
            path, _, frag = href.partition("#")
            if not path:
                assert frag in audit.ids, f"{rel}: dangling #{frag}"
                continue
            target = out / path.lstrip("/")
            if path.endswith("/"):
                target = target / "index.html"
            assert target.is_file(), f"{rel}: broken link {href}"


def test_pages_use_only_self_hosted_assets(built):
    _, out, _ = built
    for page in out.rglob("*.html"):
        html = page.read_text(encoding="utf-8")
        for src in re.findall(r'(?:src|href)="([^"]+\.(?:css|js|svg))"', html):
            assert src.startswith("/static/"), f"{page.name}: external asset {src}"
        assert "style=" not in html, f"{page.name}: inline style breaks CSP"
        assert "<script>" not in html, f"{page.name}: inline script breaks CSP"


def test_reading_pages_start_with_unpressed_sky_theme(built):
    _, out, _ = built
    for page in out.rglob("*.html"):
        if page.relative_to(out).as_posix() == "live/index.html":
            continue
        html = page.read_text(encoding="utf-8")
        assert 'data-theme=' not in html, page
        toggle = re.search(r'<button\b([^>]*\bdata-theme-toggle\b[^>]*)>([^<]+)</button>', html)
        assert toggle, page
        attributes, label = toggle.groups()
        assert 'type="button"' in attributes
        assert 'aria-pressed="false"' in attributes
        assert "hidden" in attributes
        assert label == "Theme: Sky"


def test_template_headings_have_no_trailing_periods(built):
    _, out, _ = built
    for page in out.rglob("*.html"):
        html = page.read_text(encoding="utf-8")
        headings = re.findall(r'<h[1-6]\b[^>]*>(.*?)</h[1-6]>', html, flags=re.DOTALL)
        headings += re.findall(r'<p class="callout-title">(.*?)</p>', html, flags=re.DOTALL)
        for heading in headings:
            label = re.sub(r"<[^>]+>", "", heading).strip()
            assert not label.endswith("."), f"{page}: {label}"


@pytest.mark.parametrize("page, text", [
    ("about/index.html", "Cygnus counts these figures at build time."),
    ("candidates/index.html", "Cygnus requires every recorded audit test to pass before promoting"),
    ("candidates/CYG-FX-0001/index.html", "A missing match applies to the services, queries, and dates"),
    ("collections/soft/index.html", "Planned modules are design specifications awaiting implementation."),
    ("log/index.html", "including exclusions, failures, and runs that yielded no leads."),
    ("repository/index.html", "follow the source links to access the data."),
])
def test_publication_and_evidence_copy_is_explicit(built, page, text):
    _, out, _ = built
    assert text in (out / page).read_text(encoding="utf-8")


# ---------------------------------------------------------------- local server
@pytest.mark.parametrize("url", ["/../secret", "/%2e%2e/secret", "/files/..%2f..%2fx", "/.hidden",
                                 "/static/..\\x", "/C:/x", "/nope/"])
def test_safe_resolve_rejects(tmp_path, url):
    (tmp_path / "index.html").write_text("x")
    assert safe_resolve(tmp_path, url) is None


def test_server_serves_only_built_files(built):
    _, out, _ = built
    httpd = make_server(out, port=0)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/files/soft/tbl/table.csv") as r:
            assert r.status == 200 and r.read() == b"a,b\n1,2\n"
            assert "attachment" in r.headers["Content-Disposition"]
            assert "default-src 'self'" in r.headers["Content-Security-Policy"]
            assert r.headers["X-Content-Type-Options"] == "nosniff"
        for bad in ("/../wt/SPEC.md", "/files/soft/sec/secret.csv", "/collections/hidden-draft/"):
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(f"http://127.0.0.1:{port}{bad}")
            assert exc.value.code == 404
        req = urllib.request.Request(f"http://127.0.0.1:{port}/", data=b"x", method="POST")
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req)
        assert exc.value.code == 405
    finally:
        httpd.shutdown()
        httpd.server_close()
