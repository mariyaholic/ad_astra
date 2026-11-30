"""Build the Sky Explorer from recorded archive inputs and sky records."""

from __future__ import annotations

import csv
import html
import json
import math
import re
from pathlib import Path

import numpy as np

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from cygnus import skyrecord  # noqa: E402

HERE = Path(__file__).resolve().parent
WT = HERE.parents[1]
DATA = HERE / "data"
OUT = HERE / "explorer"
PACK = WT / "docs" / "tier1_pack"

SVC = {
    "mast": "MAST", "gaia": "ESA Gaia", "skyview": "NASA SkyView", "cds": "CDS",
    "ned": "NED", "eso": "ESO", "irsa": "IRSA", "legacysurvey": "Legacy Surveys",
}

CONST = {
    "And": "Andromeda", "Ant": "Antlia", "Aps": "Apus", "Aqr": "Aquarius", "Aql": "Aquila", "Ara": "Ara",
    "Ari": "Aries", "Aur": "Auriga", "Boo": "Boötes", "Cae": "Caelum", "Cam": "Camelopardalis", "Cnc": "Cancer",
    "CVn": "Canes Venatici", "CMa": "Canis Major", "CMi": "Canis Minor", "Cap": "Capricornus", "Car": "Carina",
    "Cas": "Cassiopeia", "Cen": "Centaurus", "Cep": "Cepheus", "Cet": "Cetus", "Cha": "Chamaeleon",
    "Cir": "Circinus", "Col": "Columba", "Com": "Coma Berenices", "CrA": "Corona Australis",
    "CrB": "Corona Borealis", "Crv": "Corvus", "Crt": "Crater", "Cru": "Crux", "Cyg": "Cygnus",
    "Del": "Delphinus", "Dor": "Dorado", "Dra": "Draco", "Equ": "Equuleus", "Eri": "Eridanus", "For": "Fornax",
    "Gem": "Gemini", "Gru": "Grus", "Her": "Hercules", "Hor": "Horologium", "Hya": "Hydra", "Hyi": "Hydrus",
    "Ind": "Indus", "Lac": "Lacerta", "Leo": "Leo", "LMi": "Leo Minor", "Lep": "Lepus", "Lib": "Libra",
    "Lup": "Lupus", "Lyn": "Lynx", "Lyr": "Lyra", "Men": "Mensa", "Mic": "Microscopium", "Mon": "Monoceros",
    "Mus": "Musca", "Nor": "Norma", "Oct": "Octans", "Oph": "Ophiuchus", "Ori": "Orion", "Pav": "Pavo",
    "Peg": "Pegasus", "Per": "Perseus", "Phe": "Phoenix", "Pic": "Pictor", "Psc": "Pisces",
    "PsA": "Piscis Austrinus", "Pup": "Puppis", "Pyx": "Pyxis", "Ret": "Reticulum", "Sge": "Sagitta",
    "Sgr": "Sagittarius", "Sco": "Scorpius", "Scl": "Sculptor", "Sct": "Scutum", "Ser": "Serpens",
    "Sex": "Sextans", "Tau": "Taurus", "Tel": "Telescopium", "Tri": "Triangulum", "TrA": "Triangulum Australe",
    "Tuc": "Tucana", "UMa": "Ursa Major", "UMi": "Ursa Minor", "Vel": "Vela", "Vir": "Virgo", "Vol": "Volans",
    "Vul": "Vulpecula",
}
GREEK = {"Alp": "α", "Bet": "β", "Gam": "γ", "Del": "δ", "Eps": "ε", "Zet": "ζ", "Eta": "η", "The": "θ",
         "Iot": "ι", "Kap": "κ", "Lam": "λ", "Mu": "μ", "Nu": "ν", "Xi": "ξ", "Omi": "ο", "Pi": "π", "Rho": "ρ",
         "Sig": "σ", "Tau": "τ", "Ups": "υ", "Phi": "φ", "Chi": "χ", "Psi": "ψ", "Ome": "ω"}

