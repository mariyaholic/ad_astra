"""Fetch the catalogues and survey images listed in the Sky Explorer README."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

WT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WT / "src"))
from cygnus import skyrecord  # noqa: E402
from cygnus.publish.atlas import slug  # noqa: E402

OUT = Path(__file__).resolve().parent / "data"
IMG = OUT / "fields"
PROV = OUT / "PROVENANCE.json"
UA = {"User-Agent": "cygnus-sky-explorer/0.1 (public-data fetch)"}

GAIA_TAP = "https://gea.esac.esa.int/tap-server/tap/sync"
VIZIER_TAP = "https://tapvizier.cds.unistra.fr/TAPVizieR/tap/sync"
EXO_TAP = "https://exoplanetarchive.ipac.caltech.edu/TAP/sync"
HIPS2FITS = "https://alasky.cds.unistra.fr/hips-image-services/hips2fits"

# Zoom-field radius per target (deg): clusters get their pack cone radius, stars a small field.
FIELD_RADIUS = {"Pleiades": 1.0, "M44": 1.0, "NGC 5139": 0.5, "NGC 6819": 0.25}
DEFAULT_RADIUS = 0.2
FIELD_GMAX = {"Pleiades": 14.0, "M44": 15.0, "NGC 5139": 16.0}
DEFAULT_GMAX = 17.0
GAIA_SOURCE = "Gaia DR3 gaia_source (ESA/Gaia/DPAC)"
GAIA_TERMS = "ESA Gaia data: CC BY-SA 3.0 IGO; acknowledge ESA/Gaia/DPAC"
EXO_TERMS = "NASA Exoplanet Archive: public; acknowledge per archive policy"

# Exoplanet Archive host names for the project's target names.
EXO_HOSTS = {
    "Pi Mensae": "HD 39091", "HD 209458": "HD 209458", "WASP-12": "WASP-12",
    "TRAPPIST-1": "TRAPPIST-1", "GJ 1214": "GJ 1214", "51 Peg": "51 Peg",
    "AU Mic": "AU Mic", "WASP-126": "WASP-126", "DS Tuc": "DS Tuc A",
    "Iota Horologii": "iot Hor",  # absent from pscomppars on 2026-09-24
    "Proxima Centauri": "Proxima Cen",
}
HOST_LIST = ", ".join(f"'{host}'" for host in EXO_HOSTS.values())


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def tap(url: str, adql: str, timeout: int = 300) -> bytes:
    import requests

    r = requests.post(url, data={"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql},
                      headers=UA, timeout=timeout)
    r.raise_for_status()
    return r.content


def write_provenance(prov: dict) -> None:
    PROV.write_text(json.dumps(prov, indent=1, ensure_ascii=False), encoding="utf-8")


def record_failure(prov: dict, key: str, error: Exception) -> None:
    prov[key] = {"when": now(), "error": repr(error)[:500]}
    write_provenance(prov)


def record(prov: dict, key: str, **kw) -> None:
    prov[key] = {"retrieved_utc": now(), **kw}
    write_provenance(prov)


def save_csv(prov: dict, name: str, content: bytes, *, source: str, endpoint: str, query: str,
             failure_key: str | None = None, **extra) -> int:
    (OUT / name).write_bytes(content)
    if failure_key:
        prov.pop(failure_key, None)
    rows = content.count(b"\n") - 1
    record(prov, name, source=source, endpoint=endpoint, query=query, rows=rows, sha256=hashlib.sha256(content).hexdigest(), **extra)
    return rows


CATALOGUES = {
    "bsc": ("bsc5.csv", VIZIER_TAP, ('SELECT HR, Name, RAJ2000, DEJ2000, Vmag, "B-V" FROM "V/50/catalog" '
         "WHERE Vmag <= 6.5 AND RAJ2000 IS NOT NULL"),
        dict(source="Yale Bright Star Catalogue 5th rev. ed. (Hoffleit & Warren 1991), VizieR V/50", terms="VizieR/CDS: free use with acknowledgement of CDS and the catalogue authors")),
    "density": ("gaia_density_hpx5_g11.csv", GAIA_TAP, ("SELECT hpx, COUNT(*) AS n, AVG(x) AS x, AVG(y) AS y, AVG(z) AS z FROM ("
         "SELECT GAIA_HEALPIX_INDEX(5, source_id) AS hpx, COS(RADIANS(dec))*COS(RADIANS(ra)) AS x, "
         "COS(RADIANS(dec))*SIN(RADIANS(ra)) AS y, SIN(RADIANS(dec)) AS z FROM gaiadr3.gaia_source "
         "WHERE phot_g_mean_mag < 11) AS t GROUP BY hpx"),
        dict(source=GAIA_SOURCE, note="cell centre = mean unit vector of member sources",
             terms=GAIA_TERMS), 900),
    "planets": ("planets_pscomppars.csv", EXO_TAP, ("SELECT hostname, pl_name, pl_letter, pl_orbper, pl_orbsmax, pl_rade, pl_radj, pl_bmasse, pl_orbeccen, "
         "pl_eqt, pl_orbper_reflink, pl_rade_reflink, st_teff, st_rad, st_mass, st_spectype, sy_dist, disc_year, discoverymethod, tran_flag, "
         "pl_dens, pl_insol, pl_ratror, pl_imppar, pl_trandur, pl_orbincl, pl_bmassprov, st_met, st_metratio, st_logg, st_age, st_lum, st_rotp, st_vsin "
         f"FROM pscomppars WHERE hostname IN ({HOST_LIST}) ORDER BY hostname, pl_orbper"),
        dict(source="NASA Exoplanet Archive, Planetary Systems Composite Parameters", note="pscomppars mixes values from several references per planet; pl_orbper_reflink and pl_rade_reflink name the period and radius references",
             terms=EXO_TERMS)),
}


def fetch_catalogue(prov: dict, key: str) -> None:
    filename, endpoint, query, metadata, *timeout = CATALOGUES[key]
    save_csv(prov, filename, tap(endpoint, query, *timeout), endpoint=endpoint, query=query, **metadata)


def selected_targets(targets: dict, only: set[str]):
    return ((name, target) for name, target in targets.items() if not only or name in only)


def fetch_fields(prov: dict, targets: dict, only: set[str]) -> None:
    for name, t in selected_targets(targets, only):
        fn = f"field_{slug(name)}.csv"
        fail_key = f"FAILED:field:{name}"
        try:
            r = FIELD_RADIUS.get(name, DEFAULT_RADIUS)
            g = FIELD_GMAX.get(name, DEFAULT_GMAX)
            q = ("SELECT TOP 6000 source_id, ra, dec, phot_g_mean_mag AS g, bp_rp, parallax, pmra, pmdec, "
                 "teff_gspphot FROM gaiadr3.gaia_source WHERE 1 = CONTAINS(POINT('ICRS', ra, dec), "
                 f"CIRCLE('ICRS', {t['ra_deg']:.8f}, {t['dec_deg']:.8f}, {r})) AND phot_g_mean_mag < {g} "
                 "ORDER BY phot_g_mean_mag")
            try:
                b = tap(GAIA_TAP, q)
            except Exception:
                time.sleep(15)  # Gaia TAP sync intermittently answers 408/reset under load; retry once
                b = tap(GAIA_TAP, q)
        except Exception as e:  # one flaky cone must not abort a 1,000-target pass
            record_failure(prov, fail_key, e)
            print("FAILED field", name, repr(e)[:200])
            continue
        rows = save_csv(prov, fn, b, source=GAIA_SOURCE, endpoint=GAIA_TAP, query=q,
                        failure_key=fail_key, radius_deg=r, g_max=g,
                        terms=GAIA_TERMS)
        print("field", name, rows)
        time.sleep(1)


def fetch_spectra(prov: dict) -> None:
    """Published atmospheric spectra of the project's planets: the catalogue of spectra and the data points."""
    names = [r.split(",")[0].strip('"') for r in tap(EXO_TAP, f"SELECT pl_name FROM pscomppars WHERE hostname IN ({HOST_LIST})").decode().splitlines()[1:]]
    inlist = ", ".join("'" + n + "'" for n in names)
    queries = {
        "spectra_catalogue.csv": ("NASA Exoplanet Archive, Atmospheric Spectroscopy (spectra)",
            f"SELECT pl_name, spec_type, authors, num_datapoints, instrument, facility, minwavelng, maxwavelng, note, bibcode "
            f"FROM spectra WHERE pl_name IN ({inlist}) ORDER BY pl_name, spec_type, authors"),
        "spectra_transmission.csv": ("NASA Exoplanet Archive, Transit Spectroscopy (transitspec)",
            f"SELECT plntname, centralwavelng, bandwidth, plntransdep, plntransdeperr1, plntransdeperr2, plntransdeplim, "
            f"plnratror, facility, instrument, plntranreflink FROM transitspec WHERE plntname IN ({inlist}) ORDER BY plntname, centralwavelng"),
        "spectra_emission.csv": ("NASA Exoplanet Archive, Emission Spectroscopy (emissionspec)",
            f"SELECT plntname, centralwavelng, bandwidth, especlipdep, especlipdeperr1, especlipdeperr2, especlipdeplim, "
            f"espbritemp, espbritemperr1, espbritemperr2, espbritemplim, facility, instrument, note, plntreflink "
            f"FROM emissionspec WHERE plntname IN ({inlist}) ORDER BY plntname, centralwavelng"),
    }
    for fn, (src, q) in queries.items():
        b = tap(EXO_TAP, q)
        rows = save_csv(prov, fn, b, source=src, endpoint=EXO_TAP, query=q,
                        note="Published measurements with their references; species identifications are not part of these tables",
                        terms=EXO_TERMS + " and cite the listed references")
        print(fn, rows)


