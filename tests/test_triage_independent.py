"""Tests of bounded independent-sector diagnostics and source identity."""
import io
from threading import Event
from types import SimpleNamespace

import pytest

from cygnus import t2_independent, t2_triage


def test_gaia_quality_requires_exact_source_and_handles_missing():
    xml = b'''<VOTABLE><RESOURCE><INFO name="QUERY_STATUS" value="OK"/><TABLE>
    <FIELD name="source_id"/><FIELD name="ruwe"/><FIELD name="non_single_star"/>
    <FIELD name="ipd_frac_multi_peak"/><DATA><TABLEDATA><TR><TD>123</TD><TD>1.2</TD><TD>0</TD><TD/></TR></TABLEDATA></DATA>
    </TABLE></RESOURCE></VOTABLE>'''
    fetch = lambda *args, **kwargs: io.BytesIO(xml)
    result = t2_independent.gaia_quality("123", fetch, "date")
    assert result["state"] == "inconclusive"
    assert result["values"] == {"ruwe": 1.2, "non_single_star": 0, "ipd_frac_multi_peak": None}
    assert result["missing"] == ["ipd_frac_multi_peak"]
    assert t2_independent.gaia_quality("124", fetch, "date")["state"] == "not_tested"
    assert t2_independent.gaia_quality("1 OR 1=1", fetch, "date")["state"] == "not_tested"


def test_phase_diagnostics_report_scan_and_odd_even_without_promotion():
    np = pytest.importorskip("numpy")
    from cygnus.t3_packets import _measure_window
    rng = np.random.default_rng(123)
    t = np.arange(0., 25., .005)
    cycle = np.rint((t - 1.) / 4.).astype(int)
    phase = t - (1. + 4. * cycle)
    flux = 1 + rng.normal(0, .0002, len(t))
    flux[np.abs(phase) <= .1] -= np.where(cycle[np.abs(phase) <= .1] % 2, .006, .003)
    secondary_phase = (t - 1.) % 4
    flux[np.abs(secondary_phase - 2.) <= .1] -= .002
    lc = SimpleNamespace(t=t, ok=np.ones(len(t), bool), col={"PDCSAP_FLUX": flux})
    result = t2_independent.phase_diagnostics(lc, {"mid_bjd": 1., "duration_h": 4.8}, [4.], _measure_window)
    alias, = result["aliases"]
    assert result["state"] == "inconclusive"
    assert alias["odd_even"]["odd_mean_ppm"] - alias["odd_even"]["even_mean_ppm"] > 2000
    assert alias["shape"]["triangle_minus_box_chi2"] > 0
    assert alias["secondary"]["deepest"]["phase"] == .5
    assert "false-alarm" in alias["secondary"]["note"]


def _tasoc_row():
    pid = "hlsp_tasoc_tess_ffi_tic00176780257-s0004-cam2-ccd1-c1800_tess_v05_cbv-lc.fits"
    return {"target_name": "176780257", "sequence_number": 4, "provenance_name": "TASOC",
            "dataURL": "mast:HLSP/tasoc/s0004/c1800/0000/0001/7678/0257/" + pid}


def test_extended_inventory_selects_exact_tasoc_and_preserves_unsupported(monkeypatch):
    row = _tasoc_row()
    other = {"target_name": "176780257", "sequence_number": 4, "provenance_name": "TGLC",
             "dataURL": "mast:HLSP/tglc/example.fits"}
    monkeypatch.setattr(t2_triage, "_query_hlsp", lambda *args: [row, other])
    receipt = {}
    products = t2_triage._discover_extended_hlsp({"tic": 176780257, "used_sectors": []}, receipt)
    assert products[0]["data_uri"] == row["dataURL"]
    assert receipt["unvalidated"][0]["data_uri"] == other["dataURL"]
    monkeypatch.setattr(t2_triage, "_query_hlsp", lambda *args: [{**row, "target_name": "1"}])
    with pytest.raises(ValueError, match="Inconsistent"):
        t2_triage._discover_extended_hlsp({"tic": 176780257, "used_sectors": []}, {})


