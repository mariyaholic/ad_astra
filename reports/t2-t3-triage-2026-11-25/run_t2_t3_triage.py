"""Reproduce the November fleet review from the source tree and public archive receipts."""

import argparse
import csv
import hashlib
import io
import json
import math
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import requests
import yaml

from cygnus import cloud_diagnostics, t3_packets
from cygnus.campaign.tiers import decide
from cygnus.targets import EXO_TAP, EXOFOP_TOI_URL, exofop_toi_row

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
HAND = ROOT / "docs/handbacks/t2-p02-b02-2026-10-02-10deebcecc06"
ADV = ROOT / "reports/lead-advancement-2026-10-11"
SEP = ROOT / "reports/lead-resolution-2026-09-30"
ACTIVE = ("toi-2666-01", "toi-224-01", "toi-3500-02")
MAST = "https://mast.stsci.edu/api/v0/invoke"
CUT = "https://mast.stsci.edu/tesscut/api/v0.1/sector"
KOA = "https://koa.ipac.caltech.edu/TAP/sync"
LC_LIMIT = 16 * 1024**2
TP_LIMIT = 80 * 1024**2


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read(path):
    return json.loads(path.read_text())


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".part")
    temp.write_text(
        json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    )
    temp.replace(path)


def rel(path):
    return str(path.relative_to(ROOT))


def inventory():
    rows = {}
    for slug, tier in read(HAND / "T3_ELIGIBILITY.json")["targets"].items():
        folder = HAND / "campaigns" / slug
        group = "pixel vetted"
        if not folder.exists():
            folder = HAND / "ATTEMPTS" / slug
            group = "incomplete"
        elif tier["tier_with_spec"] == "closed":
            group = "closed"
        rows[slug] = (folder, folder / "SOURCE_SPEC.yaml", group)
    for path in sorted((ROOT / "campaigns").glob("toi-*/sky_record.json")):
        decision = decide(
            read(path), rejection_note=(path.parent / "REJECTION.md").exists()
        )
        if decision.tier == "T2":
            slug = path.parent.name
            if slug in rows:
                raise ValueError(f"Overlapping selection {slug}")
            rows[slug] = (
                path.parent,
                path.parent.with_suffix(".yaml"),
                "published lead" if slug in ACTIVE else "screen only",
            )
    if Counter(r[2] for r in rows.values()) != {
        "pixel vetted": 17,
        "closed": 2,
        "incomplete": 11,
        "published lead": 3,
        "screen only": 34,
    }:
        raise ValueError("Fleet differs from the pinned November selection")
    return {
        s: (folder, yaml.safe_load(spec.read_text())["targets"][0], group)
        for s, (folder, spec, group) in rows.items()
    }


def request(endpoint, params, parser, *, timeout=45):
    receipt = {"endpoint": endpoint, "query": params, "retrieved_utc": now()}
    try:
        with requests.get(
            endpoint, params=params, timeout=(12, timeout), stream=True
        ) as response:
            receipt["http_status"] = response.status_code
            response.raise_for_status()
            payload = bytearray()
            for chunk in response.iter_content(65536):
                payload.extend(chunk)
                if len(payload) > 64 * 1024**2:
                    raise ValueError("Response exceeds 64 MiB")
            receipt.update(
                bytes=len(payload), sha256=hashlib.sha256(payload).hexdigest()
            )
            receipt["rows"] = parser(bytes(payload))
            receipt["state"] = "answered"
    except (
        requests.RequestException,
        ValueError,
        KeyError,
        RuntimeError,
        csv.Error,
    ) as exc:
        receipt.update(state="inconclusive", error=str(exc).split(" for url:")[0][:350])
    return receipt


def table(required):
    def parse(payload):
        reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig"), newline=""))
        if required not in (reader.fieldnames or []):
            raise ValueError(f"CSV lacks {required}")
        return list(reader)

    return parse


def adql(endpoint, query, key):
    return request(
        endpoint,
        {"query": query, "format": "csv", "lang": "ADQL", "request": "doQuery"},
        table(key),
    )


def mast_call(service, params):
    def parse(payload):
        data = json.loads(payload)
        if data.get("status") != "COMPLETE":
            raise ValueError(data.get("msg") or str(data.get("status")))
        if data.get("paging", {}).get("pagesFiltered", 1) > 1:
            raise ValueError("MAST result exceeds page cap")
        return data["data"]

    return request(
        MAST,
        {
            "request": json.dumps(
                {
                    "service": service,
                    "params": params,
                    "format": "json",
                    "pagesize": 50000,
                    "page": 1,
                },
                separators=(",", ":"),
            )
        },
        parse,
    )


def keep(rows, keys):
    return [{k: row[k] for k in keys if k in row} for row in rows]


def sector(row):
    m = re.search(r"-s(\d{4})-", str(row))
    return int(m[1]) if m else None


def mast_batch(tics):
    filters = [
        {"paramName": "target_name", "values": list(map(str, tics))},
        {"paramName": "obs_collection", "values": ["TESS"]},
        {"paramName": "provenance_name", "values": ["SPOC"]},
    ]
    obs = mast_call("Mast.Caom.Filtered", {"columns": "*", "filters": filters})
    ids = [
        str(r["obsid"])
        for r in obs.get("rows", [])
        if sector(r["obs_id"]) is not None
        and "fast" not in r["obs_id"]
        and str(r["target_name"]) in set(map(str, tics))
    ]
    obs["rows"] = keep(
        obs.get("rows", []),
        [
            "obsid",
            "obs_id",
            "target_name",
            "sequence_number",
            "t_min",
            "t_max",
            "t_obs_release",
            "dataURL",
            "t_exptime",
        ],
    )
    products = []
    for i in range(0, len(ids), 25):
        result = mast_call("Mast.Caom.Products", {"obsid": ",".join(ids[i : i + 25])})
        result["rows"] = keep(
            [
                r
                for r in result.get("rows", [])
                if re.fullmatch(
                    r"tess\d+-s\d+-\d+-\d+-[a-z]_(lc|tp)\.fits", r["productFilename"]
                )
            ],
            ["productFilename", "size", "dataURI", "obsID", "parent_obsid"],
        )
        products.append(result)
    return {"observations": obs, "products": products}