# Conventional constellation figures drawn through BSC5 HR entries. Resolve
# positions from the saved catalogue extract, including shared figure vertices
# such as α And in the Great Square and β Tau in Auriga's pentagon.
CONSTELLATION_POLYLINES = {
    "And": ((15, 165, 337, 603), (337, 269, 226)),
    "Aql": ((7525, 7557, 7602), (7557, 7377, 7235), (7710, 7447, 7377, 7236)),
    "Aqr": ((8232, 8414, 8518, 8559, 8597, 8698, 8709, 8834),
            (8559, 8539, 8518), (8232, 8499, 8418)),
    "Ari": ((546, 553, 617, 887, 951),),
    "Aur": ((1708, 2088, 2095, 1791, 1577, 1708), (1708, 1605, 1612, 1641)),
    "Boo": ((5340, 5506, 5681, 5602, 5435, 5429, 5340), (5340, 5235)),
    "CMa": ((2294, 2491, 2653, 2693, 2827), (2491, 2574, 2657), (2693, 2618, 2282, 2294)),
    "CMi": ((2845, 2943),),
    "Cap": ((7754, 7776, 7936, 7980, 8204, 8322, 8278, 8167, 8075, 7776),),
    "Car": ((2326, 3117, 3307, 3685, 4037, 4199, 3890, 3699, 3307),),
    "Cas": ((21, 168, 264, 403, 542),),
    "Cen": ((5459, 5267, 5132, 4819, 4621, 4467), (4819, 5231, 5440, 5576),
            (5231, 5190, 5288, 5248, 5132), (4819, 5028)),
    "Cep": ((8162, 8238, 8974, 8694, 8465, 8162), (8238, 8694)),
    "Cet": ((74, 188, 334, 402, 539, 681, 804, 911, 813, 718, 804),
            (188, 585, 539), (402, 509, 585)),
    "CrB": ((5778, 5747, 5793, 5849, 5889, 5947, 5971),),
    "Crv": ((4623, 4630, 4662, 4757, 4786, 4630),),
    "Cru": ((4730, 4763), (4656, 4853)),
    "Cyg": ((7924, 7796, 7615, 7417), (7528, 7796, 7949), (7528, 7420, 7328), (7949, 8115)),
    "Dra": ((4434, 4787, 5291, 5744, 5986, 6132, 6396, 7310, 7582, 7685, 7462, 7352, 6927, 6688),
            (6688, 6705, 6536, 6554, 6688)),
    "Eri": ((1666, 1617, 1560, 1520, 1463, 1298, 1231, 1136, 1084, 984, 874, 818, 850, 919,
             1003, 1088, 1173, 1213, 1240, 1453, 1464, 1347, 897, 794, 721, 674, 566, 472),),
    "Gem": ((2891, 2777, 2473, 2286, 2216), (2990, 2905, 2763, 2650, 2484, 2421),
            (2891, 2990), (2777, 2650), (2905, 2985), (2473, 2540)),
    "Gru": ((8353, 8411, 8486, 8556, 8425), (8425, 8636, 8675, 8747, 8787, 8820), (8556, 8636)),
    "Her": ((6212, 6220, 6418, 6324, 6212), (6212, 6148, 6406), (6148, 6095),
            (6220, 6168, 6092), (6418, 6485, 6588, 6695), (6324, 6410, 6526, 6623, 6779)),
    "Hya": ((3410, 3418, 3454, 3547, 3492, 3482, 3410),
            (3547, 3665, 3787, 3748, 3903, 3994, 4094, 4232, 4314, 4450, 4552, 5020, 5287)),
    "Leo": ((3982, 3975, 4057, 4031, 3905, 3873), (4057, 4357, 4534, 4359, 4357), (4359, 3982)),
    "Lep": ((1865, 1829, 1983, 2035, 1998, 1865, 1702), (1829, 1654), (1998, 2085)),
    "Lib": ((5531, 5685, 5787, 5531, 5603), (5787, 5812)),
    "Lyr": ((7001, 7051, 7056, 7001), (7056, 7139, 7178, 7106, 7056)),
    "Oph": ((6056, 6075, 6175, 6378, 6445, 6698, 6603, 6556, 6299, 6149, 6056), (6378, 6453)),
    "Ori": ((2061, 1852, 1903, 1948, 1790, 2061), (1852, 1713, 2004, 1948),
            (1790, 1879, 2061), (1903, 1931, 1899), (1790, 1543), (1570, 1544, 1543, 1552, 1567, 1601)),
    "Per": ((834, 915, 1017, 1122, 1220, 1203, 1228), (1017, 921, 936, 941), (1122, 1135)),
    "Peg": ((15, 8775, 8781, 39, 15), (8775, 8650, 8667, 8454), (8781, 8634, 8450, 8308), (8450, 8430)),
    "PsA": ((8728, 8720, 8695, 8576, 8431, 8447, 8628, 8728), (8431, 8326, 8305)),
    "Psc": ((8852, 8916, 8911, 8984, 8969, 8852), (8969, 9072, 224, 294, 361, 434, 437, 489, 549, 596),
            (596, 510, 437)),
    "Pup": ((2451, 2553, 2878, 3165, 2773, 2451), (3165, 3045, 3185)),
    "Sco": ((5953, 6084, 6134, 6165, 6241, 6247, 6271, 6380, 6553, 6615, 6580, 6527, 6508),
            (5984, 5953, 5944)),
    "Sgr": ((6746, 6859, 6879, 6746), (6859, 6913, 7039, 6859), (6879, 7194, 7039),
            (7039, 7121, 7234, 7194), (7121, 7217, 7264)),
    "Tau": ((1910, 1457, 1412, 1346, 1373, 1409, 1791), (1346, 1239, 1030)),
    "Tri": ((544, 622, 664, 544),),
    "UMa": ((5191, 5054, 4905, 4660, 4301, 4295, 4554, 4660), (4301, 3323, 3775, 4295),
            (3775, 3569, 3594), (4295, 4335, 4033, 4069), (4554, 4518, 4375, 4377)),
    "UMi": ((424, 6789, 6322, 6116, 5903, 5563, 5735, 6116),),
    "Vel": ((3207, 3485, 3734, 3940, 4216, 3786, 3634, 3207),),
    "Vir": ((4540, 4689, 4825, 4910, 4932), (4825, 4963, 5056), (4910, 5107, 5264, 5338, 5487),
            (5056, 5315, 5359, 5338)),
}


def slug(name: str) -> str:
    return re.sub(r"-+", "-", "".join(c.lower() if c.isalnum() else "-" for c in name)).strip("-")


