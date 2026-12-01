"""Astronomy archive adapters (DATA_SOURCES.md section 1).

Each adapter implements ``discover`` (product list for a target) and inherits
``fetch``/``read`` from :class:`cygnus.multi.archives.base.ArchiveAdapter`.
Endpoints and quirks follow the verified notes in ``DATA_SOURCES.md``.
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlencode, urlsplit

from ...coordinates import sep_arcsec as _sep_arcsec
from ...fileio import sha256_file
from ...ledger import now_utc
from .base import (
    AdapterError,
    AdapterTruncated,
    AdapterUnavailable,
    ArchiveAdapter,
    ProductRef,
    SourceCheck,
    Target,
    as_products,
    register,
)

# --------------------------------------------------------------------------- helpers


# --------------------------------------------------------------------------- MAST
MAST_API = "https://mast.stsci.edu/api/v0/invoke"
MAST_DL = "https://mast.stsci.edu/api/v0.1/Download/file"
_TESS_NO_AUTH = "https://mast.stsci.edu/api/v0.1/Download/file?uri=mast:TESS/product/"
_MAST_S3 = "https://stpubdata.s3.amazonaws.com"
_STSCI_DIRECT = "https://archive.stsci.edu"
_MAST_GET_LIMIT = 2000


def _mast_invoke(adapter, service: str, params: dict, pagesize: int) -> dict:
    payload = {"service": service, "params": params, "format": "json", "pagesize": pagesize, "page": 1}
    request = {"request": json.dumps(payload, separators=(",", ":"))}
    reply = None
    if len(MAST_API) + 1 + len(urlencode(request)) <= _MAST_GET_LIMIT:
        reply = adapter.http_get(MAST_API, params=request, timeout=12.0)
    if reply is None or reply.status_code in (405, 413, 414, 431, 501):
        reply = adapter.http_post(MAST_API, data=request, timeout=12.0)
    reply.raise_for_status()
    body = reply.json()
    if not isinstance(body, dict):
        raise AdapterUnavailable(f"MAST {service}: response is missing the data table")
    status = body.get("status")
    if status not in (None, "COMPLETE"):
        raise AdapterUnavailable(f"MAST {service}: query did not complete (status {status})")
    if not isinstance(body.get("data"), list) or not all(isinstance(row, dict) for row in body["data"]):
        raise AdapterUnavailable(f"MAST {service}: response is missing the data table")
    return body


class MastIntegrityError(AdapterError):
    """The returned bytes disagree with an exact archive pin."""


def _mast_lightcurve_paths(filename):
    if match := re.fullmatch(r"kplr(\d{9})-\d+_[ls]lc\.fits", filename):
        kic = match[1]
        return "kepler", f"lightcurves/{kic[:4]}/{kic}/{filename}"
    if match := re.fullmatch(r"ktwo(\d{9})-c(\d{2,3})_[ls]lc\.fits", filename):
        epic, campaign = map(int, match.groups())
        base, offset = divmod(epic, 100000)
        return "k2", f"lightcurves/c{campaign}/{base * 100000}/{offset // 1000 * 1000:05d}/{filename}"
    if match := re.fullmatch(r"hlsp_qlp_tess_ffi_(s\d{4})-(\d{16})_tess_v\d+_llc\.fits", filename):
        sector, tic = match.groups()
        return "qlp", f"{sector}/{'/'.join(tic[i:i + 4] for i in range(0, 16, 4))}/{filename}"
    return None


def _nearest(frame: str, target) -> str:
    """ADQL distance from the target, selected as a column so cones come back nearest-first in a fixed
    order: the same query then gives the same file and checksum, and a TOP cap keeps the nearest rows
    (TAP services return rows in no fixed order otherwise). Services reject the function inside ORDER BY."""
    return f"DISTANCE(POINT('{frame}', ra, dec), POINT('{frame}', {target.ra_deg:.7f}, {target.dec_deg:.7f}))"


@register
class MastAdapter(ArchiveAdapter):
    """MAST (STScI): HST, JWST, TESS, Kepler/K2, Pan-STARRS, GALEX, HLSPs.

    Discovery uses the portal Mashup API directly (no astroquery), so it works
    in a bare environment; the TIC id is the ``target_name`` for TESS SPOC.
    """

    name = "mast"
    description = "STScI MAST: TESS/Kepler/K2 light curves, HST/JWST, Pan-STARRS, GALEX, HLSPs"
    formats = ("spoc_lc", "kepler_lc", "tess_lc", "fits_table", "fits_image")
    verified = "[V]"

    def source_checks(self, target, ref, path, product=None):
        """Default checks plus the SPOC quality-flag census for TESS/Kepler light curves."""
        checks = super().source_checks(target, ref, path, product)
        if (product or {}).get("kind") == "lightcurve":
            try:
                from ..readers import read_lightcurve

                lc = read_lightcurve(path, fmt=ref.format)
                q = lc.quality
                bad = int((q != 0).sum()) if q is not None and q.size else 0
                # flagged cadences are excluded from the screen by design; only a mostly-flagged series is a concern
                frac = bad / lc.time.size if lc.time.size else 1.0
                checks.append(SourceCheck("MAST quality flags", "passed" if frac <= 0.5 else "inconclusive",
                                          f"{bad} of {lc.time.size} cadence(s) ({frac:.0%}) with QUALITY != 0, "
                                          "excluded from the screen"))
            except Exception as exc:  # noqa: BLE001
                checks.append(SourceCheck("MAST quality flags", "failed", f"{type(exc).__name__}: {str(exc)[:160]}"))
        return checks

    def _mashup(self, service: str, params: dict, *, pagesize: int = 200) -> dict:
        return _mast_invoke(self, service, params, pagesize)

    @staticmethod
    def transport_urls(ref: ProductRef) -> tuple[str, ...]:
        """Resolve supported FITS products using their exact filenames."""
        from urllib.parse import quote

        from ...spoc_index import spoc_urls_for_product

        if not ref.url:
            return ()
        parsed = urlsplit(ref.url)
        if (parsed.scheme != "https" or parsed.netloc not in
                {"mast.stsci.edu", "archive.stsci.edu", "stpubdata.s3.amazonaws.com"}):
            return ()
        uri = parse_qs(parsed.query).get("uri", [parsed.path])[0]
        filename = uri.rsplit("/", 1)[-1]
        if filename != ref.product_id.rsplit("/", 1)[-1]:
            return ()
        spoc_urls = spoc_urls_for_product(filename)
        paths = _mast_lightcurve_paths(filename)
        if not spoc_urls and paths is None:
            return ()
        if ref.expected_sha256:
            return (ref.url,)
        if spoc_urls:
            s3, direct, mast = spoc_urls
            if parsed.hostname == "archive.stsci.edu":
                direct = ref.url
            if ref.url.startswith(f"{MAST_DL}?") and uri == f"mast:TESS/product/{filename}":
                mast = ref.url
            return tuple(dict.fromkeys((s3, direct, mast)))
        mission, path = paths
        if mission == "qlp":
            s3 = f"{_MAST_S3}/mast/hlsp/qlp/{path}"
            direct = f"{_STSCI_DIRECT}/hlsps/qlp/{path}"
            mast = f"{MAST_DL}?uri={quote(f'mast:HLSP/qlp/{path}', safe='')}"
        else:
            s3 = f"{_MAST_S3}/{mission}/public/{path}"
            direct = f"{_STSCI_DIRECT}/missions/{mission}/{path}"
            coll = "Kepler" if mission == "kepler" else "K2"
            mast = f"{MAST_DL}?uri={quote(f'mast:{coll}/url/missions/{mission}/{path}', safe='')}"
        # An exact STScI path supplied by archive metadata takes precedence over a derived path.
        if parsed.hostname == "archive.stsci.edu":
            direct = ref.url
        elif re.match(r"mast:(?:Kepler|K2)/url/missions/", uri):
            direct = _STSCI_DIRECT + uri.split("/url", 1)[1]
        return tuple(dict.fromkeys((s3, direct, mast)))

    def download_product(self, ref: ProductRef, dest: Path, *, timeout_s: float = 120.0,
                         max_bytes: int | None = None, cache=None, records=None) -> dict:
        """Return the receipt for the exact origin and bytes written to dest."""
        from requests import RequestException

        from ...ingest.netio import fetch_to_file

        urls = self.transport_urls(ref)
        if not urls:
            raise AdapterError(f"MAST {ref.product_id}: unsupported download route")
        dest = Path(dest)
        last_error = None
        dest.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=dest.parent, prefix=".mast-") as scratch:
            candidate = Path(scratch) / dest.name
            for url in urls:
                receipt = {"operation": "download", "endpoint": url, "retrieved_utc": now_utc()}
                if records is not None:
                    records.append(receipt)
                partial = candidate.with_name(candidate.name + ".part")
                try:
                    hit = False
                    if cache is not None:
                        try:
                            hit = cache.materialize(candidate, self.name, ref.product_id, url=url,
                                                    expected_sha256=ref.expected_sha256, expected_bytes=ref.size_bytes,
                                                    max_bytes=max_bytes) is not None
                        except (OSError, ValueError, RuntimeError):
                            pass  # The archive route is still available after a cache error.
                    if hit:
                        receipt["operation"] = "cache_materialize"
                    else:
                        result = fetch_to_file(url, candidate, max_bytes=max_bytes, timeout_s=timeout_s, max_retries=1)
                        if result.get("truncated"):
                            raise AdapterTruncated(f"MAST {ref.product_id}: truncated at max_bytes={max_bytes}")
                    size = candidate.stat().st_size
                    digest = sha256_file(candidate)
                    receipt.update(bytes=size, sha256=digest)
                    if ref.expected_sha256 and digest != ref.expected_sha256.lower():
                        raise MastIntegrityError(f"MAST {ref.product_id}: pinned SHA-256 mismatch at {url}")
                    if max_bytes is not None and size > max_bytes:
                        raise AdapterTruncated(f"MAST {ref.product_id}: exceeds max_bytes={max_bytes}")
                    if ref.size_bytes is not None and size != ref.size_bytes:
                        error = MastIntegrityError if ref.expected_sha256 or url == urls[-1] else AdapterError
                        raise error(f"MAST {ref.product_id}: metadata size mismatch at {url}")
                    with candidate.open("rb") as stream:
                        if not stream.read(80).startswith(b"SIMPLE  ="):
                            raise AdapterError(f"MAST {ref.product_id}: non-FITS response from {url}")
                    candidate.replace(dest)
                    return receipt
                except (RequestException, AdapterError) as exc:
                    receipt["error"] = f"{type(exc).__name__}: {exc}"
                    if isinstance(exc, (AdapterTruncated, MastIntegrityError)):
                        raise
                    last_error = exc
                finally:
                    candidate.unlink(missing_ok=True)
                    partial.unlink(missing_ok=True)
        raise AdapterUnavailable(f"MAST {ref.product_id}: download routes failed: {last_error}") from last_error

    def fetch(self, ref: ProductRef, dest: Path, *, timeout_s: float = 120.0, max_bytes: int | None = None) -> Path:
        if self._fetch_fn is None and self.transport_urls(ref):
            self.download_product(ref, dest, timeout_s=timeout_s, max_bytes=max_bytes)
            return Path(dest)
        return super().fetch(ref, dest, timeout_s=timeout_s, max_bytes=max_bytes)

    def discover(self, target: Target, *, limit: int = 5, collection: str = "TESS",
                 provenance: str = "SPOC", subgroup: str = "LC", radius_arcsec: float | None = None,
                 dataproduct_type: str = "timeseries", **opts) -> list[ProductRef]:
        """Timeseries products by target name (default) or, with ``radius_arcsec``, by position.

        ``collection``, ``provenance`` and ``subgroup`` accept comma-separated lists. The position search
        is for archives that file a star under another catalogue's name (Kepler: ``kplr<KIC>``, K2:
        ``ktwo<EPIC>``), which a TOI name or TIC number never matches."""
        colls = [c.strip() for c in str(collection).split(",") if c.strip()]
        # TESS SPOC timeseries searches need the bare TIC number as target_name.
        key = str(target.tic) if (colls == ["TESS"] and target.tic) else target.name
        # Mast.Caom.Filtered takes column filters; Mast.Caom.Cone takes only ra/dec/radius and rejects them
        # ("Missing Required Parameter: RA"). Mast.Caom.Filtered.Position takes both (checked 2026-09-26 on
        # Kepler-10: two Kepler timeseries observations of kplr011904151 within 10").
        if dataproduct_type not in ("timeseries", "image", "spectrum", "cube"):
            raise ValueError("unsupported MAST data product type")
        filters: dict[str, list] = {"obs_collection": colls, "dataproduct_type": [dataproduct_type]}
        if radius_arcsec is None:
            filters["target_name"] = [key]
        if provenance:
            filters["provenance_name"] = [v.strip() for v in str(provenance).split(",") if v.strip()]
        params = {"columns": "*", "filters": [{"paramName": k, "values": v} for k, v in filters.items()]}
        service = "Mast.Caom.Filtered"
        if radius_arcsec is not None:
            service = "Mast.Caom.Filtered.Position"
            params["position"] = f"{target.ra_deg:.7f}, {target.dec_deg:.7f}, {float(radius_arcsec) / 3600:.7f}"
        subgroups = {v.strip() for v in str(subgroup or "").split(",") if v.strip()}
        try:
            obs = self._mashup(service, params)
        except AdapterUnavailable:
            raise
        except Exception as exc:
            raise AdapterUnavailable(f"MAST query failed: {type(exc).__name__}: {exc}") from exc
        data = obs.get("data", [])
        if not data:
            return []
        obsids = [d.get("obsid") for d in data if d.get("obsid")]
        try:
            prods = self._mashup("Mast.Caom.Products", {"obsid": ",".join(str(o) for o in obsids)}, pagesize=1000)
        except Exception as exc:
            raise AdapterUnavailable(f"MAST product list failed: {exc}") from exc
        rows, seen = [], set()
        for p in prods.get("data", []):
            fn = str(p.get("productFilename", ""))
            sub = str(p.get("productSubGroupDescription", ""))
            if not fn or fn in seen:
                continue
            if subgroups and sub not in subgroups:
                continue
            if "fast" in fn.rsplit("/", 1)[-1].lower():   # 20-s products ('...-a_fast-lc.fits') are not the 120-s screen
                continue
            seen.add(fn)
            coll = str(p.get("obs_collection") or colls[0])
            uri = p.get("dataURI") or f"mast:{coll}/product/{fn}"
            rows.append({"product_id": fn, "url": f"{MAST_DL}?uri={uri}",
                         "format": "fits_image" if dataproduct_type == "image" else
                                   "fits_cube" if dataproduct_type == "cube" else self._fmt_for(fn, coll),
                         "description": f"MAST {coll} {sub} {fn}",
                         "obsid": p.get("obsID"), "sector": _sector_of(fn), "tic": target.tic,
                         "size_bytes": int(p["size"]) if str(p.get("size") or "").isdigit() else None})
        return as_products(rows[:limit], self.name, "fits_table")

    @staticmethod
    def _fmt_for(fn: str, collection: str) -> str:
        if collection == "TESS":
            return "spoc_lc" if fn.endswith(("-s_lc.fits", "-lc.fits")) else "fits_table"
        if collection in ("Kepler", "K2"):
            return "kepler_lc"
        if fn.endswith((".fits", ".fits.gz")):
            return "fits_table"
        return "fits_image"


def _sector_of(fn: str) -> int | None:
    if "-s0" in fn:
        try:
            return int(fn.split("-s")[1][:4])
        except (IndexError, ValueError):
            return None
    return None


# --------------------------------------------------------------------------- Gaia
GAIA_TAP = "https://gea.esac.esa.int/tap-server/tap"
GAIA_GAVO_TAP = "https://dc.g-vo.org/tap/sync"
_GAIA_MAST_SERVICE = "Mast.Catalogs.GaiaDR3.Cone"
_GAIA_COLS = ("source_id", "ra", "dec", "parallax", "parallax_error", "pmra", "pmdec", "phot_g_mean_mag",
              "bp_rp", "ruwe", "radial_velocity", "non_single_star")
_GAVO_COLS = tuple(col for col in _GAIA_COLS if col not in {"bp_rp", "non_single_star"})


class _InlineCatalogue(ArchiveAdapter):
    formats = ("csv", "table")
    verified = "[V]"
    row_limited = True

    def tap_csv(self, url, adql, *, timeout=120.0, expected_columns=None):
        if expected_columns is None:
            return super().tap_csv(url, adql, timeout=timeout)
        reply = self.http_post(url, data={"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql},
                               timeout=timeout)
        reply.raise_for_status()
        columns, rows = self._parse_tap_csv(url, reply.text)
        if not set(expected_columns) <= set(columns):
            raise AdapterError("TAP response lacks requested columns")
        return rows

    def fetch(self, ref: ProductRef, dest: Path, *, timeout_s: float = 120.0, max_bytes: int | None = None) -> Path:
        if ref.extra.get("inline"):
            return _write_inline_csv(self, ref, dest, max_bytes)
        return super().fetch(ref, dest, timeout_s=timeout_s, max_bytes=max_bytes)

    def _catalogue(self, endpoint, query, label, product_id, description, *, row_suffix=" rows"):
        try:
            rows = self.tap_csv(endpoint, query)
        except Exception as exc:
            raise AdapterUnavailable(f"{label} TAP failed: {type(exc).__name__}: {exc}") from exc
        return as_products([{"product_id": product_id, "format": "csv",
                             "description": f"{description} ({len(rows)}{row_suffix})",
                             "rows": rows, "inline": True}], self.name, "csv")


@register
class GaiaAdapter(_InlineCatalogue):
    """Gaia DR3 astrometry and photometry from ESA, GAVO or MAST."""

    name = "gaia"
    description = "Gaia DR3 astrometry, photometry, RV and NSS tables (cone search + source rows)"
    capabilities = ("astrometry", "catalog")

    def source_checks(self, target, ref, path, product=None):
        """Gaia-specific astrometric fidelity: RUWE, non-single-star flags, parallax."""
        from ..source_checks import gaia_checks

        return gaia_checks(path, target)

    def tap_csv(self, url: str, adql: str, *, timeout: float = 12.0) -> list[dict]:
        data = {"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql}
        reply = (self.http_get(url, params=data, timeout=timeout) if url == GAIA_GAVO_TAP
                 else self.http_post(url, data=data, timeout=timeout))
        reply.raise_for_status()
        columns, rows = self._parse_tap_csv(url, reply.text)
        if not {"source_id", "ra", "dec"} <= set(columns):
            raise AdapterError(f"Gaia TAP at {url} did not return a CSV with source ID and coordinates")
        return rows

    def discover(self, target: Target, *, limit: int = 200, radius_arcsec: float = 30.0, **opts) -> list[ProductRef]:
        from requests import RequestException

        r = radius_arcsec / 3600
        service_params = {"ra": target.ra_deg, "dec": target.dec_deg, "radius": r}
        mast_query = {"service": _GAIA_MAST_SERVICE, "params": service_params,
                      "format": "json", "pagesize": limit, "page": 1}
        routes = []
        for url, table, columns in ((f"{GAIA_TAP}/sync", "gaiadr3.gaia_source", _GAIA_COLS),
                                    (GAIA_GAVO_TAP, "gaia.dr3lite", _GAVO_COLS)):
            adql = (f"SELECT TOP {int(limit)} {', '.join(columns)}, {_nearest('ICRS', target)} AS sep_deg FROM {table} "
                    f"WHERE 1=CONTAINS(POINT('ICRS', ra, dec), CIRCLE('ICRS', {target.ra_deg:.7f}, {target.dec_deg:.7f}, {r:.7f})) "
                    "ORDER BY sep_deg, source_id")
            routes.append((url, adql, table))
        routes.append((MAST_API, mast_query, "MAST Gaia DR3"))
        attempts = []
        for endpoint, query, table in routes:
            attempt = {"endpoint": endpoint, "query": query, "table": table}
            attempts.append(attempt)
            try:
                raw = (_mast_invoke(self, _GAIA_MAST_SERVICE, service_params, limit)["data"]
                       if endpoint == MAST_API else self.tap_csv(endpoint, query))
                rows = []
                for row in raw:
                    sid = row.get("source_id")
                    if type(sid) not in (str, int) or not re.fullmatch(r"[0-9]+", str(sid)):
                        raise ValueError("invalid Gaia source_id")
                    ra, dec = float(row["ra"]), float(row["dec"])
                    if not (0 <= ra < 360 and -90 <= dec <= 90):
                        raise ValueError("invalid Gaia coordinates")
                    sep_deg = _sep_arcsec(ra, dec, target.ra_deg, target.dec_deg) / 3600
                    if sep_deg <= r:
                        rows.append({**{col: row.get(col) for col in _GAIA_COLS}, "source_id": str(sid),
                                     "sep_deg": row.get("sep_deg", sep_deg)})
                rows.sort(key=lambda row: (float(row["sep_deg"]), int(row["source_id"])))
                rows = rows[:limit]
                break
            except (RequestException, OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
                attempt["error"] = f"{type(exc).__name__}: {exc}"
            finally:
                attempt["retrieved_utc"] = now_utc()
        else:
            details = " | ".join(f"{a['endpoint']} {a['error']}" for a in attempts)
            raise AdapterUnavailable(f"Gaia DR3 cone failed: {details}")
        # Persist the cone as one CSV product so the runner has a real file to checksum.
        out = [{"product_id": f"gaia_cone_{target.name.replace(' ', '_')}_r{radius_arcsec:g}as.csv",
                "format": "csv", "url": None, "description": f"Gaia DR3 cone r={radius_arcsec:g}\" ({len(rows)} rows)",
                "rows": rows, "inline": True, "column_names": [*_GAIA_COLS, "sep_deg"],
                "catalogue_endpoint": endpoint, "catalogue_query": query, "catalogue_table": table,
                "catalogue_retrieved_utc": attempt["retrieved_utc"], "catalogue_attempts": attempts,
                "row_limit_reached": len(raw) >= limit}]
        return as_products(out, self.name, "csv")


def _write_inline_csv(adapter: ArchiveAdapter, ref: ProductRef, dest: Path, max_bytes: int | None) -> Path:
    rows = ref.extra.get("rows", [])
    columns = list(rows[0].keys()) if rows else ref.extra.get("column_names", [])
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=columns)
    w.writeheader()
    w.writerows(rows)
    payload = buf.getvalue().encode("utf-8")
    if max_bytes is not None and len(payload) > max_bytes:
        raise AdapterTruncated(f"{adapter.name}:{ref.product_id}: truncated at max_bytes={max_bytes}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(payload)
    return dest


def _fetch_bounded(adapter: ArchiveAdapter, url: str, dest: Path, *, params: dict, timeout_s: float,
                   max_bytes: int | None, product_id: str, fits_header: bool = False) -> Path:
    if max_bytes is not None and adapter._http is None:
        from cygnus.ingest.netio import fetch_to_file

        download = fetch_to_file(url, dest, params=params, timeout_s=timeout_s, max_bytes=max_bytes,
                                 sess=adapter._session)
        if download.get("truncated"):
            dest.unlink(missing_ok=True)
            raise AdapterTruncated(f"{adapter.name}:{product_id}: truncated at max_bytes={max_bytes}")
        if fits_header:
            with dest.open("rb") as fh:
                head = fh.read(80)
            if not head.startswith(b"SIMPLE"):
                dest.unlink(missing_ok=True)
                raise AdapterError(f"{adapter.name} returned non-FITS content for {product_id}: {head!r}")
        return dest
    r = adapter.http_get(url, params=params, timeout=timeout_s)
    r.raise_for_status()
    if max_bytes is not None and len(r.content) > max_bytes:
        raise AdapterTruncated(f"{adapter.name}:{product_id}: truncated at max_bytes={max_bytes}")
    if fits_header and not r.content.startswith(b"SIMPLE"):
        raise AdapterError(f"{adapter.name} returned non-FITS content for {product_id}: {r.content[:80]!r}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(r.content)
    return dest


# --------------------------------------------------------------------------- SkyView
SKYVIEW_CGI = "https://skyview.gsfc.nasa.gov/current/cgi/runquery.pl"


@register
class SkyViewAdapter(ArchiveAdapter):
    """SkyView (NASA GSFC): multi-survey image cutouts (DSS, 2MASS, SDSS, GALEX, WISE...).

    WISE requests returned 404 on 2026-09-23; per-survey terms apply.
    """

    name = "skyview"
    description = "SkyView image cutouts: DSS, 2MASS, SDSS, GALEX, WISE, UKIDSS, FIRST, AKARI"
    formats = ("fits_image",)
    verified = "[V]"

    def discover(self, target: Target, *, limit: int = 5, surveys: list[str] | None = None,
                 size_deg: float = 0.5, pixels: int = 500, **opts) -> list[ProductRef]:
        surveys = surveys or ["DSS2 Blue"]
        rows = []
        for sv in surveys[:limit]:
            pid = f"skyview_{target.name.replace(' ', '_')}_{sv.replace(' ', '')}_0.fits"
            rows.append({"product_id": pid, "url": None, "format": "fits_image",
                         "description": f"SkyView {sv} cutout {size_deg} deg",
                         "survey": sv, "size_deg": size_deg, "pixels": pixels,
                         "position": f"{target.ra_deg:.6f},{target.dec_deg:.6f}"})
        return as_products(rows, self.name, "fits_image")

    def fetch(self, ref: ProductRef, dest: Path, *, timeout_s: float = 180.0, max_bytes: int | None = None) -> Path:
        params = {"Survey": ref.extra["survey"], "Position": ref.extra.get("position"),
                  "Size": ref.extra.get("size_deg", 0.5), "Pixels": ref.extra.get("pixels", 500),
                  "Return": "FITS", "coordinates": "J2000", "projection": "Tan", "scaling": "Linear"}
        return _fetch_bounded(self, SKYVIEW_CGI, dest, params=params, timeout_s=timeout_s, max_bytes=max_bytes,
                              product_id=ref.product_id, fits_header=True)


# --------------------------------------------------------------------------- CDS (VizieR + SIMBAD)
VIZIER_TAP = "https://tapvizier.cds.unistra.fr/TAPVizieR/tap/sync"
SIMBAD_TAP = "https://simbad.idia.ac.za/simbad/sim-tap/sync"
SIMBAD_MIRRORS = ("https://simbad.cfa.harvard.edu/simbad/sim-tap/sync",
                  "https://simbad.cds.unistra.fr/simbad/sim-tap/sync")
VIZIER_ASU = "https://vizier.cfa.harvard.edu/viz-bin/asu-tsv"
VIZIER_IDIA_ASU = "https://vizier.idia.ac.za/viz-bin/asu-tsv"


def _cds_catalogue(adapter, routes, query, label, product_id, description, limit, *, asu_params=None):
    """Record the attempted routes; only availability failures may select a mirror."""
    from ...priorart import _is_tap_outage

    if os.environ.get("CYGNUS_MIRROR_FIRST") == "1" and len(routes) > 1:
        routes = (routes[1], routes[0], *routes[2:]) if routes[0] == SIMBAD_TAP else (*routes[1:], routes[0])
    attempts = []
    for endpoint in routes:
        attempt = {"endpoint": endpoint, "query": query}
        attempts.append(attempt)
        try:
            if endpoint in (VIZIER_ASU, VIZIER_IDIA_ASU):
                attempt["query"] = f"{endpoint}?{urlencode(asu_params)}"
                reply = adapter.http_get(endpoint, params=asu_params, timeout=(3.0, 6.0))
                reply.raise_for_status()
                body = reply.text
                lines = [line for line in body.splitlines() if line.strip() and not line.startswith("#")]
                if ("query_status=error" in body.lower() or "query_status=overflow" in body.lower()
                        or "#Name: B/vsx/vsx" not in body):
                    raise AdapterError("VizieR ASU response is incomplete")
                if not lines:
                    fields = [line.split("\t")[1].strip() for line in body.splitlines()
                              if line.startswith("#Column\t") and len(line.split("\t")) >= 2]
                    if not {"Name", "Type", "Period", "RAJ2000", "DEJ2000"} <= set(fields):
                        raise AdapterError("VizieR ASU response lacks VSX columns")
                    rows, columns = [], fields
                    break
                if len(lines) < 3:
                    raise AdapterError("VizieR ASU response is incomplete")
                fields = [v.strip() for v in lines[0].split("\t")]
                if not {"Name", "Type", "Period", "RAJ2000", "DEJ2000"} <= set(fields):
                    raise AdapterError("VizieR ASU response lacks VSX columns")
                if not all(set(v.strip()) == {"-"} for v in lines[2].split("\t")):
                    raise AdapterError("VizieR ASU response lacks table separator")
                rows = []
                for line in lines[3:]:
                    values = [v.strip() for v in line.split("\t")]
                    if len(values) != len(fields):
                        raise AdapterError("VizieR ASU response has incomplete row")
                    rows.append(dict(zip(fields, values)))
                columns = fields
            else:
                expected = (("main_id", "otype", "ra", "dec", "pmra", "pmdec", "sep_deg") if label == "SIMBAD"
                            else ("Name", "Type", "Period", "RAJ2000", "DEJ2000"))
                rows = adapter.tap_csv(endpoint, query, timeout=(3.0, 6.0), expected_columns=expected)
                columns = list(rows[0]) if rows else []
            break
        except Exception as exc:
            attempt["error"] = f"{type(exc).__name__}: {exc}"
            if endpoint == routes[-1] or not (_is_tap_outage(exc) or isinstance(exc, AdapterError)):
                details = " | ".join(f"{a['endpoint']}: {a['error']}" for a in attempts if "error" in a)
                raise AdapterUnavailable(f"{label} catalogue failed: {details}") from exc
        finally:
            attempt["retrieved_utc"] = now_utc()
    return as_products([{"product_id": product_id, "format": "csv",
                         "description": f"{description} ({len(rows)} rows)", "rows": rows,
                         "column_names": columns, "inline": True, "row_limit_reached": len(rows) >= limit,
                         "catalogue_endpoint": endpoint, "catalogue_query": attempt["query"],
                         "catalogue_retrieved_utc": attempt["retrieved_utc"], "catalogue_attempts": attempts}],
                       adapter.name, "csv")


@register
class VizierAdapter(_InlineCatalogue):
    """CDS VizieR: tens of thousands of catalogues via anonymous TAP. Default table VSX."""

    name = "vizier"
    description = "CDS VizieR TAP catalogue cone searches (default table: B/vsx/vsx variables)"

    def discover(self, target: Target, *, limit: int = 500, radius_arcsec: float = 30.0,
                 table: str = "B/vsx/vsx", **opts) -> list[ProductRef]:
        r = radius_arcsec / 3600
        racol, deccol = "RAJ2000", "DEJ2000"
        adql = (f'SELECT TOP {int(limit)} * FROM "{table}" WHERE '
                f'1=CONTAINS(POINT(\'ICRS\', {racol}, {deccol}), CIRCLE(\'ICRS\', {target.ra_deg:.7f}, {target.dec_deg:.7f}, {r:.7f}))')
        product_id = f"vizier_{table.replace('/', '_')}_{target.name.replace(' ', '_')}.csv"
        description = f"VizieR {table} cone r={radius_arcsec:g}\""
        if table != "B/vsx/vsx":
            return self._catalogue(VIZIER_TAP, adql, "VizieR", product_id, description)
        params = {"-source": table, "-c": f"{target.ra_deg:.7f}{target.dec_deg:+.7f}",
                  "-c.rs": f"{radius_arcsec:.6f}", "-out.all": "1", "-out.max": str(limit)}
        return _cds_catalogue(self, (VIZIER_TAP, VIZIER_ASU, VIZIER_IDIA_ASU), adql, "VizieR", product_id, description, limit,
                              asu_params=params)


@register
class SimbadAdapter(_InlineCatalogue):
    """CDS SIMBAD: object cross-IDs and types via anonymous TAP."""

    name = "simbad"
    description = "CDS SIMBAD TAP object identifications around a position"

    def discover(self, target: Target, *, limit: int = 200, radius_arcsec: float = 30.0, **opts) -> list[ProductRef]:
        r = radius_arcsec / 3600
        adql = (f"SELECT TOP {int(limit)} main_id, otype, ra, dec, pmra, pmdec, {_nearest('ICRS', target)} AS sep_deg FROM basic WHERE "
                f"1=CONTAINS(POINT('ICRS', ra, dec), CIRCLE('ICRS', {target.ra_deg:.7f}, {target.dec_deg:.7f}, {r:.7f})) "
                f"ORDER BY sep_deg, main_id")
        return _cds_catalogue(self, (SIMBAD_TAP, *SIMBAD_MIRRORS), adql, "SIMBAD",
                              f"simbad_{target.name.replace(' ', '_')}.csv", f"SIMBAD cone r={radius_arcsec:g}\"", limit)


# --------------------------------------------------------------------------- NED
NED_TAP = "https://ned.ipac.caltech.edu/tap/sync"   # lowercase path; /TAP/sync is 404 (checked 2026-09-25)


@register
class NedAdapter(_InlineCatalogue):
    """NED (NASA/IPAC): extragalactic identifications and references via TAP."""

    name = "ned"
    description = "NASA/IPAC NED extragalactic object search (cone via TAP)"

    def discover(self, target: Target, *, limit: int = 200, radius_arcsec: float = 60.0, **opts) -> list[ProductRef]:
        r = radius_arcsec / 3600
        adql = (f"SELECT TOP {int(limit)} prefname, ra, dec, prefphytype, {_nearest('ICRS', target)} AS sep_deg FROM objdir WHERE "
                f"1=CONTAINS(POINT('ICRS', ra, dec), CIRCLE('ICRS', {target.ra_deg:.7f}, {target.dec_deg:.7f}, {r:.7f})) "
                f"ORDER BY sep_deg, prefname")
        return self._catalogue(NED_TAP, adql, "NED",
                               f"ned_{target.name.replace(' ', '_')}.csv", f"NED cone r={radius_arcsec:g}\"")


# --------------------------------------------------------------------------- ESO
ESO_OBS_TAP = "https://archive.eso.org/tap_obs/sync"


@register
class EsoAdapter(ArchiveAdapter):
    """ESO Science Archive: VLT/ALMA etc. ObsCore rows; DATALINK resolves the actual FITS."""

    name = "eso"
    description = "ESO Science Archive ObsCore products (VLT/ALMA/large programs)"
    formats = ("fits_table", "fits_image", "table")
    verified = "[V]"

    def discover(self, target: Target, *, limit: int = 20, radius_arcsec: float = 30.0, **opts) -> list[ProductRef]:
        r = radius_arcsec / 3600
        cols = (f"SELECT TOP {int(limit)} dp_id, obs_collection, instrument_name, access_url, access_format, "
                f"dataproduct_type, s_ra, s_dec, target_name FROM ivoa.ObsCore WHERE ")
        names = [n for n in (opts.get("names") or []) if n]
        if names:
            # exact-name selection: spatial cone queries can time out where this answers
            esc = ", ".join("'" + n.replace("'", "''") + "'" for n in names)
            adql = cols + f"target_name IN ({esc})"
        else:
            adql = cols + (f"1=CONTAINS(POINT('ICRS', s_ra, s_dec), "
                           f"CIRCLE('ICRS', {target.ra_deg:.7f}, {target.dec_deg:.7f}, {r:.7f}))")
        try:
            rows = self.tap_csv(ESO_OBS_TAP, adql)
        except Exception as exc:
            raise AdapterUnavailable(f"ESO TAP failed: {type(exc).__name__}: {exc}") from exc
        # ObsCore dataproduct_type decides the reader: spectra carry pipeline RVs and are never light curves
        fk = {"image": ("fits_image", "image"), "cube": ("fits_cube", "image"), "spectrum": ("eso_spectrum", "spectrum")}
        out = [{"product_id": str(x.get("dp_id") or f"eso_{i}"), "url": x.get("access_url"),
                "format": fk.get(str(x.get("dataproduct_type")), ("fits_table", "table"))[0],
                "kind": fk.get(str(x.get("dataproduct_type")), ("fits_table", "table"))[1],
                "description": f"ESO {x.get('obs_collection')} {x.get('instrument_name')}",
                "obs_collection": x.get("obs_collection"), "instrument": x.get("instrument_name")} for i, x in enumerate(rows)]
        return as_products(out[:limit], self.name, "fits_table")


# --------------------------------------------------------------------------- IRSA
IRSA_TAP = "https://irsa.ipac.caltech.edu/TAP/sync"
IRSA_ZTF = "https://irsa.ipac.caltech.edu/cgi-bin/ZTF/nph_light_curves"


@register
class IrsaAdapter(_InlineCatalogue):
    """IRSA (NASA/IPAC): AllWISE/2MASS catalogues via TAP and ZTF light curves via CGI.

    ZTF CGI accepts only ``POS=CIRCLE ra dec radius`` and ``FORMAT`` (MERGE/BAD_DATA 400).
    """

    name = "irsa"
    description = "IRSA: AllWISE/2MASS catalogues (TAP) and ZTF light curves (CGI)"
    formats = ("csv", "table", "ztf_lc")

    def discover(self, target: Target, *, limit: int = 5, radius_arcsec: float = 10.0,
                 mode: str = "wise", **opts) -> list[ProductRef]:
        if mode == "ztf":
            return as_products([{"product_id": f"ztf_{target.name.replace(' ', '_')}.vot",
                                 "url": None, "format": "ztf_lc",
                                 "description": f"ZTF light curves within {radius_arcsec:g}\"",
                                 "ra": target.ra_deg, "dec": target.dec_deg, "radius": radius_arcsec}],
                               self.name, "ztf_lc")
        r = radius_arcsec / 3600
        # IRSA's DISTANCE returns arcsec (verified 2026-09-26 against NED's degrees for the same WISE source)
        adql = (f"SELECT TOP {int(limit)} designation, ra, dec, w1mpro, w2mpro, w3mpro, w4mpro, {_nearest('J2000', target)} AS sep_arcsec "
                f"FROM allwise_p3as_psd "
                f"WHERE 1=CONTAINS(POINT('J2000', ra, dec), CIRCLE('J2000', {target.ra_deg:.7f}, {target.dec_deg:.7f}, {r:.7f})) "
                f"ORDER BY sep_arcsec, designation")
        return self._catalogue(IRSA_TAP, adql, "IRSA",
                               f"irsa_allwise_{target.name.replace(' ', '_')}.csv", f"AllWISE cone r={radius_arcsec:g}\"")

    def fetch(self, ref: ProductRef, dest: Path, *, timeout_s: float = 120.0, max_bytes: int | None = None) -> Path:
        if ref.format == "ztf_lc":
            params = {"POS": f"CIRCLE {ref.extra['ra']} {ref.extra['dec']} {ref.extra['radius'] / 3600}"}
            return _fetch_bounded(self, IRSA_ZTF, dest, params=params, timeout_s=timeout_s, max_bytes=max_bytes,
                                  product_id=ref.product_id)
        return super().fetch(ref, dest, timeout_s=timeout_s, max_bytes=max_bytes)


# --------------------------------------------------------------------------- Legacy Survey
LS_VIEWER = "https://www.legacysurvey.org/viewer"
LS_PORTAL = "https://portal.nersc.gov/cfs/cosmo/data/legacysurvey"


@register
class LegacySurveyAdapter(ArchiveAdapter):
    """Legacy Survey DR9/DR10 optical + unWISE IR cutouts (CC BY 4.0).

    Required credit: "Legacy Surveys / D. Lang (Perimeter Institute)".
    """

    name = "legacysurvey"
    description = "Legacy Survey DR9/DR10 optical + unWISE coadds (CC BY 4.0, credit D. Lang)"
    formats = ("fits_image",)
    verified = "[V]"

    def discover(self, target: Target, *, limit: int = 4, size_arcsec: float = 60.0,
                 layer: str = "ls-dr10", **opts) -> list[ProductRef]:
        rows = [{"product_id": f"legacysurvey_{layer}_{target.name.replace(' ', '_')}.fits",
                 "url": None, "format": "fits_image",
                 "description": f"Legacy Survey {layer} cutout {size_arcsec}\"",
                 "ra": target.ra_deg, "dec": target.dec_deg, "size_arcsec": size_arcsec, "layer": layer}]
        return as_products(rows, self.name, "fits_image")

    def fetch(self, ref: ProductRef, dest: Path, *, timeout_s: float = 180.0, max_bytes: int | None = None) -> Path:
        # the viewer's ``size`` is an integer number of pixels (a float such as "60.0" is an HTTP 500, checked
        # 2026-09-26); convert the requested width at an explicit pixel scale
        pixscale = float(ref.extra.get("pixscale", 0.262))
        params = {"ra": ref.extra["ra"], "dec": ref.extra["dec"],
                  "size": max(1, round(float(ref.extra["size_arcsec"]) / pixscale)), "pixscale": pixscale,
                  "layer": ref.extra["layer"], "fits": "1"}
        return _fetch_bounded(self, f"{LS_VIEWER}/cutout.fits", dest, params=params, timeout_s=timeout_s,
                              max_bytes=max_bytes, product_id=ref.product_id, fits_header=True)


# --------------------------------------------------------------------------- NASA Exoplanet Archive
EXO_TAP = "https://exoplanetarchive.ipac.caltech.edu/TAP/sync"


@register
class ExoArchiveAdapter(_InlineCatalogue):
    """NASA Exoplanet Archive: TOI table and confirmed-planet composite parameters."""

    name = "exoarchive"
    description = "NASA Exoplanet Archive TAP: TOI table, pscomppars confirmed planets"

    def discover(self, target: Target, *, limit: int = 10, mode: str = "toi", **opts) -> list[ProductRef]:
        if mode == "toi" and target.tic:
            adql = (f"SELECT toi, tid, tfopwg_disp, ra, dec, st_tmag, pl_trandep, pl_trandurh, pl_tranmid, pl_orbper "
                    f"FROM toi WHERE tid = {int(target.tic)}")
        elif mode == "planet":
            safe = target.name.lower().replace("'", "")
            adql = (f"SELECT pl_name, hostname, tic_id, ra, dec, pl_orbper, pl_tranmid, pl_trandep, pl_trandur, sy_tmag "
                    f"FROM pscomppars WHERE lower(pl_name) = '{safe}'")
        else:
            r = 30.0 / 3600
            dra = r / max(0.01, math.cos(math.radians(target.dec_deg)))
            adql = (f"SELECT top {int(limit)} toi, tid, tfopwg_disp, ra, dec FROM toi WHERE "
                    f"ra BETWEEN {target.ra_deg - dra:.7f} AND {target.ra_deg + dra:.7f} AND "
                    f"dec BETWEEN {target.dec_deg - r:.7f} AND {target.dec_deg + r:.7f}")
        return self._catalogue(EXO_TAP, adql, "Exoplanet Archive",
                               f"exoarchive_{mode}_{target.name.replace(' ', '_')}.csv",
                               f"Exoplanet Archive {mode} rows", row_suffix="")