def refresh(fleet):
    receipts = OUT / "receipts"
    tics = {str(t["tic"]) for _, t, _ in fleet.values()}

    def capture(name, fn):
        path = receipts / (name + ".json")
        if not path.exists():
            save(path, fn())
        return read(path)

    def exofop():
        r = request(EXOFOP_TOI_URL, {}, table("TIC ID"), timeout=110)
        rows = r.pop("rows", [])
        r["catalogue_count"] = len(rows)
        r["rows"] = [v for v in rows if v["TIC ID"] in tics]
        return r

    def confirmed():
        cols = (
            "tic_id,pl_name,hostname,ra,dec,pl_orbper,pl_orbpererr1,pl_orbpererr2,pl_tranmid,"
            "pl_tranmiderr1,pl_tranmiderr2,pl_tranmid_systemref,pl_trandur,pl_tranmid_reflink"
        )
        r = adql(EXO_TAP, "SELECT " + cols + " FROM pscomppars", "pl_name")
        rows = r.pop("rows", [])
        r["catalogue_count"] = len(rows)
        r["rows"] = [
            p
            for p in rows
            if p["tic_id"].replace("TIC", "").strip() in tics
            or any(separation(p, t) <= 30 for _, t, _ in fleet.values())
        ]
        return r

    def toi():
        cols = (
            "toi,tid,tfopwg_disp,pl_orbper,pl_orbpererr1,pl_orbpererr2,pl_tranmid,pl_tranmiderr1,"
            "pl_tranmiderr2,pl_trandurh,pl_trandep,rowupdate"
        )
        return adql(
            EXO_TAP,
            "SELECT "
            + cols
            + " FROM toi WHERE tid IN ("
            + ",".join(sorted(tics))
            + ")",
            "toi",
        )

    tasks = [("exofop", exofop), ("pscomppars", confirmed), ("toi", toi)]
    for slug in ("toi-3576-01", "toi-6614-01"):
        tic = fleet[slug][1]["tic"]
        url = f"https://exo.mast.stsci.edu/api/v0.1/dvdata/tess/{tic}/tces/"
        tasks.append((slug + "-dv", lambda url=url: request(url, {}, json.loads)))
    gaia_query = (
        "SELECT TOP 500 source_id,ra,dec,pmra,pmdec,phot_g_mean_mag "
        "FROM gaiadr3.gaia_source WHERE 1=CONTAINS(POINT('ICRS',ra,dec),"
        "CIRCLE('ICRS',251.226157,31.21077,0.03))"
    )
    tasks.append(
        (
            "toi-5699-01-gaia",
            lambda: adql(
                "https://gea.esac.esa.int/tap-server/tap/sync", gaia_query, "source_id"
            ),
        )
    )
    for i in range(0, len(tics), 8):
        subset = sorted(tics)[i : i + 8]
        tasks.append((f"mast-{i:02}", lambda subset=subset: mast_batch(subset)))
    for slug, (_, t, group) in fleet.items():

        def cut(t=t):
            return request(
                CUT,
                {"ra": t["ra_deg"], "dec": t["dec_deg"]},
                lambda b: json.loads(b)["results"],
            )

        tasks.append((slug + "-tesscut", cut))
        if group in ("pixel vetted", "published lead"):
            ra, dec = t["ra_deg"], t["dec_deg"]
            query = (
                "SELECT TOP 100 koaid,object,ra,dec,mjd,utdatetime,exptime,iodout,obstype,datlevel "
                f"FROM koa_hires WHERE ra BETWEEN {ra - 0.02:.8f} AND {ra + 0.02:.8f} "
                f"AND dec BETWEEN {dec - 0.02:.8f} AND {dec + 0.02:.8f}"
            )
            tasks.append((slug + "-hires", lambda q=query: adql(KOA, q, "koaid")))
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda task: capture(*task), tasks))


def separation(p, target):
    if not p.get("ra") or not p.get("dec"):
        return math.inf
    d1, d2 = map(math.radians, (float(p["dec"]), target["dec_deg"]))
    dra = math.radians(float(p["ra"]) - target["ra_deg"])
    a = (
        math.sin((d1 - d2) / 2) ** 2
        + math.cos(d1) * math.cos(d2) * math.sin(dra / 2) ** 2
    )
    return math.degrees(2 * math.asin(math.sqrt(min(a, 1)))) * 3600


def numeric(x):
    try:
        n = float(x)
    except (ValueError, TypeError):
        return None
    return n if math.isfinite(n) else None


def md_rows(report, section):
    start = re.search(r"^## " + section + r"[^\n]*$", report, re.MULTILINE)
    if not start:
        return []
    block = report[start.end() :].split("\n## ", 1)[0]
    return [
        [v.strip().strip("`") for v in line.strip("|").split("|")]
        for line in block.splitlines()
        if line.startswith("| ")
    ][1:]


def draft_events(path):
    report = path.read_text()
    screen = md_rows(report, "Screen events")
    repeats = []
    for i, cells in enumerate(md_rows(report, "Repeat candidates"), 1):
        mid, depth, ref, delta, counts, trials = cells
        product = next((s[0] for s in screen if s[1] == mid), None)
        a, b = map(int, counts.split("/"))
        repeats.append(
            {
                "label": f"screen-{i}",
                "mid_bjd": float(mid),
                "depth_ppm": float(depth),
                "reference_depth_ppm": float(ref),
                "delta_days": float(delta),
                "product": product,
                "allowed": a,
                "tested": b,
                "first_20_periods_days": [
                    float(x) for x in re.findall(r"\d+(?:\.\d+)?", trials)
                ],
                "role": "screen repeat",
            }
        )
    return repeats


def map_sensitivity(diff):
    """Remeasure the saved deficit map after two background choices and two peak-centred windows."""
    if not diff or not diff.get("image") or diff.get("oot_centroid_xy") is None:
        return []
    img = np.asarray(diff["image"], dtype=float)
    if img.ndim != 2 or not np.isfinite(img).all():
        return []
    edge = np.ones(img.shape, dtype=bool)
    edge[1:-1, 1:-1] = False
    y, x = np.indices(img.shape)
    py, px = np.unravel_index(img.argmax(), img.shape)
    rows = []
    for bg in (0.0, float(np.median(img[edge]))):
        for radius in (1, 2):
            w = np.maximum(img - bg, 0) * (
                (abs(y - py) <= radius) & (abs(x - px) <= radius)
            )
            if w.sum() == 0:
                continue
            center = np.array([(w * x).sum(), (w * y).sum()]) / w.sum()
            rows.append(
                {
                    "background_subtracted": bg,
                    "peak_window_pixels": radius * 2 + 1,
                    "centroid_xy": center.tolist(),
                    "distance_from_saved_oot_pix": float(
                        np.linalg.norm(center - diff["oot_centroid_xy"])
                    ),
                }
            )
    return rows


