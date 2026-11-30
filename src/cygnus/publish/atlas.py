"""Build inline atlas plates from recorded equatorial coordinates."""

from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from html import escape
from pathlib import Path

from .. import skyrecord

_ALL_SKY = (380, 189, 346, 166)
_LOCATOR = (160, 87.5, 149, 77)
_GALACTIC_POLE_RA, _GALACTIC_POLE_DEC, _GALACTIC_NCP_LON = map(math.radians, (192.85948, 27.12825, 122.93192))
_ICRS = re.compile(r"ICRS\b", re.IGNORECASE)
_NUMBER = r"[+\-−]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+\-]?\d+)?"
_POSITION = re.compile(
    rf"\s*RA\s+({_NUMBER})\s+deg\s*,\s*Dec\s+({_NUMBER})\s+deg\s*(?:\((.+)\))?\s*",
    re.IGNORECASE,
)


def slug(name: str) -> str:
    return re.sub(r"-+", "-", "".join(c.lower() if c.isalnum() else "-" for c in name)).strip("-")


def format_hms(ra_deg: float) -> str:
    tenths = round(ra_deg * 2400) % (24 * 36000)
    hours, rest = divmod(tenths, 36000)
    minutes, seconds = divmod(rest, 600)
    return f"{hours:02d}ʰ{minutes:02d}ᵐ{seconds / 10:04.1f}ˢ"


def format_dms(dec_deg: float) -> str:
    degrees, rest = divmod(round(abs(dec_deg) * 36000), 36000)
    minutes, seconds = divmod(rest, 600)
    sign = "−" if math.copysign(1, dec_deg) < 0 else "+"
    return f"{sign}{degrees:02d}°{minutes:02d}′{seconds / 10:04.1f}″"


def _longitude(ra_deg: float) -> float:
    return -((ra_deg + 180) % 360 - 180)


def _hammer(lon_deg: float, dec_deg: float, cx: float, cy: float, rx: float, ry: float) -> tuple[float, float]:
    lon, lat = math.radians(lon_deg), math.radians(dec_deg)
    denom = math.sqrt(1 + math.cos(lat) * math.cos(lon / 2))
    return cx + rx * math.cos(lat) * math.sin(lon / 2) / denom, cy - ry * math.sin(lat) / denom


def hammer_project(ra_deg: float, dec_deg: float, cx: float, cy: float, rx: float, ry: float) -> tuple[float, float]:
    """Project right ascension east to the left, with RA 0h at the center."""
    return _hammer(_longitude(ra_deg), dec_deg, cx, cy, rx, ry)


def galactic_plane_points(n: int = 120) -> list[tuple[float, float]]:
    """Sample the galactic equator in ICRS, starting at galactic longitude zero."""
    alpha, delta = _GALACTIC_POLE_RA, _GALACTIC_POLE_DEC
    sin_alpha, cos_alpha = math.sin(alpha), math.cos(alpha)
    sin_delta, cos_delta = math.sin(delta), math.cos(delta)
    # The first basis vector points toward the projection of the NCP on the plane.
    points = []
    for i in range(n):
        angle = math.tau * i / n - _GALACTIC_NCP_LON
        cos_angle, sin_angle = math.cos(angle), math.sin(angle)
        x = -sin_delta * cos_alpha * cos_angle + sin_alpha * sin_angle
        y = -sin_delta * sin_alpha * cos_angle - cos_alpha * sin_angle
        z = cos_delta * cos_angle
        points.append((math.degrees(math.atan2(y, x)) % 360, math.degrees(math.asin(z))))
    return points


def parse_position_text(text: str | None) -> tuple[float, float, str] | None:
    match = _POSITION.fullmatch(text or "")
    if not match:
        return None
    ra, dec = (float(value.replace("−", "-")) for value in match.group(1, 2))
    if 0 <= ra < 360 and -90 <= dec <= 90:
        return ra, dec, (match[3] or "").strip()
    return None


def extract_target_name(raw: str | None) -> str:
    return re.split(r"\s+\(|,", raw or "", maxsplit=1)[0].strip()


