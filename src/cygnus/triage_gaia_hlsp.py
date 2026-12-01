"""CDIPS and TGLC readers with independent TIC and Gaia identity checks."""
from __future__ import annotations

import re
from types import SimpleNamespace

_CDIPS = re.compile(r"hlsp_cdips_tess_ffi_gaiatwo(?P<gaia>\d{22})-s(?P<sector>\d{4})-cam(?P<cam>[1-4])-ccd(?P<ccd>[1-4])_tess_v(?P<version>\d+)_llc\.fits")
_TGLC = re.compile(r"hlsp_tglc_tess_ffi_gaiaid-(?P<gaia>\d{1,19})-s(?P<sector>\d{4})-cam(?P<cam>[1-4])-ccd(?P<ccd>[1-4])_tess_v(?P<version>\d+)_llc\.fits")


def identity(pid):
    """Return (pipeline, Gaia ID, sector, version, canonical path)."""
    for pipeline, pattern in (("CDIPS", _CDIPS), ("TGLC", _TGLC)):
        match = pattern.fullmatch(pid)
        if not match:
            continue
        gaia, sector, cam, ccd = int(match['gaia']), int(match['sector']), match['cam'], match['ccd']
        if not gaia or not sector:
            return None
        if pipeline == "CDIPS":
            path = f"cdips/s{sector:04d}/cam{cam}_ccd{ccd}/{pid}"
        else:
            digits = f"{gaia:021d}"
            path = f"tglc/s{sector:04d}/cam{cam}-ccd{ccd}/" + "/".join(digits[i:i+4] for i in range(0, 16, 4)) + f"/{pid}"
        return pipeline, gaia, sector, int(match['version']), path
    return None