def forensic(slug, folder, t, group):
    raw = folder / "sky_record.json"
    rec = read(raw if raw.exists() else folder / "SOURCE_RECORD.json")
    events, trials, vet_rows, source_files = [], [], [], []
    if group == "screen only":
        events = draft_events(folder / "REPORT.md")
        source_files.append(folder / "REPORT.md")
        nulls = []
    else:
        vp = folder / "vetting/vetting.json"
        vet = read(vp)
        source_files.append(vp)
        native_rejected = rec.get("rejected_events", [])
        for v in [*vet["events"], dict(vet.get("reference") or {}, label="reference")]:
            fit = v.get("fit") or {}
            if not fit.get("mid_bjd"):
                continue
            label = v["label"]
            role = (
                "reference"
                if label == "reference"
                else "rejected"
                if label in native_rejected
                else "fitted repeat"
                if v.get("significant_dip")
                else "weak fit"
            )
            row = {
                "label": label,
                "role": role,
                "sector": v.get("sector"),
                "product": v["product"],
                **{
                    k: fit.get(k)
                    for k in ("mid_bjd", "duration_h", "depth_ppm", "depth_err_ppm")
                },
            }
            events.append(row)
            di = v.get("difference_image") or {}
            vet_rows.append(
                {
                    **row,
                    "checks": v.get("checks", {}),
                    "quality": v.get("quality"),
                    "blend_census": v.get("gaia_neighbours"),
                    "common_mode_neighbours": v.get("neighbours"),
                    "native_aliases": v.get("aliases_from_reference"),
                    "difference_image": {
                        k: w for k, w in di.items() if k not in ("image", "aperture")
                    },
                    "map_sensitivity": map_sensitivity(di),
                }
            )
            if role == "fitted repeat" and v.get("aliases_from_reference"):
                trials.append(
                    {
                        "product": v["product"],
                        "event_bjd": fit["mid_bjd"],
                        "allowed_periods_days": v["aliases_from_reference"][
                            "allowed_periods_days"
                        ],
                    }
                )
        if slug in ACTIVE:
            null_file = ADV / slug / "event_null.json"
            if slug == "toi-3500-02":
                periods = sorted(
                    {
                        r["period_days"]
                        for r in read(SEP / "harps_profiles.json")["profiles"]
                        if not r["sensitivity_only_density_rejected"]
                    }
                )
            elif slug == "toi-2666-01":
                periods = [
                    r["period_days"]
                    for r in read(SEP / "toi2666_s8_aliases.json")["aliases"]
                    if r["state"] == "not_excluded"
                ]
            else:
                periods = [
                    read(SEP / "photometry.json")["toi224_fixed_cycle_fit"][
                        "period_days"
                    ]
                ]
            trials = [
                {
                    "product": e["product"],
                    "event_bjd": e["mid_bjd"],
                    "allowed_periods_days": periods,
                }
                for e in events
                if e["role"] == "reference"
            ]
        else:
            null_file = folder / "event_null.json"
        source_files.append(null_file)
        nulls = list(read(null_file)["events"])
        if slug == "toi-224-01":
            q = read(ADV / "S107_TESTS.json")["native_null"]["events"][0]
            cfg = read(ADV / "RUN_CONFIG_new-sector.json")["config"]["leads"]
            events.append(
                {
                    "label": "S107",
                    "role": "previously tested prediction",
                    "mid_bjd": q["event_bjd"],
                    "duration_h": next(
                        x["duration_h"] for x in cfg if x["slug"] == slug
                    ),
                    "product": q["product"],
                    "depth_ppm": q["observed"]["depth_ppm"],
                    "sector": 107,
                }
            )
            nulls.append(q)
            source_files.append(ADV / "S107_TESTS.json")
    aliases_path = folder / "period_aliases.json"
    aliases = read(aliases_path) if aliases_path.exists() else {}
    if aliases:
        source_files.append(aliases_path)
    epochs = {e["mid_bjd"]: dict(e) for e in events}
    for name, collection in [
        ("screen trial", aliases.get("candidates", [])),
        ("null window", nulls),
    ]:
        for e in collection:
            epochs.setdefault(
                e["event_bjd"],
                {"role": name, "mid_bjd": e["event_bjd"], "product": e.get("product")},
            )
    if aliases.get("reference_epoch_bjd"):
        mid = aliases["reference_epoch_bjd"]
        epochs.setdefault(mid, {"role": "screen reference", "mid_bjd": mid})
    if group == "screen only":
        report = (folder / "REPORT.md").read_text()
        for r in md_rows(report, "Screen events"):
            if len(r) > 2 and numeric(r[1]) is not None:
                mid = float(r[1])
                epochs.setdefault(
                    mid, {"role": "screen window", "mid_bjd": mid, "product": r[0]}
                )
        for r in md_rows(report, "Positive control"):
            if len(r) > 4 and r[2] == "recovered":
                mid = float(r[1])
                epochs.setdefault(
                    mid,
                    {
                        "role": "catalogue control window",
                        "mid_bjd": mid,
                        "product": r[0],
                    },
                )
    for p in ["REPORT.md", "ATTEMPT_STATUS.json", "SOURCE_SPEC.yaml"]:
        if (folder / p).exists():
            source_files.append(folder / p)
    return rec, {
        "events": events,
        "vetting": vet_rows,
        "event_null": nulls,
        "alias_trials": trials,
        "screen_alias_counts": keep(
            aliases.get("candidates", []),
            ["product", "event_bjd", "n_allowed", "n_aliases"],
        ),
        "checked_epochs": list(epochs.values()),
        "sources": sorted(set(map(rel, source_files))),
    }


def comparison(epoch, eph, duration, ident, kind):
    mid = epoch["mid_bjd"]
    period, t0 = numeric(eph.get("pl_orbper")), numeric(eph.get("pl_tranmid"))
    clock = eph.get("pl_tranmid_systemref") or "BJD (scale unspecified)"
    result = {
        "mid_bjd_tdb": mid,
        "role": epoch["role"],
        "object": ident,
        "relation": kind,
        "catalogue_clock": clock,
    }
    if t0 is None or (kind.startswith("confirmed") and "BJD" not in clock.upper()):
        return dict(
            result,
            state="inconclusive",
            reason="Missing barycentric epoch or incompatible clock",
        )
    cycles = (mid - t0) / period if period and period > 0 else None
    k = round(cycles) if cycles is not None else 0
    pred = t0 + k * (period or 0.0)
    err_p, err_t = [
        max(
            (
                abs(n)
                for suffix in ("err1", "err2")
                if (n := numeric(eph.get(field + suffix))) is not None
            ),
            default=None,
        )
        for field in ["pl_orbper", "pl_tranmid"]
    ]
    sigma = math.hypot(err_t or 0, k * (err_p or 0)) * 24
    width = (epoch.get("duration_h") or duration or 0) / 2
    tol = (
        width
        + (numeric(eph.get("pl_trandurh") or eph.get("pl_trandur")) or 0) / 2
        + 3 * sigma
    )
    return dict(
        result,
        fractional_cycle=cycles,
        nearest_cycle=k,
        predicted_bjd=pred,
        residual_hours=(mid - pred) * 24,
        catalog_sigma_hours=sigma if err_t is not None else None,
        tolerance_hours=tol,
        timing_overlap=abs(mid - pred) * 24 <= tol,
        state="linear screen" if cycles is not None else "reference epoch only",
    )


def catalogues(t, receipts):
    tic = str(t["tic"])
    toi = t["name"].removeprefix("TOI-")
    rows = []
    for raw in receipts["exofop"].get("rows", []):
        if raw["TIC ID"] != tic:
            continue
        row = exofop_toi_row(raw)
        row.update(
            pl_tranmiderr1=raw["Epoch (BJD) err"],
            pl_orbpererr1=raw["Period (days) err"],
        )
        rows.append(row)
    source = "ExoFOP"
    if not any(row["toi"] == toi for row in rows):
        rows = [r for r in receipts["toi"].get("rows", []) if r["tid"] == tic]
        source = "NASA TOI"
    exact = [r for r in rows if r["toi"] == toi]
    if len(exact) > 1:
        raise ValueError("Ambiguous exact match")
    planets = []
    for p in receipts["pscomppars"].get("rows", []):
        same = p["tic_id"].replace("TIC", "").strip() == tic
        if same or separation(p, t) <= 30:
            planets.append(
                {
                    **p,
                    "match": "confirmed TIC" if same else "confirmed cone only",
                    "separation_arcsec": separation(p, t),
                }
            )
    return source, exact[0] if exact else {}, rows, planets