def collect_sky_index(worktree: Path, active_lead_slugs: set[str]) -> tuple[dict[str, dict], dict[str, str | None]]:
    """Collect ICRS positions and identify records that refer to a single target."""
    index: dict[str, dict] = {}
    path = worktree / "docs/tier1_pack/NAME_RESOLUTIONS.json"
    resolutions = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    positions = {name: (pos["ra_deg"], pos["dec_deg"]) for name, pos in resolutions.items() if pos.get("ok")}
    for name, (ra, dec) in positions.items():
        frame = resolutions[name].get("frame") or ""
        if _ICRS.match(frame):
            target = slug(name)
            index[target] = dict(name=name, slug=target, ra=ra, dec=dec, frame=frame, kind="known")

    records = skyrecord.load_records(worktree)
    problems = [problem for record in records for problem in skyrecord.validate(record, worktree, positions)]
    if problems:
        raise ValueError("invalid sky records:\n" + "\n".join(problems))
    extra = {t["name"]: t for r in records for t in r["targets"] if t["name"] not in positions and "ra_deg" in t}
    for name, pos in extra.items():
        if _ICRS.match(pos["frame"]):
            target = slug(name)
            index.setdefault(target, dict(name=name, slug=target, ra=pos["ra_deg"], dec=pos["dec_deg"],
                                          frame=f"{pos['frame']} ({pos['epoch']})", kind="survey"))

    campaign_targets: dict[str, str | None] = {}
    for record in records:
        record_id, targets = record["id"], record["targets"]
        target = slug(targets[0]["name"]) if len(targets) == 1 else None
        # An ambiguous ID must suppress the campaign-name fallback.
        campaign_targets[record_id] = target if target in index and campaign_targets.get(record_id, target) == target else None

    for target in active_lead_slugs & index.keys():
        index[target]["kind"] = "lead"
    return index, campaign_targets


def _path(points: list[tuple[float, float]], cls: str) -> str:
    coords = " L".join(f"{x:.2f} {y:.2f}" for x, y in points)
    return f'<path class="{cls}" d="M{coords}"/>'


def _galactic_segments(bounds: tuple[float, float, float, float]) -> list[list[tuple[float, float]]]:
    points = galactic_plane_points()
    ra, dec = points[0]
    previous_lon = _longitude(ra)
    segments = [[_hammer(previous_lon, dec, *bounds)]]
    # At RA 180°, the galactic pole's dot product with the equatorial unit vector is zero.
    seam_dec = math.degrees(math.atan(math.cos(_GALACTIC_POLE_RA) / math.tan(_GALACTIC_POLE_DEC)))
    for ra, dec in points[1:] + points[:1]:
        lon = _longitude(ra)
        if abs(lon - previous_lon) > 180:
            edge = math.copysign(180, previous_lon)
            segments[-1].append(_hammer(edge, seam_dec, *bounds))
            segments.append([_hammer(-edge, seam_dec, *bounds)])
        segments[-1].append(_hammer(lon, dec, *bounds))
        previous_lon = lon
    return segments


@lru_cache(maxsize=2)
def _base_plate(bounds: tuple[float, float, float, float]) -> tuple[str, ...]:
    cx, cy, rx, ry = bounds
    parts = [f'<ellipse class="atlas-frame" cx="{cx}" cy="{cy}" rx="{rx}" ry="{ry}"/>']
    for lon in range(-135, 136, 45):
        parts.append(_path([_hammer(lon, dec, *bounds) for dec in range(-90, 91, 5)], "atlas-grid"))
    for dec in range(-60, 61, 30):
        parts.append(_path([_hammer(lon, dec, *bounds) for lon in range(-180, 181, 5)], "atlas-grid"))
    for segment in _galactic_segments(bounds):
        coords = " ".join(f"{x:.2f},{y:.2f}" for x, y in segment)
        parts.append(f'<polyline class="atlas-galactic" points="{coords}"/>')
    return tuple(parts)


def _circle(x: float, y: float, radius: float, cls: str) -> str:
    return f'<circle class="{cls}" cx="{x:.2f}" cy="{y:.2f}" r="{radius}"/>'


