"""Transport rules of a deployed Nexus: HSTS and the origins CORS trusts.

A Nexus is *deployed* when its web app is served over https from a host that
is not this machine, or when ``environment`` is ``production`` (the deploy
templates set ``ENVIRONMENT=production``). A deployed Nexus:

* sends ``Strict-Transport-Security``, except to a loopback frontend (a local
  stack's ``nexus.localhost``, whose certificate the browser may not trust:
  HSTS would forbid clicking through);
* trusts ``https://`` origins only, for credentialed CORS and for framing;
* never accepts any ``http(s)://localhost:*`` origin. That rule is for
  `abi dev` only: ``environment`` development and a plain-HTTP frontend, whose
  port changes from one run to the next.
"""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Iterable
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

LOCALHOST_ORIGIN_REGEX = r"https?://(localhost|127\.0\.0\.1)(:\d+)?"


def is_loopback_host(host: str) -> bool:
    """``localhost``, a ``*.localhost`` name or a loopback address."""
    name = (host or "").strip().strip("[]").rstrip(".").lower()
    if not name:
        return False
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def _frontend(frontend_url: str | None) -> tuple[str, str]:
    parts = urlsplit(str(frontend_url or ""))
    return parts.scheme.lower(), parts.hostname or ""


def is_production(environment: str | None) -> bool:
    """``environment`` names production, whatever its case and spaces."""
    return (environment or "").strip().lower() == "production"


def is_development(environment: str | None) -> bool:
    """``environment`` names development, whatever its case and spaces."""
    return (environment or "").strip().lower() == "development"


def serves_https(frontend_url: str | None) -> bool:
    """The web app is served over https from a host that is not this machine."""
    scheme, host = _frontend(frontend_url)
    return scheme == "https" and not is_loopback_host(host)


def is_deployed(environment: str | None, frontend_url: str | None) -> bool:
    return is_production(environment) or serves_https(frontend_url)


def sends_hsts(environment: str | None, frontend_url: str | None) -> bool:
    """HSTS for a deployed Nexus, never for a loopback frontend."""
    _, host = _frontend(frontend_url)
    return is_deployed(environment, frontend_url) and not is_loopback_host(host)


def allows_any_localhost_origin(environment: str | None, frontend_url: str | None) -> bool:
    """`abi dev`: development, its web app on plain HTTP."""
    scheme, _ = _frontend(frontend_url)
    return (
        is_development(environment)
        and scheme != "https"
        and not is_deployed(environment, frontend_url)
    )


def trusted_cors_origins(
    origins: Iterable[str], environment: str | None, frontend_url: str | None
) -> list[str]:
    """The configured origins a credentialed request may come from: a
    deployed Nexus keeps the ``https://`` ones only."""
    origins = [str(origin) for origin in origins]
    if not is_deployed(environment, frontend_url):
        return origins
    kept = [origin for origin in origins if origin.lower().startswith("https://")]
    dropped = [origin for origin in origins if origin not in kept]
    if dropped:
        logger.warning("CORS: a deployed Nexus trusts https origins only; ignoring %s", dropped)
    return kept