def test_tasoc_reader_converts_ppm_and_uses_both_quality_flags(tmp_path):
    np = pytest.importorskip("numpy")
    fits = pytest.importorskip("astropy.io.fits")
    row = _tasoc_row(); path = tmp_path / row["dataURL"].rsplit("/", 1)[-1]
    n = 90
    cols = [fits.Column(name="TIME", format="D", unit="BJD - 2457000, days", array=1400 + np.arange(n) / 48),
            fits.Column(name="FLUX_RAW", format="D", unit="e-/s", array=np.full(n, 100.)),
            fits.Column(name="FLUX_CORR", format="D", unit="ppm", array=np.arange(n, dtype=float)),
            fits.Column(name="FLUX_CORR_ERR", format="D", unit="ppm", array=np.full(n, 100.)),
            fits.Column(name="FLUX_BKG", format="D", unit="e-/s", array=np.ones(n)),
            fits.Column(name="QUALITY", format="J", array=np.r_[1, np.zeros(n - 1)]),
            fits.Column(name="PIXEL_QUALITY", format="J", array=np.r_[0, 1, np.zeros(n - 2)])]
    primary = fits.PrimaryHDU(); primary.header.update(TICID=176780257, SECTOR=4)
    tab = fits.BinTableHDU.from_columns(cols)
    tab.header.update(TIMEUNIT="d", TIMESYS="TDB", TIMEREF="SOLARSYSTEM", BJDREFI=2457000, TIMEDEL=1/48)
    fits.HDUList([primary, tab]).writeto(path)
    lc, meta = t2_triage._load_spoc(path, {"tic": 176780257}, 4)
    assert lc.ok.sum() == 88
    assert meta["quality_mask"] == "QUALITY == 0 and PIXEL_QUALITY == 0"
    assert lc.col["PDCSAP_FLUX_ERR"][0] == pytest.approx(.0001, rel=.001)
    assert lc.t[0] == 2458400


def test_gaia_product_paths_and_release_specific_identity():
    from cygnus.triage_gaia_hlsp import identity
    tglc = 'hlsp_tglc_tess_ffi_gaiaid-6145835898336162688-s0010-cam2-ccd3_tess_v1_llc.fits'
    cdips = 'hlsp_cdips_tess_ffi_gaiatwo0006145835898336162688-s0037-cam2-ccd3_tess_v01_llc.fits'
    assert identity(tglc) == ('TGLC', 6145835898336162688, 10, 1,
                              'tglc/s0010/cam2-ccd3/0061/4583/5898/3361/' + tglc)
    assert identity(cdips) == ('CDIPS', 6145835898336162688, 37, 1,
                               'cdips/s0037/cam2_ccd3/' + cdips)


def test_zero_page_mast_response_requires_consistent_empty_metadata(monkeypatch):
    requests = pytest.importorskip('requests')
    from cygnus.multi.steps import query_mast_caom_get
    monkeypatch.setattr('cygnus.throttle.wait', lambda *a: None)
    class Response:
        def raise_for_status(self): pass
        def json(self):
            return {'status': 'COMPLETE', 'data': [], 'paging':
                    {'page': 0, 'pageSize': 0, 'pagesFiltered': 0, 'rows': 0, 'rowsFiltered': 0}}
    monkeypatch.setattr(requests, 'get', lambda *a, **kw: Response())
    assert query_mast_caom_get({'target_name': '1'}) == []


def test_extended_product_fallback_keeps_one_sector(monkeypatch, tmp_path):
    row = _tasoc_row()
    first = {'product_id': row['dataURL'].rsplit('/', 1)[-1], 'pipeline': 'TASOC', 'sector': 4,
             'data_uri': row['dataURL'], 'tic': 176780257}
    second = {**first, 'product_id': first['product_id'].replace('v05', 'v04'),
              'data_uri': first['data_uri'].replace('v05', 'v04')}
    attempted = []
    def fetch(pid, *args):
        attempted.append(pid)
        if pid == first['product_id']:
            raise ValueError('bad header')
        return {'archive': 'MAST'}
    monkeypatch.setattr(t2_triage, '_fetch_product', fetch)
    monkeypatch.setattr(t2_triage, 'analyze_sector', lambda path, provenance, *args: provenance)
    result = t2_triage._held_out({'tic': 176780257, 'used_sectors': []}, {}, tmp_path,
                                 t2_triage.Options(max_held_out_sectors=1), Event(),
                                 [{**first, 'alternatives': [second]}])
    assert len(result) == 1 and result[0]['product_id'] == second['product_id']
    assert len(attempted) == 2 and result[0]['previous_attempts'][0]['error'] == 'ValueError: bad header'