def load(path, target, sector):
    """Read one Gaia-keyed product; header TIC and catalog ID must both match."""
    import numpy as np
    from astropy.io import fits

    from .coordinates import sep_arcsec

    pipeline, gaia, parsed_sector, _, _ = identity(path.name)
    with fits.open(path, memmap=True) as hdus:
        primary, header, tab = hdus[0].header, hdus[1].header, hdus[1].data
        header_gaia = primary.get('Gaia-ID') if pipeline == 'CDIPS' else primary.get('GAIADR3')
        match = (_CDIPS if pipeline == 'CDIPS' else _TGLC).fullmatch(path.name)
        if (str(primary.get('TICID', '')).strip() != str(target['tic']) or header_gaia != gaia
                or parsed_sector != sector or primary.get('SECTOR') != sector
                or primary.get('CAMERA') != int(match['cam']) or primary.get('CCD') != int(match['ccd'])):
            raise ValueError('Gaia/TIC/sector or detector mismatch')
        # Compare only within the same Gaia release; DR2 and DR3 IDs can differ.
        source = target.get('source_row') or {}
        expected = source.get('gaia_dr2_id' if pipeline == 'CDIPS' else 'gaia_dr3_id')
        if expected is not None and str(expected).strip() and str(expected).strip() != str(gaia):
            raise ValueError('Gaia source does not match the declared same-release ID')
        ra, dec = target.get('ra_deg'), target.get('dec_deg')
        if ra is not None and dec is not None:
            pra, pdec = primary.get('RA_OBJ'), primary.get('DEC_OBJ')
            if pra is None or pdec is None or sep_arcsec(float(ra), float(dec), float(pra), float(pdec)) > 3:
                raise ValueError('Product position does not match target within 3 arcsec')
        if pipeline == 'CDIPS':
            if (primary.get('TIMESYS') != 'TDB' or primary.get('TIMEREF') != 'SOLARSYSTEM'
                    or primary.get('TIMEUNIT') != 'd' or not 0 <= float(primary.get('TICDIST', -1)) <= 1):
                raise ValueError('Unverified CDIPS time system or TIC crossmatch')
            units = {column.name: column.unit for column in hdus[1].columns}
            if any(units.get(key) != 'mag' for key in ('TFA2', 'IRM2', 'IRE2')) or units.get('TMID_BJD') != 'day':
                raise ValueError('Unexpected CDIPS magnitude or time units')
            t = np.asarray(tab['TMID_BJD'], float)
            quality = np.char.upper(np.char.strip(np.asarray(tab['IRQ2'], dtype=str)))
            q = np.where(np.isin(quality, ['0', 'G']), 0, 1)
            raw = np.asarray(tab['IRM2'], float); corr = np.asarray(tab['TFA2'], float)
            raw_med = np.nanmedian(raw[q == 0]); corr_med = np.nanmedian(corr[q == 0])
            cols = {'SAP_FLUX': 10 ** (-.4 * (raw - raw_med)),
                    'PDCSAP_FLUX': 10 ** (-.4 * (corr - corr_med)),
                    'SAP_BKG': np.asarray(tab['BGV'], float)}
            timedel = float(primary['TIMEDEL'])
            meta = {'corrected_flux': 'TFA2 magnitude converted to relative flux', 'quality_mask': 'IRQ2 in {0,G}',
                    'quality_limit': 'No TESS cadence quality flags supplied; scattered-light audit remains untested.',
                    'corrected_flux_error': 'not supplied; IRE2 belongs to instrumental magnitudes',
                    'bjd_reference_days': 0., 'TIMESYS': 'TDB', 'TIMEREF': 'SOLARSYSTEM'}
        else:
            if (header.get('TIMESYS') != 'TDB' or header.get('TIMEREF') != 'SOLARSYSTEM'
                    or header.get('TIMEUNIT') != 'd' or header.get('BJDREFI') != 2457000
                    or float(header.get('BJDREFR', 0)) != 0 or primary.get('BUNIT') != 'e-/s'):
                raise ValueError('Unverified TGLC time or raw-flux convention')
            t = np.asarray(tab['time'], float) + 2457000
            q = np.where((np.asarray(tab['TESS_flags'], int) == 0) & (np.asarray(tab['TGLC_flags'], int) == 0), 0, 1)
            cols = {'SAP_FLUX': np.asarray(tab['aperture_flux'], float),
                    'PDCSAP_FLUX': np.asarray(tab['cal_aper_flux'], float),
                    'SAP_BKG': np.asarray(tab['background'], float)}
            timedel = float(header['TIMEDEL'])
            meta = {'corrected_flux': 'cal_aper_flux (relative)', 'raw_flux': 'aperture_flux (e-/s)',
                    'quality_mask': 'TESS_flags == 0 and TGLC_flags == 0', 'bjd_reference_days': 2457000.,
                    'TIMESYS': 'TDB', 'TIMEREF': 'SOLARSYSTEM',
                    'quality_limit': 'TGLC primary-mission detrending may fail for faint blended targets.'}
    order = np.argsort(t, kind='stable')
    t, q = t[order], q[order]
    cols = {key: values[order] for key, values in cols.items()}
    finite = t[np.isfinite(t)]
    cadence = float(np.median(np.diff(finite)) * 86400) if len(finite) >= 31 else 0
    if (not any(abs(cadence - nominal) < .05 * nominal for nominal in (200, 600, 1800))
            or abs(timedel * 86400 - cadence) > .05 * cadence):
        raise ValueError('Unsupported Gaia-keyed HLSP cadence')
    ok = np.isfinite(t) & (q == 0)
    for key in ('SAP_FLUX', 'PDCSAP_FLUX'):
        ok &= np.isfinite(cols[key]) & (cols[key] > 0)
    if not np.any(ok):
        raise ValueError('No finite positive good-quality fluxes')
    for key in ('SAP_FLUX', 'PDCSAP_FLUX'):
        scale = np.median(cols[key][ok]); cols[key] /= scale
        if key == 'PDCSAP_FLUX' and 'PDCSAP_FLUX_ERR' in cols:
            cols['PDCSAP_FLUX_ERR'] /= scale
    meta.update(pipeline=pipeline, cadence_s=cadence, TIMEDEL=timedel, gaia_id=str(gaia),
                gaia_release='DR2' if pipeline == 'CDIPS' else 'DR3',
                first_good_bjd_tdb=float(t[ok][0]), last_good_bjd_tdb=float(t[ok][-1]))
    return SimpleNamespace(t=t, q=q, ok=ok, col=cols, pipeline=pipeline,
                           analysis_quality=np.where(ok, 0, 1)), meta
