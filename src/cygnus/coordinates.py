"""Small coordinate calculations shared by archive and vetting code."""

import math


def sep_arcsec(ra1, dec1, ra2, dec2) -> float:
    """Great-circle separation in arcseconds for degree inputs."""
    r1, d1, r2, d2 = map(math.radians, (ra1, dec1, ra2, dec2))
    cosine = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(r1 - r2)
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine)))) * 3600