def test_tglc_reader_requires_tic_and_gaia_and_masks_flags(tmp_path):
    np = pytest.importorskip('numpy')
    fits = pytest.importorskip('astropy.io.fits')
    from cygnus.triage_gaia_hlsp import load
    pid = 'hlsp_tglc_tess_ffi_gaiaid-6145835898336162688-s0010-cam2-ccd3_tess_v1_llc.fits'
    path = tmp_path / pid
    n = 100
    primary = fits.PrimaryHDU()
    primary.header.update(TICID='72985822', GAIADR3=6145835898336162688, SECTOR=10, CAMERA=2, CCD=3,
                          BUNIT='e-/s', RA_OBJ=189.29711, DEC_OBJ=-42.41364)
    arrays = {'time': 1569 + np.arange(n) / 48, 'aperture_flux': np.full(n, 100.),
              'cal_aper_flux': np.full(n, 1.), 'background': np.ones(n)}
    cols = [fits.Column(name=k, format='D', array=v) for k, v in arrays.items()]
    cols += [fits.Column(name='TESS_flags', format='J', array=np.r_[1, np.zeros(n-1)]),
             fits.Column(name='TGLC_flags', format='J', array=np.r_[0, 1, np.zeros(n-2)])]
    table = fits.BinTableHDU.from_columns(cols)
    table.header.update(TIMESYS='TDB', TIMEREF='SOLARSYSTEM', TIMEUNIT='d', BJDREFI=2457000,
                        BJDREFR=0., TIMEDEL=1/48)
    fits.HDUList([primary, table]).writeto(path)
    target = {'tic': 72985822, 'ra_deg': 189.29711, 'dec_deg': -42.41364}
    lc, meta = load(path, target, 10)
    assert lc.ok.sum() == 98 and meta['gaia_release'] == 'DR3'
    assert 'PDCSAP_FLUX_ERR' not in lc.col
    for changed in ({**target, 'tic': 1}, {**target, 'ra_deg': 190}):
        with pytest.raises(ValueError):
            load(path, changed, 10)
    primary.header['GAIADR3'] = 1
    fits.HDUList([primary, table]).writeto(path, overwrite=True)
    with pytest.raises(ValueError, match='Gaia/TIC'):
        load(path, target, 10)


def test_cdips_reader_requires_dr2_identity_and_tic_crossmatch(tmp_path):
    np = pytest.importorskip('numpy')
    fits = pytest.importorskip('astropy.io.fits')
    from cygnus.triage_gaia_hlsp import load
    pid = 'hlsp_cdips_tess_ffi_gaiatwo0006145835898336162688-s0037-cam2-ccd3_tess_v01_llc.fits'
    path = tmp_path / pid; n = 100
    primary = fits.PrimaryHDU()
    primary.header['Gaia-ID'] = 6145835898336162688
    primary.header.update(TICID='72985822', TICDIST=.2, SECTOR=37, CAMERA=2, CCD=3,
                          TIMESYS='TDB', TIMEREF='SOLARSYSTEM', TIMEUNIT='d', TIMEDEL=1/144,
                          RA_OBJ=189.29711, DEC_OBJ=-42.41364)
    cols = [fits.Column(name='TMID_BJD', format='D', unit='day', array=2459300 + np.arange(n)/144),
            fits.Column(name='IRM2', format='D', unit='mag', array=np.full(n, 10.)),
            fits.Column(name='TFA2', format='D', unit='mag', array=np.full(n, 10.)),
            fits.Column(name='IRE2', format='D', unit='mag', array=np.full(n, .01)),
            fits.Column(name='BGV', format='D', unit='ADU', array=np.ones(n)),
            fits.Column(name='IRQ2', format='1A', array=np.array(['X'] + ['G'] * (n-1)))]
    table = fits.BinTableHDU.from_columns(cols)
    fits.HDUList([primary, table]).writeto(path)
    target = {'tic': 72985822, 'ra_deg': 189.29711, 'dec_deg': -42.41364}
    lc, meta = load(path, target, 37)
    assert lc.ok.sum() == 99 and meta['gaia_release'] == 'DR2'
    assert 'PDCSAP_FLUX_ERR' not in lc.col
    primary.header['TICDIST'] = 1.1
    fits.HDUList([primary, table]).writeto(path, overwrite=True)
    with pytest.raises(ValueError, match='crossmatch'):
        load(path, target, 37)