def fetch_images(prov: dict, targets: dict, only: set[str]) -> None:
    import requests

    IMG.mkdir(parents=True, exist_ok=True)
    for name, t in selected_targets(targets, only):
        fn = f"fields/{slug(name)}.jpg"
        if (OUT / fn).exists():
            continue  # already fetched (possibly by a previous pass); record() entry already in PROVENANCE
        fov = 2 * FIELD_RADIUS.get(name, DEFAULT_RADIUS)
        hips = "CDS/P/PanSTARRS/DR1/color-z-zg-g" if t["dec_deg"] > -29 else "CDS/P/2MASS/color"
        params = {"hips": hips, "ra": f"{t['ra_deg']:.6f}", "dec": f"{t['dec_deg']:.6f}", "fov": f"{fov:.4f}",
                  "width": 768, "height": 768, "projection": "TAN", "format": "jpg"}
        r = requests.get(HIPS2FITS, params=params, headers=UA, timeout=180)
        r.raise_for_status()
        if not r.headers.get("content-type", "").startswith("image/"):
            raise RuntimeError(f"{name}: unexpected content type {r.headers.get('content-type')}")
        (OUT / fn).write_bytes(r.content)
        survey = "Pan-STARRS1 DR1 (g, zg, z colour composite)" if "PanSTARRS" in hips else "2MASS (J, H, Ks colour composite)"
        record(prov, fn, source=f"{survey} via CDS hips2fits, HiPS {hips}", endpoint=HIPS2FITS, query=params,
               sha256=hashlib.sha256(r.content).hexdigest(), bytes=len(r.content), fov_deg=fov, orientation="north up, east left (TAN)",
               terms=("Pan-STARRS1: public (acknowledge PS1 and STScI/MAST)" if "PanSTARRS" in hips
                      else "2MASS: public (acknowledge UMass and IPAC/Caltech, NASA and NSF)")
               + "; HiPS rendering by CDS")
        print("image", name, len(r.content))
        time.sleep(1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", default=[])
    ap.add_argument("--skip", nargs="*", default=[], help="bsc density fields planets spectra images")
    ap.add_argument("--missing", action="store_true", help="only targets without a field file yet (new analyses)")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    prov = json.loads(PROV.read_text(encoding="utf-8")) if PROV.exists() else {}
    res = json.loads((WT / "docs" / "tier1_pack" / "NAME_RESOLUTIONS.json").read_text(encoding="utf-8"))
    targets = {k: v for k, v in res.items() if v.get("ok")}
    # targets that analyses declare with explicit positions (sky records) get fields and images too
    for rec in skyrecord.load_records(WT):
        for t in rec.get("targets", []):
            if t["name"] not in targets and "ra_deg" in t:
                targets[t["name"]] = {"ra_deg": t["ra_deg"], "dec_deg": t["dec_deg"]}
    only = set(a.only)
    if a.missing:
        only = {n for n in targets if not (OUT / f"field_{slug(n)}.csv").exists()} or {"<none>"}
        a.skip = list(set(a.skip) | {"bsc", "density", "planets", "spectra"})
    whole_sky, selected = (prov,), (prov, targets, only)
    steps = {"fields": (fetch_fields, selected), "spectra": (fetch_spectra, whole_sky),
             "images": (fetch_images, selected)}
    for k in ("bsc", "density", "fields", "planets", "spectra", "images"):
        if k in a.skip:
            continue
        try:
            fn, args = steps.get(k, (fetch_catalogue, (prov, k)))
            fn(*args)
            print("ok", k)
        except Exception as e:  # record the failure; never fabricate a substitute
            record_failure(prov, f"FAILED:{k}", e)
            print("FAILED", k, repr(e)[:300])


if __name__ == "__main__":
    main()