def fnum(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ background sky
def load_bsc() -> tuple[list, list, list]:
    stars, by_const = [], {}
    hr_to_idx: dict[int, int] = {}
    for r in csv.DictReader((DATA / "bsc5.csv").open(encoding="utf-8")):
        ra, dec, v = fnum(r["RAJ2000"]), fnum(r["DEJ2000"]), fnum(r["Vmag"])
        if ra is None or dec is None or v is None:
            continue
        bv = fnum(r["B-V"])
        name = (r["Name"] or "").strip()
        m = re.match(r"^(\d*)\s*([A-Z][a-z]{1,2})?\s*(\d?)\s*([A-Z][A-Za-z]{2})$", name)
        label, const = "", None
        if m:
            const = m.group(4)
            if m.group(2) in GREEK:
                label = GREEK[m.group(2)] + (m.group(3) or "") + " " + const
            elif m.group(1):
                label = m.group(1) + " " + const
        if const in CONST:
            by_const.setdefault(const, []).append((ra, dec, v))
        hr_to_idx[int(r["HR"])] = len(stars)
        stars.append([round(ra, 4), round(dec, 4), round(v, 2), None if bv is None else round(bv, 2),
                      label if v < 4.0 else ""])
    consts = []
    for c, pts in by_const.items():
        w = np.array([10 ** (-0.4 * p[2]) for p in pts])
        ra, dec = np.radians([p[0] for p in pts]), np.radians([p[1] for p in pts])
        vec = np.array([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)]) @ w
        vec /= np.linalg.norm(vec)
        consts.append([c, CONST[c], round(math.degrees(math.atan2(vec[1], vec[0])) % 360, 2),
                       round(math.degrees(math.asin(vec[2])), 2)])
    const_lines = []
    for polylines in CONSTELLATION_POLYLINES.values():
        for path in polylines:
            for hr_a, hr_b in zip(path, path[1:]):
                a, b = hr_to_idx.get(hr_a), hr_to_idx.get(hr_b)
                if a is not None and b is not None and sep_deg(stars[a], stars[b]) < 30:
                    const_lines.append([a, b])
    return stars, consts, const_lines


def load_density() -> list:
    f = next(DATA.glob("gaia_density_hpx5_*.csv"), None)
    if not f:
        return []
    out = []
    for r in csv.DictReader(f.open(encoding="utf-8")):
        x, y, z, n = map(float, (r["x"], r["y"], r["z"], r["n"]))
        nrm = math.sqrt(x * x + y * y + z * z)
        out.append([round(math.degrees(math.atan2(y, x)) % 360, 3), round(math.degrees(math.asin(z / nrm)), 3), int(n)])
    return out


# ------------------------------------------------------------------ footprints
def parse_footprint(row: dict, anchors: dict) -> dict | None:
    """Return the sky shape a manifest row's recorded query covered, or None when not position-bounded."""
    q, pid = row["query"], row["product_id"]
    try:
        qj = json.loads(q) if q.strip().startswith("{") else {}
    except json.JSONDecodeError:
        qj = {}
    filt = qj.get("filters", {}) if isinstance(qj.get("filters"), dict) else {}
    if "coordinates" in filt and "radius_deg" in filt:
        (ra, dec), r = filt["coordinates"], float(filt["radius_deg"])
        what = f"{filt.get('obs_collection', '')} {filt.get('dataproduct_type', '')} cone".strip()
        return {"shape": "circle", "ra": ra, "dec": dec, "r": r, "what": what}
    if "resolved_ra_dec" in qj and "size_px" in qj:  # TESScut: 21 arcsec pixels
        ra, dec = qj["resolved_ra_dec"]
        s = qj["size_px"] * 21.0 / 3600
        return {"shape": "box", "ra": ra, "dec": dec, "w": s, "h": s, "what": f"TESS FFI cutout, sector {qj.get('sector')}, {qj['size_px']} px"}
    if isinstance(qj.get("radius_deg"), (int, float)) and "resolved_ra_dec" in qj:
        ra, dec = qj["resolved_ra_dec"]
        return {"shape": "circle", "ra": ra, "dec": dec, "r": float(qj["radius_deg"]),
                "what": f"{qj.get('obs_collection', '')} {qj.get('dataproduct_type', '')} cone".strip()}
    m = re.search(r"CIRCLE\('(?:ICRS|J2000)',\s*([-\d.]+),\s*([-\d.]+),\s*([-\d.]+)\)", q)
    if m:
        what = "Gaia DR3 source cone" if row["service"] == "gaia" else "AllWISE source cone"
        return {"shape": "circle", "ra": float(m.group(1)), "dec": float(m.group(2)), "r": float(m.group(3)), "what": what}
    m = re.search(r"position=([-\d.]+) ([-\d.]+), survey='([^']+)'.*size=([\d.]+)deg", row["url"])
    if m:
        s = float(m.group(4))
        return {"shape": "box", "ra": float(m.group(1)), "dec": float(m.group(2)), "w": s, "h": s, "what": f"SkyView {m.group(3)} cutout"}
    m = re.search(r"within ([\d.]+) deg", q)
    if m and row["service"] == "irsa":
        fname = re.search(r"ztf_lc_(.+?)_\d+as", pid)
        a = anchors.get(fname.group(1).replace("_", " ")) if fname else None
        if a:
            return {"shape": "circle", "ra": a[0], "dec": a[1], "r": float(m.group(1)), "what": "ZTF light-curve cone"}
    m = re.search(r"([\d.]+)x([\d.]+) deg box around Sesame-resolved (.+?) \(", q)
    if m and m.group(3) in anchors:
        a = anchors[m.group(3)]
        return {"shape": "box", "ra": a[0], "dec": a[1], "w": float(m.group(1)), "h": float(m.group(2)), "what": "Legacy Surveys brick search box"}
    m = re.search(r"tractor_dr\d+_\w+?_(\d{4})([pm])(\d{3})$", pid)
    if m:  # Legacy Surveys brick names encode the brick centre; bricks are nominally 0.25 deg square
        dec = int(m.group(3)) / 10 * (1 if m.group(2) == "p" else -1)
        return {"shape": "box", "ra": int(m.group(1)) / 10, "dec": dec, "w": 0.25, "h": 0.25,
                "what": "Legacy Surveys Tractor brick (centre from brick name, nominal 0.25° square)"}
    m = re.search(r"Sesame-resolved (.+?); pixscale ([\d.]+) as; (?:size )?(\d+) px", q)
    if m and m.group(1) in anchors:
        a = anchors[m.group(1)]
        s = float(m.group(2)) * int(m.group(3)) / 3600
        return {"shape": "box", "ra": a[0], "dec": a[1], "w": s, "h": s, "what": "Legacy Surveys image cutout"}
    return None