def test_qlp_new_det_flux_validates_identity_mask_and_ambiguous_columns(tmp_path):
    np = pytest.importorskip('numpy')
    fits = pytest.importorskip('astropy.io.fits')
    pid = 'hlsp_qlp_tess_ffi_s0059-0000000148514918_tess_v01_llc.fits'
    path = tmp_path / pid; n = 100
    primary = fits.PrimaryHDU()
    primary.header.update(TICID=148514918, SECTOR=59, ORIGIN='MIT/QLP')
    cols = [fits.Column(name='TIME', format='D', unit='BJD-2457000, days', array=2900 + np.arange(n)/432),
            fits.Column(name='SAP_FLUX', format='D', array=np.full(n, 2.)),
            fits.Column(name='DET_FLUX', format='D', array=np.full(n, 1.)),
            fits.Column(name='DET_FLUX_ERR', format='D', array=np.full(n, .01)),
            fits.Column(name='QUALITY', format='J', array=np.r_[1, np.zeros(n-1)])]
    def save(columns):
        table = fits.BinTableHDU.from_columns(columns)
        table.header.update(TIMESYS='TDB', TIMEREF='SOLARSYSTEM', TIMEUNIT='d', BJDREFI=2457000, TIMEDEL=1/432)
        fits.HDUList([primary, table]).writeto(path, overwrite=True)
    save(cols)
    lc, meta = t2_triage._load_spoc(path, {'tic': 148514918}, 59)
    assert lc.ok.sum() == 99 and meta['corrected_flux'] == 'DET_FLUX'
    assert meta['cadence_s'] == pytest.approx(200, abs=.02)
    assert lc.col['PDCSAP_FLUX_ERR'][1] == pytest.approx(.01)
    assert 'omit units' in meta['flux_units']
    primary.header['ORIGIN'] = 'OTHER'
    save(cols)
    with pytest.raises(ValueError, match='Unverified QLP'):
        t2_triage._load_spoc(path, {'tic': 148514918}, 59)
    primary.header['ORIGIN'] = 'MIT/QLP'
    save(cols + [fits.Column(name='KSPSAP_FLUX', format='D', array=np.ones(n))])
    with pytest.raises(ValueError, match='Ambiguous QLP'):
        t2_triage._load_spoc(path, {'tic': 148514918}, 59)


def test_neighbor_flux_budget_requires_significant_bounded_same_band_deficit():
    np = pytest.importorskip('numpy')
    from cygnus.analysis.prf import neighbor_flux_budget
    y, x = np.indices((15, 15))
    star = lambda cx: np.exp(-((x - cx)**2 + (y - 7)**2) / 2) / (2*np.pi)
    a, b = star(4), star(10)
    plane = [np.ones_like(a), x-x.mean(), y-y.mean()]
    models = {'target': [a], 'Gaia DR3 2': [b]}
    sigma = np.full(a.shape, .05)
    fit = lambda base, diff, m=models, f=(.01, .03, .05): neighbor_flux_budget(
        base, diff, sigma, m, plane, 'Gaia DR3 2', f)
    baseline = 15 + 900*a + 400*b
    result = fit(baseline, 50*b)
    assert result['state'] == 'passed' and result['flux_unit'] == 'electron/s'
    assert result['min_source_flux_lower_bound'] > result['max_deficit_upper_bound'] > 0
    assert fit(15 + 900*a + 30*b, 60*b)['state'] == 'inconclusive'
    assert fit(baseline, np.zeros_like(a))['state'] == 'inconclusive'
    assert fit(baseline, 50*b, {'target': [a], 'Gaia DR3 2': [a]})['state'] == 'inconclusive'
    assert fit(baseline, 50*b, {'target': [a, a], 'Gaia DR3 2': [b]})['state'] == 'inconclusive'
    assert fit(baseline, 50*b, f=(float('nan'),))['state'] == 'inconclusive'
    assert fit(None, 50*b)['state'] == 'inconclusive'
    repeated_models = {'target': [a, a.copy()], 'Gaia DR3 2': [b, b.copy()]}
    assert fit(baseline, 50*b, repeated_models)['n_fits'] == 6
    bad_model = b.copy(); bad_model[0, 0] = np.nan
    assert fit(baseline, 50*b, {'target': [a, a], 'Gaia DR3 2': [b, bad_model]})['state'] == 'inconclusive'
    baseline_with_artifact = baseline.copy(); baseline_with_artifact[0, 0] += 10000
    assert fit(baseline_with_artifact, 50*b, f=(.01,))['state'] == 'inconclusive'


