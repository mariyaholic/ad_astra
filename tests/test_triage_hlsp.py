"""Identity, time, flux and quality contracts for additional TESS HLSPs."""
from pathlib import Path

import pytest

np = pytest.importorskip('numpy')
fits = pytest.importorskip('astropy.io.fits')

from cygnus.triage_hlsp import hlsp_identity, load_hlsp

ELEANOR = 'hlsp_gsfc-eleanor-lite_tess_ffi_s0001-0000000008195168_tess_v1.0_lc.fits'
PATHOS = 'hlsp_pathos_tess_lightcurve_tic-0394126269-s0001_tess_v1_llc.fits'


def make_fits(tmp_path, pipeline):
    is_eleanor = pipeline == 'GSFC-ELEANOR-LITE'
    path = tmp_path / (ELEANOR if is_eleanor else PATHOS)
    ph = fits.PrimaryHDU()
    ph.header['TELESCOP'] = 'TESS'
    ph.header['SECTOR'] = 1
    ph.header['TIC_ID' if is_eleanor else 'TICID'] = 8195168 if is_eleanor else ' 394126269'
    ph.header['BJDREFI'] = 2457000
    ph.header['BJDREFF'] = 0.0
    t = 1325 + np.arange(50) / 48
    q = np.zeros(50, dtype=np.int32)
    q[3] = 32
    if is_eleanor:
        ph.header['TIMESYS'] = 'TDB'
        ph.header['TIMEUNIT'] = 'd'
        ph.header['TIMEREF'] = 'SOLARSYSTEM'
        ph.header['BUNIT'] = 'e-/s'
        ph.header['TIMEDEL'] = 1 / 48
        names = ['RAW_FLUX', 'CORR_FLUX']
        units = [None, None]
        quality = 'QUALITY'
    else:
        names = ['PSF_FLUX_RAW', 'PSF_FLUX_COR']
        units = ['e-/s', 'e-/s']
        quality = 'DQUALITY'
    cols = [fits.Column(name='TIME', format='D', unit=None if is_eleanor else 'BTJD, d', array=t)]
    cols += [fits.Column(name=name, format='D', unit=unit, array=np.full(50, 100.0 + i))
             for i, (name, unit) in enumerate(zip(names, units))]
    cols.append(fits.Column(name=quality, format='J', array=q))
    fits.HDUList([ph, fits.BinTableHDU.from_columns(cols)]).writeto(path)
    return path, {'tic': 8195168 if is_eleanor else 394126269}


@pytest.mark.parametrize('pipeline', ['GSFC-ELEANOR-LITE', 'PATHOS'])
def test_supported_products_validate_and_normalize(tmp_path, pipeline):
    path, target = make_fits(tmp_path, pipeline)
    ident = hlsp_identity(path.name)
    assert ident[:3] == (pipeline, target['tic'], 1)
    lc, meta = load_hlsp(path, target, 1)
    assert lc.ok.sum() == 49 and not lc.ok[3]
    assert lc.t[0] == pytest.approx(2458325)
    assert np.median(lc.col['SAP_FLUX'][lc.ok]) == pytest.approx(1)
    assert np.median(lc.col['PDCSAP_FLUX'][lc.ok]) == pytest.approx(1)
    assert 'PDCSAP_FLUX_ERR' not in lc.col
    assert meta['cadence_s'] == pytest.approx(1800, abs=.1)
    if pipeline == 'PATHOS':
        assert 'inferred' in meta['time_provenance'] and 'SAP_BKG' not in lc.col
    else:
        assert 'FITS TIMESYS=TDB' in meta['time_provenance']


@pytest.mark.parametrize('pipeline', ['GSFC-ELEANOR-LITE', 'PATHOS'])
def test_rejects_filename_header_and_target_disagreements(tmp_path, pipeline):
    path, target = make_fits(tmp_path, pipeline)
    with pytest.raises(ValueError, match='filename identity'):
        load_hlsp(path, {'tic': target['tic'] + 1}, 1)
    with fits.open(path, mode='update') as hdus:
        hdus[0].header['SECTOR'] = 2
    with pytest.raises(ValueError, match='header identity'):
        load_hlsp(path, target, 1)


def test_pathos_rejects_conflicting_time_metadata(tmp_path):
    path, target = make_fits(tmp_path, 'PATHOS')
    with fits.open(path, mode='update') as hdus:
        hdus[0].header['TIMESYS'] = 'UTC'
    with pytest.raises(ValueError, match='time metadata'):
        load_hlsp(path, target, 1)


def test_eleanor_rejects_bad_units_and_time_sampling(tmp_path):
    path, target = make_fits(tmp_path, 'GSFC-ELEANOR-LITE')
    with fits.open(path, mode='update') as hdus:
        hdus[0].header['BUNIT'] = 'counts'
    with pytest.raises(ValueError, match='flux units'):
        load_hlsp(path, target, 1)
    with fits.open(path, mode='update') as hdus:
        hdus[0].header['BUNIT'] = 'e-/s'
        hdus[1].data['TIME'][5] = hdus[1].data['TIME'][4]
    with pytest.raises(ValueError, match='duplicated'):
        load_hlsp(path, target, 1)


def test_unrecognized_identifier_is_not_interpreted(tmp_path):
    assert hlsp_identity('untrusted.fits') is None
    assert load_hlsp(Path(tmp_path / 'untrusted.fits'), {'tic': 1}, 1) is None