def target_of(row: dict, names: list[str]) -> str | None:
    ex = json.loads(row["extra_json"] or "{}")
    blob = " ".join(str(ex.get(k, "")) for k in ("tag", "field", "field_name", "target")) + " " + row["product_id"] + " " + row["query"]
    for n in sorted(names, key=len, reverse=True):
        if re.search(r"(?<![\w-])" + re.escape(n) + r"(?![\w-])", blob) or n.replace(" ", "_") in row["product_id"]:
            return n
    return None


def sep_deg(a, b) -> float:
    ra1, d1, ra2, d2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    c = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(ra1 - ra2)
    return math.degrees(math.acos(max(-1, min(1, c))))


# ------------------------------------------------------------------ renditions
STAR_KEYS = ("st_teff", "st_rad", "st_mass", "sy_dist", "st_met", "st_logg", "st_age", "st_lum", "st_rotp", "st_vsin")


_ACCENT = {"ACUTE": "\u0301", "GRAVE": "\u0300", "UML": "\u0308", "TILDE": "\u0303", "CIRC": "\u0302", "CEDIL": "\u0327"}


def ref_label(refstr: str) -> str:
    """Archive reference keys ('L_OACUTE_PEZ_MORALES_ET_AL__2010') to readable text ('López Morales et al. 2010')."""
    import unicodedata

    def accent(m: re.Match) -> str:
        return unicodedata.normalize("NFC", m.group(1).lower() + _ACCENT[m.group(2)])

    # accented letters are glued to their word: L_OACUTE_PEZ -> Lópe z pieces joined without spaces
    t = re.sub(r"_?(?:AMP_)?([A-Z])(ACUTE|GRAVE|UML|TILDE|CIRC|CEDIL)_?", lambda m: "|" + accent(m) + "|", refstr)
    t = t.replace("|", "\u2063")  # invisible separator marks the glue points
    words = [w for w in re.split(r"_+", t) if w]
    out = []
    for w in words:
        parts = w.split("\u2063")
        word = "".join(parts)
        out.append(word if word.isdigit() else word[:1].upper() + word[1:].lower())
    text = " ".join(out)
    return re.sub(r"\bEt Al\b", "et al.", text)


def _ref(link: str | None) -> dict | None:
    m = re.search(r"refstr=(\S+) href=(\S+?)[ >]", link or "")
    return {"ref": ref_label(m.group(1)), "url": m.group(2)} if m else None


def spectra_by_planet() -> dict:
    """Published spectra (catalogue rows and data points) per planet, as fetched; nothing interpreted."""
    out: dict = {}
    f = DATA / "spectra_catalogue.csv"
    if f.exists():
        for r in csv.DictReader(f.open(encoding="utf-8")):
            out.setdefault(r["pl_name"], {"catalogue": [], "transmission": [], "emission": []})["catalogue"].append({
                "type": r["spec_type"], "authors": r["authors"], "n": int(fnum(r["num_datapoints"]) or 0),
                "instrument": r["instrument"], "facility": r["facility"], "wl": [fnum(r["minwavelng"]), fnum(r["maxwavelng"])],
                "bibcode": r["bibcode"] or None})
    f = DATA / "spectra_transmission.csv"
    if f.exists():
        for r in csv.DictReader(f.open(encoding="utf-8")):
            d, k = fnum(r["plntransdep"]), fnum(r["plnratror"])
            entry = out.setdefault(r["plntname"], {"catalogue": [], "transmission": [], "emission": []})
            if fnum(r["centralwavelng"]) is None:
                continue
            derived = False
            if d is None and k is not None and k < 0.5:   # depth (per cent) from the tabulated Rp/R*: (Rp/R*)^2
                d, derived = 100 * k * k, True
            if d is None:
                entry["skipped"] = entry.get("skipped", 0) + 1   # e.g. an Rp/R* column value that cannot be a ratio
                continue
            entry["transmission"].append({
                "wl": fnum(r["centralwavelng"]), "bw": fnum(r["bandwidth"]), "depth": d, "from_ratror": derived,
                "e1": None if derived else fnum(r["plntransdeperr1"]),
                "e2": None if derived else fnum(r["plntransdeperr2"]), "lim": int(fnum(r["plntransdeplim"]) or 0),
                "inst": r["instrument"], **(_ref(r["plntranreflink"]) or {"ref": None, "url": None})})
    f = DATA / "spectra_emission.csv"
    if f.exists():
        for r in csv.DictReader(f.open(encoding="utf-8")):
            if fnum(r["centralwavelng"]) is None:
                continue
            out.setdefault(r["plntname"], {"catalogue": [], "transmission": [], "emission": []})["emission"].append({
                "wl": fnum(r["centralwavelng"]), "bw": fnum(r["bandwidth"]), "depth": fnum(r["especlipdep"]),
                "e1": fnum(r["especlipdeperr1"]), "e2": fnum(r["especlipdeperr2"]), "lim": int(fnum(r["especlipdeplim"]) or 0),
                "tb": fnum(r["espbritemp"]), "tb_e1": fnum(r["espbritemperr1"]), "tb_e2": fnum(r["espbritemperr2"]),
                "tb_lim": int(fnum(r["espbritemplim"]) or 0), "inst": r["instrument"],
                **(_ref(r["plntreflink"]) or {"ref": None, "url": None})})
    return out