def mast_for(t, receipts):
    tic = str(t["tic"])
    pid = {
        p["productFilename"]: p
        for name, r in receipts.items()
        if name.startswith("mast-")
        for part in r["products"]
        for p in part["rows"]
        if "-" + tic.zfill(16) + "-" in p["productFilename"]
    }
    batch = next(
        r
        for n, r in receipts.items()
        if n.startswith("mast-")
        and tic
        in json.loads(r["observations"]["query"]["request"])["params"]["filters"][0][
            "values"
        ]
    )
    answered = batch["observations"]["state"] == "answered" and all(
        r["state"] == "answered" for r in batch["products"]
    )
    return list(pid.values()), answered


def file_hash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def acquire(product, directory, limit, *, download=True):
    from time import monotonic

    name = product["productFilename"]
    size = product["size"]
    if (
        not re.fullmatch(r"tess\d+-s\d+-\d+-\d+-[a-z]_(lc|tp)\.fits", name)
        or product["dataURI"] != "mast:TESS/product/" + name
        or not 0 < size <= limit
    ):
        raise ValueError("Product identity or advertised size outside budget")
    if directory is None:
        raise PermissionError("The designated scratch directory is unavailable.")
    directory = Path(directory)
    path = directory / name
    meta = path.with_suffix(".receipt.json")
    if path.exists() and meta.exists():
        receipt = read(meta)
        if (
            receipt.get("product_id") == name
            and path.stat().st_size == size
            and receipt["sha256"] == file_hash(path)
        ):
            return path, receipt
        raise ValueError("Cached product integrity failure")
    if not download:
        raise FileNotFoundError("Verified FITS and receipt absent in replay mode.")
    # Open the scratch file before any network request so a storage restriction costs no transfer.
    directory.mkdir(parents=True, exist_ok=True)
    url = "https://mast.stsci.edu/api/v0.1/Download/file"
    receipt = {
        "product_id": name,
        "bytes": size,
        "archive": "MAST",
        "retrieved_utc": now(),
        "url": url + "?uri=" + product["dataURI"],
        "storage": "scratch:" + name,
    }
    from tempfile import NamedTemporaryFile

    with NamedTemporaryFile(
        dir=directory, prefix=name + ".", suffix=".part", delete=False
    ) as stream:
        temp = Path(stream.name)
    try:
        deadline = monotonic() + 30
        with (
            temp.open("wb") as stream,
            requests.get(
                url, params={"uri": product["dataURI"]}, stream=True, timeout=(4, 8)
            ) as response,
        ):
            response.raise_for_status()
            for chunk in response.iter_content(65536):
                if monotonic() > deadline or stream.tell() + len(chunk) > size:
                    raise ValueError(
                        "Transfer exceeded the time or advertised size limit"
                    )
                stream.write(chunk)
        if temp.stat().st_size != size:
            raise ValueError("Incomplete transfer")
        receipt["sha256"] = file_hash(temp)
        temp.replace(path)
        save(meta, receipt)
    finally:
        temp.unlink(missing_ok=True)
    return path, receipt


def transfer_reason(exc):
    import errno

    if isinstance(exc, PermissionError) or getattr(exc, "errno", None) == errno.EROFS:
        return "The designated scratch directory is read-only or inaccessible."
    if isinstance(exc, FileNotFoundError):
        return "The scratch cache lacks a verified product for offline replay."
    return type(exc).__name__


def series(path, receipt, t):
    from astropy.io import fits

    with fits.open(path, memmap=True) as hdus:
        hdus.verify("exception")
        h, tab = hdus[1].header, hdus[1].data
        primary = hdus[0].header
        units = hdus[1].columns["PDCSAP_FLUX"].unit
        cadence_s = float(h["TIMEDEL"]) * 86400
        if (
            str(primary["TICID"]) != str(t["tic"])
            or primary["SECTOR"] != sector(receipt["product_id"])
            or primary["TELESCOP"] != "TESS"
            or not math.isclose(cadence_s, 120, abs_tol=0.1)
            or h["TIMESYS"] != "TDB"
            or h["TIMEREF"] != "SOLARSYSTEM"
            or h["TIMEUNIT"] != "d"
            or units not in ("e-/s", "electron/s")
            or hdus[1].columns["PDCSAP_FLUX_ERR"].unit != units
        ):
            raise ValueError("FITS identity, cadence, timing, or flux header mismatch")
        return {
            **receipt,
            "time_bjd_tdb": np.asarray(tab["TIME"], dtype=float)
            + h["BJDREFI"]
            + h.get("BJDREFF", 0)
            + h.get("TIMEZERO", 0),
            "quality": tab["QUALITY"].copy(),
            "flux": tab["PDCSAP_FLUX"].copy(),
            "flux_err": tab["PDCSAP_FLUX_ERR"].copy(),
            "mission": "TESS",
            "instrument": primary["INSTRUME"],
            "sector": primary["SECTOR"],
        }


def untested(reason):
    return {"ran": False, "state": "not_tested", "note": reason}


def independent(
    t, evidence, products, baseline, scratch, allow, *, windows=None, download=True
):
    available = sorted(
        (
            p
            for p in products
            if p["productFilename"].endswith("_lc.fits")
            and sector(p["productFilename"]) not in baseline
        ),
        key=lambda p: p["productFilename"],
        reverse=True,
    )
    result = {
        "baseline_sectors": sorted(baseline),
        "additional_product_ids": [p["productFilename"] for p in available],
        "selected_products": [],
        "downloads": [],
        "tested_epochs": [],
        "transfer_errors": [],
    }
    if not available:
        return {
            **result,
            **untested(
                "The MAST selection contains no additional two-minute SPOC light curve outside the reviewed sectors."
            ),
        }
    trials = [row for row in evidence["alias_trials"] if row["allowed_periods_days"]]
    if not allow or not trials:
        return {
            **result,
            **untested(
                "The event review supplies no actionable trial for these additional sectors."
            ),
        }
    if windows is not None:
        ids = {w["product"].split("/")[-1] for w in windows}
        available = [p for p in available if p["productFilename"] in ids]
    # Reserve one slot for the S79 target-pixel check at TIC 224328450.
    limit = 3 if str(t["tic"]) == "224328450" else 4
    selected = available[:limit]
    if not selected:
        return {
            **result,
            **untested(
                "The trial midpoints fall outside the additional SPOC product spans including the edge margin."
            ),
        }
    result["selected_products"] = [p["productFilename"] for p in selected]
    data = []
    for product in selected:
        try:
            path, receipt = acquire(product, scratch, LC_LIMIT, download=download)
            result["downloads"].append(receipt)
            data.append(series(path, receipt, t))
        except (requests.RequestException, OSError, KeyError, ValueError) as exc:
            result["transfer_errors"].append(
                {"product": product["productFilename"], "reason": transfer_reason(exc)}
            )
    if not data:
        reasons = " ".join(
            dict.fromkeys(row["reason"] for row in result["transfer_errors"])
        )
        return {
            **result,
            **untested("No selected light curve was measured. " + reasons),
        }
    inputs = {(tr["product"], tr["event_bjd"]) for tr in trials}
    admitted = [
        e
        for e in evidence["events"]
        if (e["product"], e["mid_bjd"]) in inputs
        and e["role"] in ("fitted repeat", "reference")
    ]
    test = t3_packets.check_independent_sky(
        t,
        defining_events=admitted,
        period_aliases={"candidates": trials},
        discovery_sectors=baseline,
        adapters={"MAST": data},
    )
    if test["state"] in ("passed", "failed"):
        test["window_statistic_state"] = test["state"]
        test.update(
            state="inconclusive",
            note="The fixed-epoch flux statistic needs local injection recovery and correlated-noise controls.",
        )
    return {**result, **test}


