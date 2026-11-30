"""Status probes for services where users can request new observations."""

from .base import register
from .solar_system import _StatusAdapter


@register
class MicroObservatoryAdapter(_StatusAdapter):
    name = "microobservatory"
    description = "CfA MicroObservatory / Observing With NASA (free, fixed target list, no account)"
    capabilities = ("observing",)
    status_url = "https://mo-www.cfa.harvard.edu/cgi-bin/OWN/Own.pl"
    status_label = "MicroObservatory control endpoint"
    status_product = "microobservatory_control.txt"
    status_text = "MicroObservatory reachable"
    status_description = "MicroObservatory control endpoint reachable; image arrives next day"
    fetch_error = "MicroObservatory returns a next-day image after a manual request; nothing to fetch yet"


@register
class SkynetAdapter(_StatusAdapter):
    name = "skynet"
    description = "Skynet Robotic Telescope Network (free sign-up; custom RA/Dec, filters, queue)"
    capabilities = ("observing",)
    status_url = "https://skynet.unc.edu/"
    status_label = "Skynet"
    status_product = "skynet_status.txt"
    status_text = "Skynet reachable (login required to observe)"
    status_description = "Skynet reachable; requires a free account to submit a queue request"
    fetch_error = "Skynet is a request queue; observations must be submitted with an account"