def characterise(pl: dict) -> list[dict]:
    """Derived descriptions with their rule and basis stated. 'derived' = arithmetic on archive values;
    'expected' = textbook physics for that regime, not an observation of this planet."""
    out = []
    R, rho, teq, P = pl.get("rade"), pl.get("dens"), pl.get("teq"), pl.get("P")
    if R is not None:
        if R < 1.6:
            cls, why = "rocky-size", "radius below ~1.6 R⊕, where most well-measured planets are rocky"
        elif R < 4:
            cls, why = "sub-Neptune", "radius 1.6–4 R⊕; composition degenerate (rock plus water and/or a gas envelope)"
        elif R < 8:
            cls, why = "Neptune-size", "radius 4–8 R⊕; a substantial hydrogen–helium envelope is needed"
        else:
            cls, why = "giant", "radius above 8 R⊕; a gas giant"
        if not pl.get("transits"):
            why += " (radius is an archive estimate for this non-transiting planet)"
        out.append({"key": "class", "label": "Size class", "value": cls, "basis": "derived", "rule": why})
    if rho is not None:
        out.append({"key": "density", "label": "Bulk density", "value": f"{rho:.2f} g cm⁻³", "basis": "derived",
                    "rule": "archive mass and radius; Earth 5.51, Jupiter 1.33, Saturn 0.69"})
    if teq is not None:
        if teq > 2200:
            reg = "ultra-hot: molecules such as H₂O partly dissociate on the dayside; strong day–night contrast"
        elif teq > 1300:
            reg = "hot: CO and H₂O expected to dominate the gas; alkali metals (Na, K) visible if skies are clear"
        elif teq > 600:
            reg = "warm: CH₄ becomes favoured as temperature falls; hazes likely"
        elif teq > 250:
            reg = "temperate: water could condense depending on pressure and albedo"
        else:
            reg = "cold"
        out.append({"key": "regime", "label": "Temperature regime", "value": reg, "basis": "expected",
                    "rule": f"from the archive equilibrium temperature {teq:.0f} K (itself calculated, assuming an albedo); equilibrium chemistry, not a detection"})
    if P is not None and P < 10:
        out.append({"key": "tides", "label": "Rotation", "value": "probably tidally locked (one face to the star)", "basis": "expected",
                    "rule": f"orbital period {P:.2f} d; close-in planets are expected to synchronise, not measured here"})
    return out


def planets_by_host() -> dict:
    out: dict = {}
    f = DATA / "planets_pscomppars.csv"
    if not f.exists():
        return out
    spec = spectra_by_planet()
    for r in csv.DictReader(f.open(encoding="utf-8")):
        ref = _ref(r["pl_orbper_reflink"])
        star = {k: fnum(r.get(k)) for k in STAR_KEYS} | {"spt": r["st_spectype"] or None, "metratio": r.get("st_metratio") or None}
        pl = {
            "name": r["pl_name"], "P": fnum(r["pl_orbper"]), "a": fnum(r["pl_orbsmax"]), "rade": fnum(r["pl_rade"]),
            "mass_e": fnum(r["pl_bmasse"]), "mass_prov": r.get("pl_bmassprov") or None, "e": fnum(r["pl_orbeccen"]),
            "teq": fnum(r["pl_eqt"]), "dens": fnum(r.get("pl_dens")), "insol": fnum(r.get("pl_insol")),
            "ratror": fnum(r.get("pl_ratror")), "b": fnum(r.get("pl_imppar")), "dur_h": fnum(r.get("pl_trandur")),
            "incl": fnum(r.get("pl_orbincl")),
            "year": r["disc_year"], "method": r["discoverymethod"], "transits": r.get("tran_flag") == "1",
            "ref": ref["ref"] if ref else None, "ref_url": ref["url"] if ref else None,
            "spectra": spec.get(r["pl_name"]),
        }
        pl["traits"] = characterise(pl)
        out.setdefault(r["hostname"], {"star": star, "planets": []})["planets"].append(pl)
    return out


FIELD_COLUMNS = ("ra", "dec", "g", "bp_rp")


def field_stars(name: str, *, central: bool = True) -> dict | None:
    path = DATA / f"field_{slug(name)}.csv"
    if not path.exists():
        return None
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream)
        header = next(reader, None)
        field = {key: [] for key in FIELD_COLUMNS}
        if central:
            field.update(teff=[], plx=[], pmra=[], pmdec=[])
        if header is None:
            return field
        ra, dec, g, color = (header.index(key) for key in FIELD_COLUMNS)
        if central:
            teff, plx, pmra, pmdec = map(header.index, ("teff_gspphot", "parallax", "pmra", "pmdec"))
        for row in reader:
            if not row:
                continue
            field["ra"].append(round(float(row[ra]), 6))
            field["dec"].append(round(float(row[dec]), 6))
            field["g"].append(round(float(row[g]), 2))
            field["bp_rp"].append(round(float(row[color]), 3) if row[color] else None)
            if central:
                field["teff"].append(round(float(row[teff])) if row[teff] else None)
                field["plx"].append(fnum(row[plx]))
                field["pmra"].append(fnum(row[pmra]))
                field["pmdec"].append(fnum(row[pmdec]))
    return field