def coverage(slug, t, rec, receipts, evidence):
    products, answered = mast_for(t, receipts)
    live_lc = sorted(
        {
            sector(p["productFilename"])
            for p in products
            if p["productFilename"].endswith("_lc.fits")
        }
    )
    discovery = sorted(
        {
            sector(p["id"])
            for p in rec["products"]
            if p["id"].endswith("_lc.fits")
            and "-" + str(t["tic"]).zfill(16) + "-" in p["id"]
        }
    )
    reviewed = set(discovery)
    cut = receipts[slug + "-tesscut"]
    ffi = sorted({int(r["sector"]) for r in cut.get("rows", [])})
    out = {
        "discovery_sectors": discovery,
        "spoc_sectors": live_lc,
        "tpf_sectors": sorted(
            {
                sector(p["productFilename"])
                for p in products
                if p["productFilename"].endswith("_tp.fits")
            }
        ),
        "tesscut_sectors": ffi,
        "tesscut_state": cut["state"],
        "spoc_state": "answered" if answered else "inconclusive",
    }
    if slug in ACTIVE:
        old = {q["label"]: q for q in read(SEP / "archive_refresh.json")["queries"]}
        old_lc = {
            sector(q["dataURL"])
            for q in old[slug + ":mast:spoc"]["rows"]
            if str(q["dataURL"]).endswith("_lc.fits")
        }
        old_ffi = {int(q["sector"]) for q in old[slug + ":tesscut_sectors"]["rows"]}
        out["spoc_added_since_sept30"] = (
            sorted(set(live_lc) - old_lc) if answered else None
        )
        out["tesscut_added_since_sept30"] = (
            sorted(set(ffi) - old_ffi) if cut["state"] == "answered" else None
        )
        if slug == "toi-2666-01":
            reviewed.add(8)  # The September cutout was measured at the trial windows.
        if slug == "toi-224-01":
            reviewed.add(107)
    out.update(
        previously_reviewed_sectors=sorted(reviewed),
        additional_spoc=sorted(set(live_lc) - reviewed),
        additional_ffi_footprints=sorted(set(ffi) - reviewed),
        mast_products=products,
    )
    windows = []
    for batch in [v for k, v in receipts.items() if k.startswith("mast-")]:
        for o in batch["observations"]["rows"]:
            if (
                o["target_name"] != str(t["tic"])
                or o["sequence_number"] not in out["additional_spoc"]
                or not str(o["dataURL"]).endswith("-s_lc.fits")
            ):
                continue
            for trial in evidence["alias_trials"]:
                for period in trial["allowed_periods_days"]:
                    t0 = trial["event_bjd"]
                    # A generous edge pad covers clock-frame differences and approximate event widths.
                    lo, hi = o["t_min"] + 2400000.5 - 0.3, o["t_max"] + 2400000.5 + 0.3
                    for k in range(
                        math.ceil((lo - t0) / period),
                        math.floor((hi - t0) / period) + 1,
                    ):
                        windows.append(
                            {
                                "sector": o["sequence_number"],
                                "product": o["dataURL"],
                                "period_days": period,
                                "predicted_bjd_tdb": t0 + k * period,
                            }
                        )
    out["possible_spoc_windows"] = windows
    return out


def scientific_route(slug, g, disp, data, gate):
    if g == "closed":
        return (
            9,
            "Closed in the handback after an event-time collision. Retain the individual overlap checks.",
        )
    if disp in ("FP", "FA", "EB", "CP", "KP"):
        return (
            8,
            f"The catalogue labels the TOI {disp}. Keep the residual-event identity separate.",
        )
    if slug in ACTIVE:
        return ACTIVE.index(slug), {
            "toi-2666-01": "Measure component velocities across eclipse phases and fit an SB2 orbit.",
            "toi-224-01": "Resolve the close components or register pixel and pointing controls through a repeat eclipse.",
            "toi-3500-02": "Resolve the 3.7-arcsecond pair during a predicted window and measure both stars.",
        }[slug]
    if g == "incomplete":
        return (
            6,
            "Recover measured event windows with both flanks before repeating the native null test.",
        )
    if g == "screen only":
        return (
            7,
            "Group overlapping screen times, verify known epochs and obtain target-pixel localization and event nulls.",
        )
    if gate.localization == "failed":
        return (
            8,
            "Recheck displacement on the source pixels before using any trial period.",
        )
    if not any(v["role"] == "fitted repeat" for v in data["events"]):
        return (
            7,
            "Recover a significant event at a predeclared epoch before allocating follow-up.",
        )
    if slug == "toi-5699-01":
        return (
            3,
            "Test the S79 scattered-light signature and register the deficit against neighboring stars.",
        )
    if slug == "toi-1938-01":
        return (
            4,
            "Measure each S65 deficit against the contaminating stars and repeat the injection test.",
        )
    return (
        5,
        "Resolve the event against field stars and test the flagged photometry in separate data.",
    )


def primary_concern(rec, group, gate):
    if group == "incomplete":
        return "The coverage guard found no measured defining window."
    if group == "screen only":
        return "Event pixels and fixed-epoch nulls await vetting."
    return "Pixel localization " + str(gate.localization or "unavailable") + "."


