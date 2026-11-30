"""Earth-observation service status and access requirements (DATA_SOURCES.md section 2)."""

from __future__ import annotations

from .base import AdapterUnavailable, ProductRef, Target, register
from .solar_system import _ContextAdapter, _StatusAdapter

EO_CAPABILITIES = ("earth_observation", "context")


@register
class EarthdataAdapter(_StatusAdapter):
    name = "earthdata"
    description = "NASA Earthdata (MODIS, VIIRS, GPM, Landsat, ICESat-2, HLS); download needs Earthdata login"
    capabilities = EO_CAPABILITIES
    status_url = "https://www.earthdata.nasa.gov/"
    status_label = "Earthdata"
    status_product = "earthdata_status.txt"
    status_text = "Earthdata reachable"
    status_description = "Earthdata reachable; cursored product search needs search.earthdata.nasa.gov"


@register
class CopernicusAdapter(_StatusAdapter):
    name = "copernicus"
    description = "Copernicus Data Space Ecosystem (Sentinel-1/2/3/5P; anonymous browse, account for download)"
    capabilities = EO_CAPABILITIES
    status_url = "https://dataspace.copernicus.eu/"
    status_label = "CDSE"
    status_product = "cdse_status.txt"
    status_text = "CDSE reachable"
    status_description = "CDSE reachable; STAC/openEO search needs a free account"


class _InteractiveEarthAdapter(_ContextAdapter):
    formats = ("text",)
    capabilities = EO_CAPABILITIES
    verified = "[K]"

    def discover(self, target: Target, *, limit: int = 1, **opts) -> list[ProductRef]:
        raise AdapterUnavailable(self.discovery_error)


@register
class AsfAdapter(_InteractiveEarthAdapter):
    name = "asf"
    description = "Alaska Satellite Facility DAAC (Sentinel-1, ALOS, RCM, SMAP); free Earthdata login"
    discovery_error = "ASF Vertex search uses an authenticated session; not wired for anonymous discovery"


@register
class UsgsAdapter(_InteractiveEarthAdapter):
    name = "usgs"
    description = "USGS EarthExplorer (full Landsat history); free USGS account"
    discovery_error = "USGS EarthExplorer needs an account session; not wired for anonymous discovery"


@register
class FirmsAdapter(_InteractiveEarthAdapter):
    name = "firms"
    description = "NASA FIRMS active-fire detections (browse anonymous, download needs Earthdata login)"
    discovery_error = "FIRMS download requires an Earthdata login; browsing is interactive only"


@register
class WorldviewAdapter(_InteractiveEarthAdapter):
    name = "worldview"
    description = "NASA Worldview / GIBS near-real-time imagery (anonymous browsing)"
    discovery_error = "Worldview is a browser viewer; use GIBS WMTS for programmatic tiles"