def central_star(fs: dict, pos: tuple) -> dict | None:
    """Brightest Gaia source within 3 arcsec of the Sesame position after moving it from J2016.0 to J2000.0."""
    best = None
    for i in range(len(fs["ra"])):
        pmra, pmdec = fs["pmra"][i] or 0.0, fs["pmdec"][i] or 0.0
        dec0 = fs["dec"][i] - pmdec * 16.0 / 3.6e6
        ra0 = fs["ra"][i] - pmra * 16.0 / 3.6e6 / math.cos(math.radians(fs["dec"][i]))
        d = sep_deg(pos, (ra0, dec0)) * 3600
        if d < 3 and (best is None or fs["g"][i] < fs["g"][best[0]]):
            best = (i, d)
    if best is None:
        return None
    i, d = best
    return {"g": fs["g"][i], "bp_rp": fs["bp_rp"][i], "teff": fs["teff"][i], "plx": fs["plx"][i], "pmra": fs["pmra"][i],
            "pmdec": fs["pmdec"][i], "ra2016": fs["ra"][i], "dec2016": fs["dec"][i], "sep_j2000_arcsec": round(d, 2)}


def axes_svg(w, h, xlim, ylim, xlabel, ylabel, xticks, yticks, body, ml=58, mb=38, mt=10, mr=10, fmt_y="{:.3f}"):
    xlabel = html.escape(xlabel, quote=True)
    ylabel = html.escape(ylabel, quote=True)
    pw, ph = w - ml - mr, h - mt - mb
    X = lambda v: ml + (v - xlim[0]) / (xlim[1] - xlim[0]) * pw
    Y = lambda v: mt + (1 - (v - ylim[0]) / (ylim[1] - ylim[0])) * ph
    g = [f'<rect class="plot-frame" x="{ml}" y="{mt}" width="{pw}" height="{ph}"/>']
    for v in xticks:
        g.append(f'<line class="tickline" x1="{X(v):.1f}" x2="{X(v):.1f}" y1="{mt + ph}" y2="{mt + ph + 4}"/>'
                 f'<text class="tick" x="{X(v):.1f}" y="{mt + ph + 16}" text-anchor="middle">{v:g}</text>')
    for v in yticks:
        g.append(f'<line class="gridline" x1="{ml}" x2="{ml + pw}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/>'
                 f'<text class="tick" x="{ml - 6}" y="{Y(v) + 4:.1f}" text-anchor="end">{fmt_y.format(v)}</text>')
    g.append(f'<text class="axlab" x="{ml + pw / 2:.1f}" y="{h - 4}" text-anchor="middle">{xlabel}</text>')
    g.append(f'<text class="axlab" transform="translate(12 {mt + ph / 2:.1f}) rotate(-90)" text-anchor="middle">{ylabel}</text>')
    return g + [f'<svg x="{ml}" y="{mt}" width="{pw}" height="{ph}" overflow="hidden">' + body(X, Y, ml, mt) + "</svg>"]


def plot_svg(pd: dict) -> str:
    """Render one sky-record plot (numbers from cygnus.skyrecord.plot_data) as SVG, any target."""
    label = html.escape(pd["label"], quote=True)
    plot_type = pd["type"]
    if plot_type == "timeseries":
        bx, by = zip(*pd["bins"])
        t0, t1 = pd["t_range"]
        lo, hi = min(by), max(by)
        pad = (hi - lo) * 0.08 or 0.001

        def body(X, Y, ml, mt):
            return '<path class="pts" d="' + "".join(f"M{X(a) - ml:.1f} {Y(b) - mt:.1f}h0.01" for a, b in zip(bx, by)) + '"/>'

        w, h = 720, 230
        xlim = (t0 - 0.3, t1 + 0.3)
        step = 5 if t1 - t0 > 12 else 2
        xt = list(range(int(math.ceil(t0 / step) * step), int(t1) + 1, step))
        off = pd.get("time_offset_bjd")
        xl = f"{pd['time_col']} (BJD − {off:.0f}), days" if off else f"{pd['time_col']}, days"
        xunit = "BTJD"
    else:
        win = pd["window_hours"]
        raw, bins = pd["raw"], pd["bins"]
        fl = [b for _, b in raw]
        lo, hi = float(np.percentile(fl, 0.5)), float(np.percentile(fl, 99.5))
        pad = (hi - lo) * 0.1 or 0.001

        def body(X, Y, ml, mt):
            out = ""
            if pd.get("veto_phase"):
                v = pd["veto_phase"] * pd["period_days"] * 24
                out += f'<rect class="veto" x="{X(-v) - ml:.1f}" y="0" width="{X(v) - X(-v):.1f}" height="400"/>'
            out += '<path class="raw" d="' + "".join(f"M{X(a) - ml:.1f} {Y(b) - mt:.1f}h0.01" for a, b in raw) + '"/>'
            out += '<path class="pts pts-bin" d="' + "".join(f"M{X(a) - ml:.1f} {Y(b) - mt:.1f}h0.01" for a, b in bins) + '"/>'
            return out

        w, h = 440, 250
        xlim = (-win, win)
        xt = [v for v in range(-int(win), int(win) + 1) if v % 2 == 0]
        xl, xunit = "Hours from mid-transit (declared ephemeris)", "h"

    ylim = (lo - pad, hi + pad)
    yt = [round(v, 3) for v in np.linspace(lo, hi, 4)]
    ml, mt, mr, mb = 58, 10, 10, 38
    g = axes_svg(w, h, xlim, ylim, xl, "Relative flux", xt, yt, body, ml=ml, mt=mt, mr=mr, mb=mb)
    return (f'<svg class="plot" viewBox="0 0 {w} {h}" role="img" aria-label="{label}" '
            f'data-plot-type="{plot_type}" data-x0="{xlim[0]}" data-x1="{xlim[1]}" '
            f'data-y0="{ylim[0]}" data-y1="{ylim[1]}" data-ml="{ml}" data-mt="{mt}" '
            f'data-pw="{w - ml - mr}" data-ph="{h - mt - mb}" data-xunit="{xunit}">'
            + "".join(g) + "</svg>")