def tpf_recheck(slug, t, data, cover, scratch, *, download=True):
    from astropy.io import fits

    from cygnus.campaign.vet import difference_image

    if slug != "toi-5699-01":
        return untested(
            "The review has no registered PRF and event-specific uncertainty image for this source."
        )
    event = next(e for e in data["events"] if e["role"] == "fitted repeat")
    pid = event["product"].replace("_lc.fits", "_tp.fits")
    product = next(
        (p for p in cover["mast_products"] if p["productFilename"] == pid), None
    )
    pin = next(
        p
        for p in read(HAND / "campaigns" / slug / "FOLLOWUP_PRODUCTS.json")["ancillary"]
        if p["id"] == pid
    )
    gaia = read(OUT / "receipts" / (slug + "-gaia.json"))
    result = {
        **untested(
            "The saved Gaia cone lacks the individual source rows needed to register the four neighbours."
        ),
        "t3_prf_resolution": True,
        "event_bjd_tdb": event["mid_bjd"],
        "selected_product": pid,
        "expected_sha256_from_handback": pin["sha256"],
        "expected_bytes": pin["bytes"],
        "calibration": {
            "version": "UPDATED_2.0",
            "sector": 79,
            "camera": 1,
            "ccd": 2,
            "grid": "https://archive.stsci.edu/missions/tess/models/prf_fitsfiles/start_s0004/cam1_ccd2/",
            "state": "not_tested",
        },
        "gaia_source_receipt": "receipts/" + slug + "-gaia.json",
        "gaia_cone_state": gaia["state"],
        "downloads": [],
        "tpf_recheck": [],
        "next_observation": {
            "trial_anchor_bjd_tdb": event["mid_bjd"],
            "trial_period_days": 25.0714,
            "duration_h": event["duration_h"],
            "depth_ppm": event["depth_ppm"],
            "depth_err_ppm": event["depth_err_ppm"],
            "target_cadence_min": 2,
            "baseline_h_each_side": 1.5,
            "target_binned_depth_precision_ppm": 160,
            "design": "Refit the timing uncertainty before scheduling. Measure the target and each resolved neighbour through the same window. Extend the baselines to cover timing uncertainty and use comparison stars to track background and pointing.",
        },
    }
    if product is None:
        result["note"] += (
            " The MAST selection lacks the pinned S79 target-pixel product."
        )
        return result
    try:
        path, receipt = acquire(product, scratch, TP_LIMIT, download=download)
        result["downloads"].append(receipt)
        if receipt["sha256"] != pin["sha256"]:
            raise ValueError("Historical SHA-256 mismatch")
        with fits.open(path, memmap=True) as hdus:
            h = hdus[1].header
            primary = hdus[0].header
            if (
                str(primary["TICID"]) != str(t["tic"])
                or primary["SECTOR"] != 79
                or primary["CAMERA"] != 1
                or primary["CCD"] != 2
                or h["TIMESYS"] != "TDB"
                or h["TIMEREF"] != "SOLARSYSTEM"
                or h["BJDREFI"] != 2457000
                or h.get("TIMEZERO", 0) != 0
                or h["TIMEUNIT"] != "d"
            ):
                raise ValueError("Target, detector or timing header mismatch")
        pixels = difference_image(
            path,
            t["ra_deg"],
            t["dec_deg"],
            [(event["label"], event["mid_bjd"], event["duration_h"] / 24)],
            n_boot=200,
            seed=20261125,
        )
        result["tpf_recheck"].append(
            {
                "product": pid,
                "result": pixels["events"][event["label"]],
                "seed": 20261125,
                "n_bootstrap": 200,
            }
        )
    except (OSError, ValueError, requests.RequestException, KeyError) as exc:
        reason = transfer_reason(exc)
        result["tpf_recheck"].append(
            {"product": pid, "state": "not_tested", "reason": reason}
        )
        result["note"] += (
            " The independently computed S79 target-pixel diagnostic requires the pinned FITS. "
            + reason
        )
    return result


