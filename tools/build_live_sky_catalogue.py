#!/usr/bin/env python3
"""Pack the verified Sky Explorer extracts for the live observatory."""

import ast
import csv
import hashlib
import json
import math
import struct
from itertools import pairwise
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPLORER = ROOT / "design-system/mockups"
DATA = EXPLORER / "data"
OUTPUT = ROOT / "src/cygnus/publish/static/sky"
RECORD = struct.Struct("<4f")

NAMED_HR = {
    "Deneb": 7924,
    "Sirius": 2491,
    "Vega": 7001,
    "Betelgeuse": 2061,
    "Rigel": 1713,
    "Polaris": 424,
    "Altair": 7557,
    "Alcyone": 1165,
}
M31 = {
    "ra_deg": 10.684793,
    "dec_deg": 41.269065,
    "frame": "Equatorial J2000",
    "source": "NASA/IPAC Extragalactic Database, MESSIER 031",
    "url": "https://ned.ipac.caltech.edu/Documents/Guides/Interface/ObjectLookup",
}


def verified_rows(filename, receipt, expected):
    source = DATA / filename
    if hashlib.sha256(source.read_bytes()).hexdigest() != receipt["sha256"]:
        raise ValueError(f"Source checksum mismatch for {source}")
    with source.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != expected or len(rows) != receipt["rows"]:
        raise ValueError(f"Unexpected row count in {source}")
    return rows


def stars_from(rows):
    stars = []
    for row in rows:
        ra, dec, mag = map(float, (row["RAJ2000"], row["DEJ2000"], row["Vmag"]))
        bv = float(row["B-V"]) if row["B-V"].strip() else math.nan
        if not (0 <= ra < 360 and -90 <= dec <= 90 and math.isfinite(mag)):
            raise ValueError(f"Invalid BSC5 coordinates or magnitude for HR {row['HR']}")
        stars.append((int(row["HR"]), ra, dec, mag, bv))
    stars.sort(key=lambda star: (star[3], star[0]))
    return stars


def density_from(rows):
    cells = sorted(rows, key=lambda row: int(row["hpx"]))
    if [int(cell["hpx"]) for cell in cells] != list(range(len(cells))):
        raise ValueError("Gaia DR3 HEALPix indices must cover every level-5 cell")
    peak = max(int(cell["n"]) for cell in cells)
    densities = []
    for cell in cells:
        x, y, z = (float(cell[axis]) for axis in "xyz")
        length = math.hypot(x, y, z)
        if not 0.99 <= length <= 1.001 or int(cell["n"]) <= 0:
            raise ValueError(f"Invalid Gaia DR3 cell {cell['hpx']}")
        densities.append((x / length, z / length, -y / length, math.log1p(int(cell["n"])) / math.log1p(peak)))
    return densities, peak


def separation_cosine(a, b):
    ra1, dec1 = map(math.radians, a[1:3])
    ra2, dec2 = map(math.radians, b[1:3])
    return math.sin(dec1) * math.sin(dec2) + math.cos(dec1) * math.cos(dec2) * math.cos(ra1 - ra2)


def constellation_sticks(stars, indices):
    source = EXPLORER / "build_explorer.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    polylines = next(
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "CONSTELLATION_POLYLINES" for target in node.targets)
    )
    sticks = {}
    cutoff = math.cos(math.radians(30))
    for name, paths in polylines.items():
        pairs = []
        for path in paths:
            for start, end in pairwise(path):
                a, b = indices[start], indices[end]
                if separation_cosine(stars[a], stars[b]) > cutoff:
                    pairs.append([a, b])
        sticks[name] = pairs
    return sticks, str(source.relative_to(ROOT))


def pack(file, fields, rows, source, receipt, **notes):
    payload = b"".join(RECORD.pack(*row) for row in rows)
    details = {
        "file": file,
        "count": len(rows),
        "byte_length": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "record_bytes": RECORD.size,
        "fields": fields,
        "source_file": str((DATA / source).relative_to(ROOT)),
        "provenance": receipt,
        **notes,
    }
    return payload, details


def main():
    provenance = json.loads((DATA / "PROVENANCE.json").read_text(encoding="utf-8"))
    bsc_file = "bsc5.csv"
    gaia_file = "gaia_density_hpx5_g11.csv"
    stars = stars_from(verified_rows(bsc_file, provenance[bsc_file], 8404))
    density, peak = density_from(verified_rows(gaia_file, provenance[gaia_file], 12288))
    indices = {star[0]: i for i, star in enumerate(stars)}
    constellations, constellation_source = constellation_sticks(stars, indices)
    landmarks = {
        name: {"hr": hr, "ra_deg": stars[indices[hr]][1], "dec_deg": stars[indices[hr]][2]}
        for name, hr in NAMED_HR.items()
    }
    landmarks["M31"] = {"name": "Andromeda core", **M31}
    star_payload, star_metadata = pack(
        "stars.bin", ["ra_deg", "dec_deg", "vmag", "bv"], [star[1:] for star in stars],
        bsc_file, provenance[bsc_file], order="V magnitude ascending, then HR ascending",
        missing_bv="IEEE-754 NaN", missing_bv_count=sum(math.isnan(star[4]) for star in stars),
        frame="BSC5 equatorial J2000",
    )
    density_payload, density_metadata = pack(
        "milkyway.bin", ["x", "y", "z", "log_density"], density,
        gaia_file, provenance[gaia_file], order="Gaia nested HEALPix index ascending",
        healpix_level=5, selection="Gaia DR3 phot_g_mean_mag < 11",
        density="log1p(n) / log1p(max_count)", max_count=peak,
        coordinates="Normalized cell mean in ICRS: x=cos(dec)*cos(ra), y=sin(dec), z=-cos(dec)*sin(ra)",
    )
    metadata = {
        "version": 1,
        "format": "Little-endian IEEE-754 float32, four values per record, no binary headers",
        "stars": star_metadata,
        "milkyway": density_metadata,
        "constellation_source": constellation_source,
        "constellation_layout": "By IAU abbreviation, zero-based pairs indexing stars.bin",
        "constellations": constellations,
        "landmarks": landmarks,
    }
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / star_metadata["file"]).write_bytes(star_payload)
    (OUTPUT / density_metadata["file"]).write_bytes(density_payload)
    (OUTPUT / "catalogue.json").write_text(
        json.dumps(metadata, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8",
    )
    segments = sum(map(len, constellations.values()))
    print(f"stars.bin: {len(stars):,} stars, {len(star_payload):,} bytes")
    print(f"milkyway.bin: {len(density):,} Gaia DR3 cells, {len(density_payload):,} bytes")
    print(f"catalogue.json: {len(constellations)} constellation figures, {segments} sticks, {len(landmarks)} landmarks")


if __name__ == "__main__":
    main()