def record_for_site(r: dict) -> dict:
    keep = ("id", "title", "kind", "status", "outcome", "evidence", "date", "summary", "spec", "report", "search_log",
            "checks", "products", "_path")
    out = {k: r.get(k) for k in keep}
    out["plots"] = []
    for pd in r.get("plot_data", []):
        item = {"type": pd["type"], "label": pd["label"], "file": pd["file"], "n": pd["n"], "svg": plot_svg(pd)}
        if pd["type"] == "fold":
            item.update(period_days=pd["period_days"], t0_bjd=pd["t0_bjd"], veto_phase=pd.get("veto_phase"))
            if pd.get("depth"):
                item["depth"] = {**pd["depth"], "value": round(pd["depth"]["value"], 5)}
        out["plots"].append(item)
    return out


def deduplicate_records(by_target: dict[str, list[dict]]) -> tuple[list[dict], dict[str, list[int]]]:
    """Pool site-formatted records once so multi-target campaigns are not duplicated per target."""
    pool: list[dict] = []
    index_by_key: dict[tuple, int] = {}
    refs_by_target: dict[str, list[int]] = {}
    for target_name, recs in by_target.items():
        refs: list[int] = []
        for r in recs:
            key = (r.get("_path"), r.get("spec"), r.get("id"))
            idx = index_by_key.get(key)
            if idx is None:
                idx = len(pool)
                index_by_key[key] = idx
                pool.append(record_for_site(r))
            refs.append(idx)
        refs_by_target[target_name] = refs
    return pool, refs_by_target


# ------------------------------------------------------------------ build
def map_metadata(root: Path) -> tuple[dict, dict]:
    """Public active dossiers and newest dated tier audit, never a confidence rank."""
    featured, tiers = {}, {}
    for path in sorted((root / 'publish/collections').glob('*.json')):
        manifest = json.loads(path.read_text(encoding='utf-8'))
        if manifest.get('status') != 'published':
            continue
        for item in manifest.get('items', []):
            if item.get('kind') != 'candidate' or item.get('access', 'public') != 'public':
                continue
            source = (root / item['source']).resolve()
            if not source.is_relative_to((root / 'publish/candidates').resolve()):
                raise ValueError('candidate source outside publication directory')
            record = json.loads(source.read_text(encoding='utf-8'))
            name = record.get('provenance', {}).get('target', '').split(' (')[0].split(',')[0]
            if name:
                featured[slug(name)] = {'evidence': record.get('evidence_level'),
                                        'url': f"candidates/{record['candidate_id']}/"}
    for path in (root / 'docs/colab_runs').glob('*/TIER_MARKS.json'):
        audit = json.loads(path.read_text(encoding='utf-8'))
        if audit.get('schema') != 'cygnus.colab_tier_audit/1':
            continue
        order = audit['source_utc'], audit['run']
        for cid, row in audit['targets'].items():
            key = slug(cid)
            previous = tiers.get(key)
            if previous and order < (previous['source_utc'], previous['run']):
                continue
            tiers[key] = {'tier': row['tier'], 'run_at': row.get('run_at'),
                                'run': order[1], 'source_utc': order[0],
                                'blockers': row.get('blockers', [])}
    return featured, tiers


def map_group(target: dict, featured: dict, tiers: dict) -> str:
    """Exclusive browsing groups; only recorded tiers receive a T label."""
    if target['id'] in featured:
        return 'leads'
    tier = tiers.get(target['id'], {}).get('tier')
    if tier in ('T0', 'T1', 'T2'):
        return tier
    if target.get('system') or target.get('cat') in ('bench', 'field', 'tess'):
        return 'known'
    return 'tested' if target.get('status') == 'analysed' else 'other'


def write_changed(path: Path, data: bytes) -> None:
    if not path.is_file() or path.read_bytes() != data:
        path.write_bytes(data)