def packet(row, rec, t, data, koa, scratch, *, download=True):
    slug, cover = row["slug"], row["coverage"]
    allow = (
        row["disposition"] in ("PC", "APC")
        and row["group"] in ("published lead", "pixel vetted")
        and row["priority_group"] < 8
    )
    sky = independent(
        t,
        data,
        cover["mast_products"],
        cover["previously_reviewed_sectors"],
        scratch,
        allow,
        windows=cover["possible_spoc_windows"],
        download=download,
    )
    prf = tpf_recheck(slug, t, data, cover, scratch, download=download)
    koa_text = (
        f"KOA returned {len(koa['rows'])} HIRES rows in the coordinate box."
        if koa["state"] == "answered"
        else "KOA returned an incomplete response."
    )
    meta = {
        "ran": koa["state"] == "answered" or cover["spoc_state"] == "answered",
        "state": "inconclusive",
        "note": f"MAST lists {len(cover['spoc_sectors'])} SPOC sectors. {koa_text} "
        "The source of the eclipse requires measurements during an event.",
        "queries": [
            {
                "archive": "KOA HIRES",
                **{k: koa[k] for k in ("endpoint", "query", "retrieved_utc")},
            }
        ],
        "rows": koa.get("rows", []),
    }
    trials = data["alias_trials"] if allow else []
    roles = {"fitted repeat", "previously tested prediction"}
    if slug in ACTIVE:
        roles.add("reference")
    events = [
        {**e, "product_id": e["product"]} for e in data["events"] if e["role"] in roles
    ]
    notes = {
        "toi-224-01": "S107 SPOC and FFI share an epoch. The October SPOC bootstrap trials measured "
        "0.446–0.713 arcsec displacements at ratios of 5.22–5.55. The S106 artifact supplies no timing constraint.",
        "toi-3500-02": "The earlier calibrated two-source fit changed preference with registration and model floor. "
        "The S101 artifact supplies no timing constraint. Six HARPS velocities leave the orbit unresolved.",
        "toi-2666-01": "Published spectroscopy identifies an SB2. The October HIRES browse audit accepted February "
        "red orders and rejected May red orders. The two eclipse times still lack measured component velocities tied to phase.",
        "toi-5699-01": "The blend census passed at the reference depth of 1,985 ppm. E1 measures "
        "809.53 ± 161.06 ppm. Its background shifted by −15.6 times the random-epoch scatter and its first-axis "
        "centroid shifted by +5.0 times that scatter. All four persistent screen windows carried quality or pointing "
        "flags. The reference and E1 define the 25.0714-day trial only under a common-source, common-cycle model.",
    }
    tests = {
        "archive_metadata": meta,
        "rv_fit": untested(
            "A calibrated series of component velocities tied to the event was unavailable."
        ),
        "prf_source_fit": prf,
        "independent_sky": sky,
    }
    diagnostics = {
        "schema": "cygnus.cloud_diagnostics/1",
        "tests": tests,
        "tpf_recheck": prf.get("tpf_recheck", []),
        "complete": all(x["ran"] for x in tests.values()),
        "defining_events": events,
        "period_aliases_days": sorted(
            {p for q in trials for p in q["allowed_periods_days"]}
        ),
        "trial_anchors_bjd_tdb": sorted({q["event_bjd"] for q in trials}),
        "localization_trials": data["vetting"],
        "event_null": data["event_null"],
        "inherited_checks": rec["checks"],
        "source_artifacts": data["sources"],
        "exact_source": row["exact_source"],
        "ephemeris_comparisons": row["ephemeris_comparisons"],
        "gate": row["gate"],
        "scoped_prf_eligible": row["scoped_prf_eligible"],
        "coverage": cover,
        "specialist_review": notes.get(slug),
        "supplemental_sources": [rel(ADV / "REPORT.md"), rel(SEP / "REPORT.md")]
        if slug in ACTIVE
        else [],
        "individual_transit_and_ttv_review": untested(
            "The cached catalogue comparison uses linear ephemerides. This review has no updated "
            "table of individual published midtimes or timing variations for these windows."
        ),
    }
    src = row["exact_source"]
    target = {
        **t,
        "period_days": numeric(src.get("pl_orbper")),
        "depth_ppm": numeric(src.get("pl_trandep")),
        "defining_events": {e["label"]: e["mid_bjd"] for e in events},
        "period_aliases": diagnostics["period_aliases_days"],
    }
    verdict = cloud_diagnostics.synthesize_t3_verdict(rec, diagnostics, target)
    verdict.update(
        triage_action=row["action"],
        packet_scope="scientific review",
        event_gate=row["gate"]["tier"],
        catalogue_disposition=row["disposition"],
        localization=row["gate"]["localization"],
    )
    if slug in ACTIVE and verdict["verdict"] == "archival_ceiling":
        followup = {
            "toi-224-01": (
                "component-resolving photometer",
                (
                    "Measure the close pair reported by SOAR across a predicted eclipse. Record each component's "
                    "flux, image registration and reference-star motion through ingress, egress and both flanks."
                ),
            ),
            "toi-2666-01": (
                "high-resolution optical spectrograph",
                (
                    "Resolve both sets of lines at six or more barycentrically timed epochs across trial phases. "
                    "Track instrumental zero points and line blending, then test whether the component velocities "
                    "and eclipse times admit one binary orbit."
                ),
            ),
            "toi-3500-02": (
                "imaging photometer resolving the 3.7-arcsecond pair",
                (
                    "Measure both stars through ingress, egress and flanking baseline at a trial window. "
                    "Use comparison stars and seeing measurements to test leakage between the two apertures."
                ),
            ),
        }
        instrument, reason = followup[slug]
        verdict["next_observations"] = [
            {
                "instrument": instrument,
                "frame": t["frame"],
                "ra_deg": t["ra_deg"],
                "dec_deg": t["dec_deg"],
                "epoch": t["epoch"],
                "reason": reason,
            }
        ]
    if row["priority_group"] == 8:
        # The synthesis reports input availability. The scientific rejection applies to the stated interpretation.
        verdict["next_observations"] = []
    if slug == "toi-5699-01":
        predicted = 2460477.8493187497 + 36 * 25.0714
        reason = (
            f"Test the conditional E1 + 36 × 25.0714 d window centered on {predicted:.5f} BJD_TDB. "
            "The trial predicts a 5.568 h, 810 ppm event. Obtain red-optical differential photometry of "
            "TIC 224328450 and each resolved neighbour with ≤120 s sampling and ≥1.5 h on each flank. "
            "Aim for ≤160 ppm uncertainty in the fitted depth. Verify site visibility, timing drift and "
            "injection recovery before interpreting a missed eclipse. The trial lacks a measured forecast uncertainty."
        )
        verdict["next_observations"] = [
            {
                "instrument": "ground-based imaging photometer",
                "frame": t["frame"],
                "ra_deg": t["ra_deg"],
                "dec_deg": t["dec_deg"],
                "epoch": t["epoch"],
                "predicted_bjd_tdb": predicted,
                "trial_period_days": 25.0714,
                "duration_h": 5.568,
                "depth_ppm": 809.5257075039384,
                "reason": reason,
            }
        ]
    folder = OUT / "targets" / slug
    save(folder / "diagnostics.json", diagnostics)
    save(folder / "T3_VERDICT.json", verdict)
    dossier = cloud_diagnostics.render_t3_dossier(rec, diagnostics, verdict, target)
    dossier = dossier.split("## Reproduction")[0].replace(
        "The surviving trial periods in days are",
        "The conditional trial periods in days are",
    )
    dossier = dossier.replace(
        "A dip can come from the target or a nearby eclipsing source. The PRF fit compares the "
        "supplied source positions. The RV fit tests velocity changes tied to a trial transit "
        "ephemeris. The photometry checks for repetition at predicted observing epochs.",
        "A target eclipse, a neighbouring variable and a change in pointing or background "
        "can produce a deficit in the TESS aperture. The recorded tests above give the evidence "
        "available for each event.",
    )
    lines = [
        dossier,
        "## Event identity and localization",
        "",
        f"{row['source_service']} lists {t['name']} on TIC {t['tic']} as {row['disposition']}. {row['action']}",
        "",
    ]
    if slug in notes:
        lines += [notes[slug], ""]
    lines += [
        (
            "The positions and checks below use the saved TESS SPOC measurements. "
            "The flux convention is 1 ppt = 1,000 ppm = 0.1%."
        ),
        "",
    ]
    for v in data["vetting"]:
        if v["role"] == "reference":
            continue
        check = v["checks"].get("Difference-image centroid", ["not_tested"])
        diff = v["difference_image"]
        details = f"{v['label']} ({v['role']}) has localization state {check[0]}."
        if all(
            numeric(diff.get(k)) is not None
            for k in (
                "offset_from_oot_centroid_arcsec",
                "oot_offset_over_sigma",
                "offset_from_target_arcsec",
            )
        ):
            details += (
                f" The deficit lies {diff['offset_from_oot_centroid_arcsec']:.2f} arcsec from the "
                f"out-of-transit photocenter ({diff['oot_offset_over_sigma']:.2f} bootstrap uncertainties) "
                f"and {diff['offset_from_target_arcsec']:.2f} arcsec from the catalogue position."
            )
        lines += [details, ""]
    for e in data["events"]:
        for h in row["ephemeris_comparisons"]:
            if h["mid_bjd_tdb"] != e["mid_bjd"] or h.get("residual_hours") is None:
                continue
            lines += [
                (
                    f"{e['label']} in `{e['product']}` lies {h['residual_hours']:+.3f} h from the "
                    f"{h['object']} prediction (comparison window ±{h['tolerance_hours']:.3f} h)."
                ),
                "",
            ]
    lines += [
        (
            "The search used linear catalogue predictions. Individual published transit times and plausible "
            "timing variations remain open where the receipts lack those measurements."
        ),
        "",
    ]
    null_counts = [
        f"{n['null']['k']}/{n['null']['n']}"
        for n in data["event_null"]
        if n.get("null", {}).get("n")
    ]
    if null_counts:
        lines += [
            "The event-free windows yielded exceedance counts of "
            + ", ".join(null_counts)
            + ". A zero count resolves only 1/N. "
            "Overlapping windows reuse cadences and cannot be combined into independent trials. "
            "The search-wide false-alarm rate remains unmeasured.",
            "",
        ]
    lines += [
        "## Reproduction",
        "",
        (
            "Run the campaign script with `--offline-receipts` from this checkout. "
            "[Campaign script](../../run_t2_t3_triage.py) · [Measurements and input paths](diagnostics.json) · "
            "[Search log](../../SEARCH_LOG.md)"
        ),
        "",
    ]
    (folder / "T3_DOSSIER.md").write_text("\n".join(lines))
    if row["priority_group"] == 8 or rec.get("rejected_events"):
        write_closure(row, data)
    return verdict


