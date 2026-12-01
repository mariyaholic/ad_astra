"""Validated GSFC-ELEANOR-LITE and PATHOS TESS light curves.

Product conventions: https://archive.stsci.edu/hlsp/gsfc-eleanor-lite and
https://archive.stsci.edu/hlsp/pathos. This module does not assert that two
reductions of the same TESS FFI are independent sky observations.
"""
from __future__ import annotations

import math
import re
from types import SimpleNamespace

_ELEANOR = re.compile(r"hlsp_gsfc-eleanor-lite_tess_ffi_s(?P<sector>\d{4})-(?P<tic>\d{16})_tess_v(?P<version>\d+)\.0_lc\.fits")
_PATHOS = re.compile(r"hlsp_pathos_tess_lightcurve_tic-(?P<tic>\d{10})-s(?P<sector>\d{4})_tess_v(?P<version>\d+)_llc\.fits")


def hlsp_identity(pid):
    """Return (pipeline, TIC, sector, integer version, canonical MAST path)."""
    m = _ELEANOR.fullmatch(pid)
    if m:
        tic, sector = int(m['tic']), int(m['sector'])
        if tic < 1 or sector < 1:
            return None
        chunks = '/'.join(m['tic'][i:i + 4] for i in range(0, 16, 4))
        return 'GSFC-ELEANOR-LITE', tic, sector, int(m['version']), f'gsfc-eleanor-lite/s{sector:04d}/{chunks}/{pid}'
    m = _PATHOS.fullmatch(pid)
    if m:
        tic, sector = int(m['tic']), int(m['sector'])
        if tic < 1 or sector < 1:
            return None
        return 'PATHOS', tic, sector, int(m['version']), f'pathos/s{sector:04d}/{pid}'
    return None