def build() -> None:
    (OUT / "data" / "fields").mkdir(parents=True, exist_ok=True)
    (OUT / "img").mkdir(exist_ok=True)
    prov = json.loads((DATA / "PROVENANCE.json").read_text(encoding="utf-8"))
    res = json.loads((PACK / "NAME_RESOLUTIONS.json").read_text(encoding="utf-8"))
    cfg = json.loads((PACK / "RUN_CONFIG.json").read_text(encoding="utf-8"))
    rows = list(csv.DictReader((PACK / "MASTER_MANIFEST.csv").open(encoding="utf-8")))
    anchors = {k: (v["ra_deg"], v["dec_deg"]) for k, v in res.items() if v.get("ok")}
    names = list(anchors)
    systems = planets_by_host()
    from fetch_sky_data import EXO_HOSTS

    targets = {n: {"name": n, "id": slug(n), "ra": anchors[n][0], "dec": anchors[n][1], "resolved": res[n]["resolved_utc"],
                   "frame": res[n]["frame"], "resolver": res[n]["resolver"],
                   "cat": "field" if n in cfg["field_names"] else "tess" if n in cfg["tess_target_names"]
                   else "bench" if n in cfg["bench_object_names"] else "other",
                   "patches": {}, "unshaped": [], "counts": {}} for n in names}
    unassigned = []
    for row in rows:
        fp = parse_footprint(row, anchors)
        t = target_of(row, names)
        if t is None and fp:  # attach by position when the row names no target
            near = min(names, key=lambda n: sep_deg(anchors[n], (fp["ra"], fp["dec"])))
            t = near if sep_deg(anchors[near], (fp["ra"], fp["dec"])) < max(0.1, fp.get("r", fp.get("w", 0))) else None
        if t is None:
            unassigned.append({"svc": row["service"], "id": row["product_id"], "state": row["state"]})
            continue
        T = targets[t]
        T["counts"][row["state"]] = T["counts"].get(row["state"], 0) + 1
        if fp is None:
            T["unshaped"].append({"svc": row["service"], "id": row["product_id"], "state": row["state"]})
            continue
        key = (row["service"], fp["shape"], round(fp["ra"], 5), round(fp["dec"], 5), round(fp.get("r", fp.get("w", 0)), 6), fp["what"])
        p = T["patches"].setdefault(key, {"svc": row["service"], **{k: (round(v, 7) if isinstance(v, float) else v) for k, v in fp.items()},
                                          "products": [], "states": {}})
        p["products"].append(row["product_id"])
        p["states"][row["state"]] = p["states"].get(row["state"], 0) + 1

    # analyses: every sky_record.json in the worktree (cygnus.skyrecord), no per-target code
    col = skyrecord.collect(WT)
    for n, pos in col["extra_positions"].items():
        targets[n] = {"name": n, "id": slug(n), "ra": pos["ra_deg"], "dec": pos["dec_deg"], "resolved": None,
                      "frame": f"{pos['frame']} ({pos['epoch']})", "resolver": pos["position_source"], "cat": "analysis",
                      "patches": {}, "unshaped": [], "counts": {}}
        anchors[n] = (pos["ra_deg"], pos["dec_deg"])
    featured, tiers = map_metadata(WT)
    records_pool, refs_by_target = deduplicate_records(col["by_target"])
    encode = json.JSONEncoder(ensure_ascii=False, separators=(",", ":")).encode
    out_targets = []
    for n, T in targets.items():
        T["patches"] = sorted(T["patches"].values(), key=lambda p: -(p.get("r") or p.get("w") or 0))
        find_central = T["cat"] in ("tess", "bench") and not re.match(r"(NGC|M)\s?\d", n)
        fs = field_stars(n, central=find_central)
        if fs:
            fn = f"data/fields/{T['id']}.json"
            write_changed(OUT / fn, encode({k: fs[k] for k in FIELD_COLUMNS}).encode())
            fp_ = prov.get(f"field_{T['id']}.csv", {})
            T["field"] = {"file": fn, "n": len(fs["ra"]), "radius": fp_.get("radius_deg"), "gmax": fp_.get("g_max"),
                          "query": fp_.get("query"), "retrieved": fp_.get("retrieved_utc")}
            if find_central:
                T["central"] = central_star(fs, anchors[n])
        img = DATA / "fields" / f"{T['id']}.jpg"
        if img.exists():
            write_changed(OUT / "img" / img.name, img.read_bytes())
            ip = prov.get(f"fields/{img.name}", {})
            T["image"] = {"file": f"img/{img.name}", "fov": ip.get("fov_deg"), "source": ip.get("source"), "terms": ip.get("terms"),
                          "retrieved": ip.get("retrieved_utc")}
        host = EXO_HOSTS.get(n)
        if host and host in systems:
            T["system"] = {"host": host, **systems[host]}
        elif host:
            T["system_note"] = f"The NASA Exoplanet Archive pscomppars query returned zero planets for host name “{host}” on the fetch date."
        recs = col["by_target"].get(n, [])
        if recs:
            T["record_refs"] = refs_by_target[n]
        st = T["counts"]
        done = any(r["status"] == "completed" for r in recs)
        T["status"] = "analysed" if done else "planned" if recs else ("retrieved" if st.get("drive_only") else ("failed" if st else "resolved"))
        T['map_group'] = map_group(T, featured, tiers)
        if T['id'] in featured:
            T['dossier'] = featured[T['id']]
        if T['id'] in tiers:
            T['tier_audit'] = tiers[T['id']]
        out_targets.append(T)

    stars, consts, const_lines = load_bsc()
    sky = {
        "generated_from": ["docs/tier1_pack/NAME_RESOLUTIONS.json", "docs/tier1_pack/MASTER_MANIFEST.csv",
                           "docs/tier1_pack/RUN_CONFIG.json", "design-system/mockups/data/PROVENANCE.json",
                           "design-system/mockups/data/bsc5.csv", "publish/collections/*.json", "docs/colab_runs/*/TIER_MARKS.json"],
        "provenance": {k: {kk: vv for kk, vv in v.items() if kk in ("source", "retrieved_utc", "rows", "terms", "note", "query", "endpoint")}
                       for k, v in prov.items() if not k.startswith(("field_", "fields/", "FAILED"))},
        "manifest_rows": len(rows), "unassigned": unassigned,
        "campaigns": [record_for_site(r) for r in col["records"] if not r["targets"]] ,
        "records": records_pool,
        "record_count": len(col["records"]),
        "services": SVC, "stars": stars, "consts": consts, "const_lines": const_lines, "mw": load_density(), "targets": out_targets,
    }
    write_changed(OUT / "data/sky.json", encode(sky).encode())
    theme = WT / "src/cygnus/publish/static/sky-theme.css"
    write_changed(OUT / theme.name, theme.read_bytes())
    np_ = sum(len(t["patches"]) for t in out_targets)
    print(f"targets {len(out_targets)}, patches {np_}, unshaped {sum(len(t['unshaped']) for t in out_targets)}, "
          f"unassigned {len(unassigned)}, stars {len(stars)}, mw cells {len(sky['mw'])}")


if __name__ == "__main__":
    build()