def write_closure(row, data):
    folder = OUT / "targets" / row["slug"]
    folder.mkdir(parents=True, exist_ok=True)
    lines = [f"# {row['target']} event review", ""]
    cat_closed = row["disposition"] in ("FP", "FA", "EB", "KP", "CP")
    if cat_closed:
        lines += [
            (
                f"{row['source_service']} lists TIC {row['tic']} as {row['disposition']} "
                f"(source row updated {row['exact_source'].get('rowupdate', 'at an unspecified time')}). "
                "This closes the catalogued signal's candidate route. The residual events have their own timing tests."
            ),
            "",
        ]
    elif row["group"] == "closed":
        lines += [
            (
                "The handback closed the additional-signal interpretation after its ephemeris comparison failed. "
                "The table repeats the test against the November receipt."
            ),
            "",
        ]
    elif row["slug"] in ACTIVE:
        lines += [
            (
                "The historical artifact rejection applies only to the event listed below. The retained "
                "eclipses still have an unverified source or orbit."
            ),
            "",
        ]
    else:
        lines += [
            (
                "The defining-event localization failed. The deficit position relative to the "
                "out-of-transit photocenter and the catalogue star gives two different source checks. "
                "The event cannot establish a target-hosted transit or a period."
            ),
            "",
        ]
    events = data["events"]
    if row["slug"] in ACTIVE:
        events = [e for e in events if e["role"] == "rejected"]
    if row["group"] == "closed" or cat_closed:
        lines += [
            "| Event | BJD_TDB | Exact TOI | O−C (h) | Half-window (h) | Overlap |",
            "|---|---:|---|---:|---:|---|",
        ]
        for e in events:
            for c in row["ephemeris_comparisons"]:
                if (
                    c["mid_bjd_tdb"] == e["mid_bjd"]
                    and c["relation"] == "exact TOI"
                    and c.get("residual_hours") is not None
                ):
                    lines.append(
                        f"| {e['label']} | {e['mid_bjd']:.6f} | {c['object']} | {c['residual_hours']:+.3f} "
                        f"| {c['tolerance_hours']:.3f} | {'yes' if c['timing_overlap'] else 'no'} |"
                    )
        lines += [
            "",
            (
                "The half-window adds the two transit half-durations and three propagated ephemeris "
                "uncertainties, assuming zero covariance. A timing overlap is compatible with the published "
                "sequence. Exact identity requires individual midtimes and a timing-variation assessment."
            ),
            "",
        ]
    failed = [
        v
        for v in data["vetting"]
        if v["label"] in {e["label"] for e in events}
        and (
            v["role"] == "rejected"
            or v["checks"].get("Difference-image centroid", [""])[0] == "failed"
        )
    ]
    if failed:
        lines += [
            "| Event | Product | BJD_TDB | Offset from photocenter (arcsec) | Bootstrap ratio | Offset from star (arcsec) |",
            "|---|---|---:|---:|---:|---:|",
        ]
        for v in failed:
            d = v["difference_image"]
            lines.append(
                f"| {v['label']} | `{v['product']}` | {v['mid_bjd']:.6f} | "
                f"{d['offset_from_oot_centroid_arcsec']:.2f} | {d['oot_offset_over_sigma']:.2f} | "
                f"{d['offset_from_target_arcsec']:.2f} |"
            )
        lines += [
            "",
            (
                "The photocenter offsets can reflect blended light, pointing or registration. "
                "A specific contaminating star requires a registered source fit."
            ),
            "",
        ]
    lines += [
        (
            f"[Source vetting](../../../../{row['source_record']}/vetting/VETTING.md) · "
            "[Campaign measurements](../../t2_fleet_triage.json)"
        ),
        "",
    ]
    (folder / "REJECTION.md").write_text("\n".join(lines))


def assemble(fleet, receipts, scratch, *, download=True):
    rows = []
    for slug, (folder, t, group) in fleet.items():
        rec, data = forensic(slug, folder, t, group)
        source, exact, siblings, planets = catalogues(t, receipts)
        disp = exact.get("tfopwg_disp") or "unknown"
        gate = decide(rec)
        scoped = decide(
            rec,
            spec={
                "t3_prf_resolution": True,
                "budget": {"tpf_bytes": TP_LIMIT},
                "discriminating_question": "Which source accounts for the deficit?",
            },
        )
        priority, action = scientific_route(slug, group, disp, data, gate)
        cover = coverage(slug, t, rec, receipts, data)
        comparisons = []
        for e in data["checked_epochs"]:
            for r in siblings:
                comparisons.append(
                    comparison(
                        e,
                        r,
                        t["duration_h"],
                        "TOI-" + r["toi"],
                        "exact TOI" if r == exact else "sibling TOI",
                    )
                )
            for p in planets:
                comparisons.append(
                    comparison(e, p, t["duration_h"], p["pl_name"], p["match"])
                )
        koa = receipts.get(slug + "-hires", {})
        gate_data = gate.as_dict()
        historical = read(HAND / "T3_ELIGIBILITY.json")["targets"].get(slug)
        row = {
            "slug": slug,
            "target": t["name"],
            "tic": t["tic"],
            "group": group,
            "priority_group": priority,
            "action": action,
            "position": rec["targets"][0],
            "evidence": rec.get("evidence"),
            "source_record": rel(folder),
            "source_service": source,
            "exact_source": exact,
            "disposition": disp,
            "tic_rows": siblings,
            "confirmed_rows": planets,
            "gate": gate_data,
            "saved_handback_gate": historical,
            "scoped_prf_eligible": group == "pixel vetted"
            and scoped.tier == "T3"
            and scoped.localization == "inconclusive"
            and "analysis.prf.profile_source_preference" in scoped.allowed,
            "events": data["events"],
            "event_null": data["event_null"],
            "screen_alias_counts": data["screen_alias_counts"],
            "checked_epochs": data["checked_epochs"],
            "ephemeris_comparisons": comparisons,
            "coverage": cover,
            "checks": keep(rec["checks"], ["name", "state", "note"]),
            "native_products": rec["products"],
            "concern": primary_concern(rec, group, gate),
            "koaid": [r["koaid"] for r in koa.get("rows", [])],
            "koa_state": koa.get("state", "not_tested"),
            "sources": data["sources"],
        }
        if group == "incomplete":
            row.update(
                guard_failure=read(HAND / "errors" / (slug + ".json"))["error"],
                attempt_fits=data["vetting"],
            )
        if group in ("pixel vetted", "published lead"):
            v = packet(row, rec, t, data, koa, scratch, download=download)
            row.update(
                verdict=v["verdict"], packet="targets/" + slug + "/T3_DOSSIER.md"
            )
        if group == "closed":
            write_closure(row, data)
        rows.append(row)
    return sorted(
        rows,
        key=lambda r: (
            r["priority_group"],
            len(r["gate"]["blockers"]),
            float(r["target"][4:]),
        ),
    )


def main(argv=None):
    from triage_report import write_outputs

    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--offline-receipts",
        action="store_true",
        help="Read cached metadata and verified scratch products without network access.",
    )
    mode.add_argument(
        "--refresh",
        action="store_true",
        help="Fetch missing metadata receipts only. Preserve every saved receipt.",
    )
    args = parser.parse_args(argv)
    fleet = inventory()
    if args.refresh:
        refresh(fleet)
    receipts = {p.stem: read(p) for p in sorted((OUT / "receipts").glob("*.json"))}
    required = {
        "exofop",
        "toi",
        "pscomppars",
        "toi-5699-01-gaia",
        "toi-3576-01-dv",
        "toi-6614-01-dv",
    }
    required.update(
        f"mast-{i:02}" for i in range(0, len({x[1]["tic"] for x in fleet.values()}), 8)
    )
    required.update(slug + "-tesscut" for slug in fleet)
    required.update(
        slug + "-hires"
        for slug, (_, _, g) in fleet.items()
        if g in ("pixel vetted", "published lead")
    )
    if missing := required.difference(receipts):
        parser.error(
            "Missing receipts: "
            + ", ".join(sorted(missing))
            + ". Use --refresh to retrieve them."
        )
    scratch = Path.home() / ".cache/cygnus/scratch/t2_t3_triage_2026_11_25"
    rows = assemble(fleet, receipts, scratch, download=not args.offline_receipts)
    write_outputs(OUT, rows, receipts)
    print(
        f"{len(rows)} fleet records, {sum('packet' in r for r in rows)} diagnostic packets, "
        f"{len(receipts)} cached receipts."
    )


if __name__ == "__main__":
    main()