def load_hlsp(path, target, sector):
    """Return a validated light curve and metadata for the triage adapter.

    Quality masks reject all nonzero flags. Both raw and corrected series are
    normalized independently. No corrected-flux uncertainty is invented: the
    eleanor FLUX_ERR describes raw flux, while PATHOS supplies no error column.
    PATHOS labels time BTJD and provides the BJD reference but omits TIMESYS and
    TIMEREF; TDB is inferred from the documented BTJD convention and recorded.
    """
    import numpy as np
    from astropy.io import fits

    identity = hlsp_identity(path.name)
    if identity is None:
        return None
    pipeline, tic, product_sector, _, _ = identity
    if (tic, product_sector) != (int(target['tic']), int(sector)):
        raise ValueError('HLSP filename identity or sector disagrees with target')
    with fits.open(path, memmap=True) as hdus:
        if len(hdus) < 2 or hdus[1].data is None:
            raise ValueError('HLSP light-curve table is missing')
        primary, table = hdus[0].header, hdus[1].data
        columns = {c.name: c.unit for c in hdus[1].columns}
        ident = primary.get('TIC_ID' if pipeline == 'GSFC-ELEANOR-LITE' else 'TICID')
        try:
            valid_identity = int(str(ident).strip()) == tic and int(primary.get('SECTOR')) == sector
        except (TypeError, ValueError):
            valid_identity = False
        if not valid_identity or primary.get('TELESCOP') != 'TESS':
            raise ValueError('HLSP header identity or telescope does not match')
        if primary.get('BJDREFI') != 2457000 or primary.get('BJDREFF', 0) != 0:
            raise ValueError('Unexpected HLSP barycentric time reference')
        if pipeline == 'GSFC-ELEANOR-LITE':
            if (primary.get('TIMESYS') != 'TDB' or primary.get('TIMEUNIT') != 'd'
                    or primary.get('TIMEREF') != 'SOLARSYSTEM' or primary.get('BUNIT') != 'e-/s'):
                raise ValueError('Unexpected eleanor time convention or flux units')
            raw, corrected, quality = 'RAW_FLUX', 'CORR_FLUX', 'QUALITY'
            time_source = 'FITS TIMESYS=TDB, TIMEREF=SOLARSYSTEM'
            time_scale = 'TDB (FITS TIMESYS)'
        else:
            if (columns.get('TIME') != 'BTJD, d' or columns.get('PSF_FLUX_RAW') != 'e-/s'
                    or columns.get('PSF_FLUX_COR') != 'e-/s'):
                raise ValueError('Unexpected PATHOS time or PSF flux units')
            if primary.get('TIMESYS') not in (None, 'TDB') or primary.get('TIMEREF') not in (None, 'SOLARSYSTEM'):
                raise ValueError('Conflicting PATHOS time metadata')
            raw, corrected, quality = 'PSF_FLUX_RAW', 'PSF_FLUX_COR', 'DQUALITY'
            present = primary.get('TIMESYS') == 'TDB' and primary.get('TIMEREF') == 'SOLARSYSTEM'
            time_source = ('PATHOS TIME unit BTJD, d; FITS TIMESYS=TDB, TIMEREF=SOLARSYSTEM' if present else
                           'PATHOS TIME unit BTJD, d; TDB inferred from documented BTJD convention; '
                           'FITS TIMESYS or TIMEREF absent')
            time_scale = 'TDB (FITS TIMESYS)' if present else 'TDB inferred from documented BTJD convention'
        required = {'TIME', raw, corrected, quality}
        if not required <= set(table.names):
            raise ValueError('HLSP light curve is missing required columns')
        try:
            offset = float(primary.get('TIMEZERO', 0))
            if not math.isfinite(offset):
                raise ValueError
        except (TypeError, ValueError) as exc:
            raise ValueError('Invalid HLSP TIMEZERO') from exc
        t = np.array(table['TIME'], dtype=float, copy=True) + 2457000.0 + offset
        flags = np.array(table[quality], dtype=float, copy=True)
        if not np.all(np.isfinite(flags)) or not np.all(flags == np.floor(flags)) or np.any(flags < 0):
            raise ValueError('Invalid HLSP quality flags')
        q = flags.astype('int64')
        cols = {'SAP_FLUX': np.array(table[raw], dtype=float, copy=True),
                'PDCSAP_FLUX': np.array(table[corrected], dtype=float, copy=True)}
        if pipeline == 'GSFC-ELEANOR-LITE' and 'FLUX_BKG' in table.names:
            cols['SAP_BKG'] = np.array(table['FLUX_BKG'], dtype=float, copy=True)
        meta = {'pipeline': pipeline, 'raw_flux': raw, 'corrected_flux': corrected,
                'flux_unit': 'e-/s; independently normalized', 'quality_mask': f'{quality} == 0',
                'time_provenance': time_source, 'time_scale': time_scale, 'bjd_reference_days': 2457000.0 + offset,
                'corrected_flux_error': 'not supplied',
                'background': 'FLUX_BKG' if 'SAP_BKG' in cols else 'not tested',
                'CAMERA': primary.get('CAMERA'), 'CCD': primary.get('CCD')}
        timedel = primary.get('TIMEDEL')
    idx = np.argsort(t, kind='stable')
    t, q = t[idx], q[idx]
    cols = {k: v[idx] for k, v in cols.items()}
    finite_times = t[np.isfinite(t)]
    spacing = np.diff(finite_times)
    if len(spacing) < 30 or np.any(spacing <= 0):
        raise ValueError('HLSP time sampling is insufficient or duplicated')
    cadence = float(np.median(spacing) * 86400)
    if abs(cadence - 1800) >= 90:
        raise ValueError('Unsupported HLSP cadence')
    if timedel is not None and (not math.isfinite(float(timedel)) or abs(float(timedel) * 86400 - cadence) > .05 * cadence):
        raise ValueError('HLSP TIMEDEL disagrees with measured cadence')
    ok = np.isfinite(t) & (q == 0)
    for key in ('SAP_FLUX', 'PDCSAP_FLUX'):
        ok &= np.isfinite(cols[key]) & (cols[key] > 0)
    if not np.any(ok):
        raise ValueError('HLSP contains no usable quality-zero positive fluxes')
    for key in ('SAP_FLUX', 'PDCSAP_FLUX'):
        cols[key] /= np.median(cols[key][ok])
    meta.update(cadence_s=cadence, first_good_bjd_tdb=float(t[ok][0]), last_good_bjd_tdb=float(t[ok][-1]))
    return SimpleNamespace(t=t, q=q, ok=ok, col=cols, pipeline=pipeline,
                           analysis_quality=np.where(ok, 0, 1)), meta
