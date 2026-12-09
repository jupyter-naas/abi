"""The web origins the API takes requests from (CORS), in one place.

The CORS middleware (``main.py``) allows them for HTTP. A WebSocket route that
signs in with the session cookie checks a handshake's ``Origin`` against the
same list (``origin_allowed``): a browser sends the cookie with a handshake
that a page of another site starts, and CORS does not apply to WebSockets.

The list is ``app.state.abi_cors_origins`` (the engine's API configuration and
``ABI_CORS_EXTRA_ORIGINS``), else the web app's ``frontend_url``. In local
development the web dev server can bind any free port, so any ``localhost``
origin is allowed too (``LOCAL_ORIGIN_REGEX``); never outside local or
development.
"""

from __future__ import annotations

import re
from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.config import settings

LOCAL_ORIGIN_REGEX = r"https?://(localhost|127\.0\.0\.1)(:\d+)?"
_LOCAL_ORIGIN = re.compile(LOCAL_ORIGIN_REGEX)


def local_origins_allowed() -> bool:
    """Whether any ``localhost`` origin is allowed (local and development only)."""
    return settings.nexus_env == "local" or settings.environment == "development"


def cors_origins(app: Any) -> list[str]:
    """The configured origins: the app's, else the web app's URL."""
    configured = getattr(getattr(app, "state", None), "abi_cors_origins", None)
    return list(configured) if configured is not None else [settings.frontend_url]


def _normal(origin: str) -> str:
    return origin.strip().rstrip("/").lower()


def origin_allowed(app: Any, origin: str | None) -> bool:
    """Whether ``origin`` (a request's ``Origin`` header) is one the API allows.
    No ``Origin`` is no browser page of the web app: refused."""
    if not origin or origin.strip().lower() == "null":
        return False
    wanted = _normal(origin)
    if any(wanted == _normal(allowed) for allowed in cors_origins(app) if allowed):
        return True
    return local_origins_allowed() and _LOCAL_ORIGIN.fullmatch(wanted) is not None
