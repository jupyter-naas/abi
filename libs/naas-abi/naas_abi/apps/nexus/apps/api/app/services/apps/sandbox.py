"""How the API serves a module's app page: sandboxed, its grant its only credential.

Shared by ``/app-module/`` (an engine module's app, ``module_app_routes.py``) and
``/app-remote/`` (a remote module's, ``remote/http_routes.py``). The page runs in
an opaque origin: it reaches no storage or cookie of the API or of Nexus, and the
API takes nothing from it but the grant in its URL.
"""

from __future__ import annotations

from starlette.requests import HTTPConnection

# No allow-same-origin (the page would run with the origin's authority) and no
# allow-popups-to-escape-sandbox (a popup it opens stays sandboxed).
SANDBOX = "sandbox allow-scripts allow-forms allow-popups allow-downloads"
SECURITY_HEADERS = {
    "Content-Security-Policy": SANDBOX,
    # The page's URL holds the grant: no Referer carries it anywhere.
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    # From the opaque origin, the app's fetch() calls are cross-origin. They
    # carry no credential but the grant in their URL, and may read every
    # header the browser gets.
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Expose-Headers": "*",
}


def reinterpreted(path: str) -> bool:
    """Browsers read "%2e" as "." and "\\" as "/" when they resolve a path:
    a dot segment a prefix check cannot see. Such paths are refused."""
    lowered = path.lower()
    return "%2e" in lowered or "%5c" in lowered or "\\" in path


def planted_link(request: HTTPConnection, token: str | None) -> bool:
    """Whether ``token`` came in the query of a request from another site: a
    crafted link, carrying someone else's grant, would sign its victim into
    their app (#904 Gn4). Nexus opens an app with a grant URL it made itself; a
    link typed in the address bar (``none``) or sent by a script (no header) is
    the user's own.

    The query decides, whatever else carries the same value: the web host's
    ``/app-html/`` proxy copies ``?token=`` into ``Authorization`` and forwards
    both, with ``Sec-Fetch-Site``. A bearer alone, which only a script sets, is
    not a planted link."""
    if not token or request.query_params.get("token") != token:
        return False
    return request.headers.get("sec-fetch-site", "").strip().lower() == "cross-site"