def test_neighbor_association_requires_exact_ids_measured_astrometry_and_unique_source():
    target = {'name': 'host', 'source_row': {'gaia_dr3_id': '1'}}
    packet = {'positions': {'host': [0., 0.], 'Gaia DR3 2': [5., 5.]}, 'shifts': [[0., 0.], [.05, 0.]],
              'event_bjd': 2459000., 'provenance': {'product_id': 'tpf', 'sha256': 'a'*64}}
    provenance = {'kind': 'measured', 'product_id': 'tpf', 'product_sha256': 'a'*64, 'event_bjd_tdb': 2459000.,
                  'evidence_sha256': 'b'*64, 'provider': 'observatory', 'source_url': 'https://example.org/solution',
                  'method': 'residual fit', 'solution_id': 'solution-1', 'source_product_id': 'catalog-1'}
    inputs = {'target_gaia': '1', 'localization': {'state': 'done', 'diff_centroid_xy': [5.01, 5.02],
              'bootstrap_sigma_pix': [.03, .04]}, 'wcs_error_bound_pix': .1, 'wcs_error_provenance': provenance}
    assert t2_triage._neighbor_association(packet, target, 'Gaia DR3 2', inputs)['state'] == 'passed'
    for changes in ({'target_gaia': '3'}, {'wcs_error_bound_pix': None}, {'wcs_error_provenance': {}}, {'wcs_error_provenance': provenance | {'product_sha256': 'c'*64}},
                    {'localization': {'state': 'done', 'diff_centroid_xy': [5., 5.], 'bootstrap_sigma_pix': [0., 0.]}}):
        assert t2_triage._neighbor_association(packet, target, 'Gaia DR3 2', inputs | changes)['state'] == 'inconclusive'
    assert t2_triage._neighbor_association({'positions': {'Gaia DR3 2': [5., 5.]}, 'shifts': [[0, 0]]},
                                           target, 'Gaia DR3 2', inputs)['state'] == 'inconclusive'
    crowded = packet | {'positions': packet['positions'] | {'Gaia DR3 3': [5.1, 5.]}}
    assert t2_triage._neighbor_association(crowded, target, 'Gaia DR3 2', inputs)['state'] == 'inconclusive'
    assert t2_triage._neighbor_association(packet, target, 'Gaia DR3 1', inputs)['state'] == 'inconclusive'


def test_wcs_bound_requires_pinned_evidence_and_exact_product_epoch(tmp_path):
    import hashlib
    import json
    product = 'tess-test-tp.fits'
    evidence = {'kind': 'measured', 'provider': 'observatory', 'source_url': 'https://example.org/solution',
                'method': 'source residuals', 'solution_id': 'solution-1', 'source_product_id': 'astrometry-1',
                'tpf_product_id': product, 'tpf_sha256': 'a'*64, 'event_bjd_tdb': 2459000., 'confidence': .999,
                'upper_bound_pix': .1, 'independent_astrometric_solution': True, 'includes_wcs_systematics': True, 'includes_proper_motion_uncertainty': True}
    path = tmp_path / 'astrometry.json'
    def vetted():
        raw = json.dumps(evidence).encode(); path.write_bytes(raw)
        return {'difference_image': {'astrometry_validation': {'path': path.name, 'sha256': hashlib.sha256(raw).hexdigest()}}}
    desc = vetted()
    assert t2_triage._validated_wcs_bound(tmp_path, desc, product, 2459000., 'a'*64)['wcs_error_bound_pix'] == .1
    assert t2_triage._validated_wcs_bound(tmp_path, desc, 'other-tp.fits', 2459000., 'a'*64) is None
    assert t2_triage._validated_wcs_bound(tmp_path, desc, product, 2459000.1, 'a'*64) is None
    assert t2_triage._validated_wcs_bound(tmp_path, desc, product, 2459000., 'b'*64) is None
    path.write_text('{}')
    assert t2_triage._validated_wcs_bound(tmp_path, desc, product, 2459000., 'a'*64) is None
    for changes in ({'source_url': 'http://example.org'}, {'confidence': .9}, {'includes_wcs_systematics': False},
                    {'source_product_id': ''}, {'includes_proper_motion_uncertainty': False}, {'independent_astrometric_solution': False}):
        previous = dict(evidence); evidence.update(changes)
        assert t2_triage._validated_wcs_bound(tmp_path, vetted(), product, 2459000., 'a'*64) is None
        evidence.clear(); evidence.update(previous)
    escaped = {'difference_image': {'astrometry_validation': {'path': '../outside.json', 'sha256': '0'*64}}}
    assert t2_triage._validated_wcs_bound(tmp_path, escaped, product, 2459000., 'a'*64) is None