def _lead_label(name: str, x: float, y: float, used: list[tuple[float, float, float, float]]) -> str:
    # Reserve space for monospaced text and try nearby rows on both sides of the marker.
    width, height = len(name) * 8 + 4, 15
    for offset in (0, -17, 17, -34, 34, -51, 51):
        top = min(max(8, y - 9 + offset), 382 - height)
        for left in (x + 9, x - width - 9):
            if left < 8 or left + width > 752:
                continue
            right, bottom = left + width, top + height
            if any(left < r and l < right and top < b and t < bottom for l, t, r, b in used):
                continue
            used.append((left, top, right, bottom))
            return f'<text class="atlas-pt-label" x="{left:.2f}" y="{top + 11:.2f}">{escape(name, quote=True)}</text>'
    return ""


def render_all_sky_plate(sky_index: dict[str, dict]) -> dict | None:
    if not sky_index:
        return None
    parts = ['<svg class="atlas-plate atlas-plate--allsky" viewBox="0 0 760 390" role="img" '
             'aria-label="Recorded ICRS positions on a Hammer–Aitoff all-sky map">']
    parts.extend(_base_plate(_ALL_SKY))
    used: list[tuple[float, float, float, float]] = []
    for ra, label in ((0, "0ʰ"), (90, "6ʰ"), (270, "18ʰ")):
        x, _ = hammer_project(ra, 0, *_ALL_SKY)
        parts.append(f'<text class="atlas-label" x="{x - 6:.2f}" y="377">{label}</text>')
        used.append((x - 15, 365, x + 15, 381))
    for dec, label in ((60, "+60°"), (0, "0°"), (-60, "−60°")):
        x, y = _hammer(180, dec, *_ALL_SKY)
        parts.append(f'<text class="atlas-label" x="{x + 7:.2f}" y="{y + 4:.2f}">{label}</text>')
        used.append((x + 7, y - 8, x + 36, y + 7))

    leads, known = [], []
    for position in sky_index.values():
        x, y = hammer_project(position["ra"], position["dec"], *_ALL_SKY)
        if position["kind"] == "lead":
            leads.append((position["name"], x, y))
            used.append((x - 6, y - 6, x + 6, y + 6))
        elif position["kind"] == "known":
            known.append(_circle(x, y, 2.8, "atlas-pt-known"))
        else:
            parts.append(_circle(x, y, 1.4, "atlas-pt-survey"))
    parts.extend(known)
    for name, x, y in sorted(leads):
        parts.extend((_circle(x, y, 5.5, "atlas-reticle"), _circle(x, y, 2.2, "atlas-pt-lead")))
        parts.append(_lead_label(name, x, y, used))
    parts.append("</svg>")
    return {"svg": "\n".join(parts), "total": len(sky_index), "lead_count": len(leads), "known_count": len(known)}


def render_locator_plate(
    name: str, ra_deg: float, dec_deg: float, *, frame: str = "ICRS", is_lead: bool = False,
) -> str:
    label = escape(f"Sky position of {name} ({frame})", quote=True)
    parts = ['<svg class="atlas-plate atlas-plate--locator" viewBox="0 0 320 175" role="img" '
             f'aria-label="{label}">']
    parts.extend(_base_plate(_LOCATOR))
    lon = _longitude(ra_deg)
    meridian = sorted([*range(-90, 91, 5), dec_deg])
    parallel = sorted([*range(-180, 181, 5), lon])
    parts.append(_path([_hammer(lon, dec, *_LOCATOR) for dec in meridian], "atlas-crosshair"))
    parts.append(_path([_hammer(l, dec_deg, *_LOCATOR) for l in parallel], "atlas-crosshair"))
    x, y = hammer_project(ra_deg, dec_deg, *_LOCATOR)
    cls = "atlas-reticle atlas-pt-lead" if is_lead else "atlas-reticle"
    parts.extend((_circle(x, y, 5.5, cls), _circle(x, y, 2.2, cls), "</svg>"))
    return "\n".join(parts)
