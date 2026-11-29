"""Check the Explorer build, page controls and recorded target groups."""
import importlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest

MOCKUPS = Path(__file__).resolve().parents[1] / 'design-system/mockups'


@pytest.fixture
def explorer(monkeypatch):
    monkeypatch.syspath_prepend(str(MOCKUPS))
    return importlib.import_module('build_explorer')


def test_axes_svg_runs_without_legacy_builder(monkeypatch):
    monkeypatch.setitem(sys.modules, 'build_mockups', None)
    spec = importlib.util.spec_from_file_location('standalone_explorer', MOCKUPS / 'build_explorer.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def body(x, y, left, top):
        return f'<circle cx="{x(5) - left:g}" cy="{y(0.5) - top:g}" r="1"/>'

    svg = ''.join(module.axes_svg(200, 120, (0, 10), (0, 1), 'Time "days"', "Flux 'relative' <1",
                                  [0, 5, 10], [0.5], body))
    assert 'class="plot-frame"' in svg
    assert '>Time &quot;days&quot;</text>' in svg
    assert '>Flux &#x27;relative&#x27; &lt;1</text>' in svg
    assert '>0.500</text>' in svg
    assert '<circle cx="66" cy="36" r="1"/>' in svg


def test_archive_mapping_is_importable_without_requests(monkeypatch):
    monkeypatch.setitem(sys.modules, 'requests', None)
    spec = importlib.util.spec_from_file_location('standalone_archive', MOCKUPS / 'fetch_sky_data.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.EXO_HOSTS['WASP-12'] == 'WASP-12'


@pytest.mark.parametrize(('name', 'expected'), [('Obj (A) -- 1', 'obj-a-1'), ('.. α Cen // B !', 'α-cen-b')])
def test_archive_and_builder_use_matching_slugs(explorer, name, expected):
    archive = importlib.import_module('fetch_sky_data')
    assert archive.slug(name) == explorer.slug(name) == expected


def test_constellation_segments_reference_nearby_bsc_stars(explorer):
    stars, _, const_lines = explorer.load_bsc()
    assert const_lines
    for a, b in const_lines:
        assert 0 <= a < len(stars)
        assert 0 <= b < len(stars)
        assert 0 < explorer.sep_deg(stars[a], stars[b]) < 30


def test_constellation_segments_skip_missing_and_distant_vertices(explorer, monkeypatch):
    # Vega and γ Lyr are close, Canopus is distant, and HR 0 has no row.
    monkeypatch.setattr(explorer, 'CONSTELLATION_POLYLINES', {'Lyr': ((7001, 7178, 2326, 0, 7001),)})
    stars, _, const_lines = explorer.load_bsc()
    [(a, b)] = const_lines
    assert [stars[a][4], stars[b][4]] == ['α Lyr', 'γ Lyr']


@pytest.mark.parametrize('plot', [
    {'type': 'fold', 'window_hours': 2, 'raw': [(-1, 1.0), (1, 1.0)]},
    {'type': 'timeseries', 't_range': (0, 2), 'time_col': 'Time "BJD"'},
])
def test_plot_svg_renders_constant_flux_and_escapes_label(explorer, plot):
    label = 'Flux "relative" \'+1\' <1 & unity'
    svg = explorer.plot_svg({**plot, 'bins': [(0, 1.0), (1, 1.0)], 'label': label})
    parsed = ElementTree.fromstring(svg)
    assert parsed.attrib['aria-label'] == label
    assert 'aria-label="Flux &quot;relative&quot; &#x27;+1&#x27; &lt;1 &amp; unity"' in svg
    assert parsed.find('.//path[@class="raw"]' if plot['type'] == 'fold' else './/path[@class="pts"]') is not None


@pytest.mark.parametrize(('plot', 'xlim', 'size', 'unit'), [
    ({'type': 'timeseries', 't_range': (2458, 2477), 'time_col': 'TIME_stored', 'time_offset_bjd': 2457000},
     (2457.7, 2477.3), (652, 182), 'BTJD'),
    ({'type': 'fold', 'window_hours': 2.5, 'raw': [(-1, 1.0), (1, 1.0)]},
     (-2.5, 2.5), (372, 202), 'h'),
])
def test_plot_svg_exposes_axis_bounds_and_geometry(explorer, plot, xlim, size, unit):
    svg = ElementTree.fromstring(explorer.plot_svg({**plot, 'bins': [(0, 1.0), (1, 1.0)], 'label': 'Flux'}))
    assert svg.attrib['data-plot-type'] == plot['type']
    assert svg.attrib['data-xunit'] == unit
    assert tuple(float(svg.attrib[f'data-{k}']) for k in ('x0', 'x1')) == xlim
    assert tuple(float(svg.attrib[f'data-{k}']) for k in ('y0', 'y1')) == (0.999, 1.001)
    frame = svg.find('./rect[@class="plot-frame"]')
    for data, attr, value in zip(('ml', 'mt', 'pw', 'ph'), ('x', 'y', 'width', 'height'), (58, 10, *size)):
        assert svg.attrib[f'data-{data}'] == frame.attrib[attr] == str(value)
    assert all('style' not in el.attrib for el in svg.iter())


def test_explorer_javascript_syntax():
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node.js is required to check Explorer JavaScript syntax')
    subprocess.run([node, '--check', str(MOCKUPS / 'explorer/explorer.js')], check=True)


def test_explorer_uses_buttons_for_sources():
    page = (MOCKUPS / 'explorer/index.html').read_text(encoding='utf-8')
    assert 'mock-note' not in page
    assert 'href="#sources"' not in page
    assert page.count('data-open="sources">Sources</button>') == 2
    assert '<a class="skip" href="#sky">Skip to sky map</a>' in page


def test_explorer_atlas_controls_and_csp():
    page = (MOCKUPS / 'explorer/index.html').read_text(encoding='utf-8')
    assert re.search(r'<nav\b[^>]*\bid="lead-strip"[^>]*\bhidden\b', page)
    assert '<kbd class="find-kbd" aria-hidden="true">/</kbd>' in page
    assert 'href="explorer.css?v=13"' in page
    assert 'src="explorer.js?v=14"' in page
    for attrs, code in re.findall(r'<script\b([^>]*)>(.*?)</script\s*>', page, re.I | re.S):
        assert 'src=' in attrs and not code.strip()
    assert not re.search(r'<style\b|\sstyle\s*=', page, re.I)


def test_map_groups_do_not_promote_completed_screens(explorer):
    target = {'id': 'toi-12-01', 'status': 'analysed', 'cat': 'analysis'}
    assert explorer.map_group(target, {}, {}) == 'tested'
    assert explorer.map_group(target, {}, {'toi-12-01': {'tier': 'T2'}}) == 'T2'
    assert explorer.map_group(target, {'toi-12-01': {}}, {}) == 'leads'
    assert explorer.map_group({**target, 'system': {'planets': [{}]}}, {}, {}) == 'known'
    assert explorer.map_group({**target, 'status': 'planned'}, {}, {}) == 'other'


def test_latest_tier_can_demote_and_missing_is_not_t0(explorer, tmp_path):
    for run, date, tier in [('a', '2026-10-01T00:00:00Z', 'T2'),
                            ('b', '2026-10-02T00:00:00Z', 'T0')]:
        folder = tmp_path / 'docs/colab_runs' / run
        folder.mkdir(parents=True)
        (folder / 'TIER_MARKS.json').write_text(json.dumps({
            'schema': 'cygnus.colab_tier_audit/1', 'run': run, 'source_utc': date,
            'targets': {'toi-12-01': {'tier': tier, 'run_at': 'T0'},
                        'toi-13-01': {'tier': 'missing'}}}), encoding='utf-8')
    _, tiers = explorer.map_metadata(tmp_path)
    assert tiers['toi-12-01']['tier'] == 'T0'
    assert tiers['toi-12-01']['run'] == 'b'
    assert explorer.map_group({'id': 'toi-13-01', 'status': 'planned'}, {}, tiers) == 'other'


def test_only_public_candidate_items_enter_featured_group(explorer, tmp_path):
    records = tmp_path / 'publish/candidates'
    manifests = tmp_path / 'publish/collections'
    records.mkdir(parents=True)
    manifests.mkdir(parents=True)
    record = {'candidate_id': 'CYG-2026-09-TOI224.01', 'evidence_level': 'unverified_lead',
              'provenance': {'target': 'TOI-224.01 (TIC 70797900)'}}
    (records / 'lead.json').write_text(json.dumps(record), encoding='utf-8')
    manifest = {'status': 'draft', 'items': [{'kind': 'candidate', 'id': 'lead', 'source': 'publish/candidates/lead.json'}]}
    path = manifests / 'leads.json'
    path.write_text(json.dumps(manifest), encoding='utf-8')
    assert explorer.map_metadata(tmp_path)[0] == {}
    manifest['status'] = 'published'
    path.write_text(json.dumps(manifest), encoding='utf-8')
    assert explorer.map_metadata(tmp_path)[0]['toi-224-01']['evidence'] == 'unverified_lead'
    assert explorer.map_metadata(tmp_path)[0]['toi-224-01']['url'] == 'candidates/CYG-2026-09-TOI224.01/'
    manifest['items'][0]['access'] = 'restricted'
    path.write_text(json.dumps(manifest), encoding='utf-8')
    assert explorer.map_metadata(tmp_path)[0] == {}


def test_deduplicate_records_shares_multi_target_entries(explorer):
    shared = {'id': 't2-t3-triage', '_path': 'reports/t2-t3/sky_record.json', 'status': 'completed'}
    single_a = {'id': 'toi-1', '_path': 'campaigns/toi-1/sky_record.json', 'status': 'completed'}
    single_b = {'id': 'toi-2', '_path': 'campaigns/toi-2/sky_record.json', 'status': 'completed'}
    pool, refs = explorer.deduplicate_records({
        'TOI-1': [single_a, shared],
        'TOI-2': [single_b, shared],
    })
    assert len(pool) == 3
    assert refs['TOI-1'][1] == refs['TOI-2'][1]
    assert pool[refs['TOI-1'][1]]['id'] == 't2-t3-triage'
    assert pool[refs['TOI-1'][0]]['id'] == 'toi-1'
    assert pool[refs['TOI-2'][0]]['id'] == 'toi-2'


def test_pages_bundle_flags_files_above_cloudflare_limit(tmp_path):
    tools_dir = Path(__file__).resolve().parents[1] / 'tools'
    spec = importlib.util.spec_from_file_location('build_pages_bundle', tools_dir / 'build_pages_bundle.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    (tmp_path / 'ok.json').write_bytes(b'x' * 100)
    (tmp_path / 'too-big.json').write_bytes(b'x' * 256)
    assert mod.find_oversized_files(tmp_path, limit=200) == [('too-big.json', 256)]
    assert mod.find_oversized_files(tmp_path, limit=256) == []
