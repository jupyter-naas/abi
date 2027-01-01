"""Which routes of the work API `master_api` may call: any the web app uses, except the Master's own (its approvals),
the login, the owner's Approve and Decline of what coordinators ask for, so the Master can never approve its own
requests, nor settle a coordinator's, and the users' (logging in, accounts, the users page), so no session, passkey or
link ever passes through it."""

import posixpath
from urllib.parse import unquote

from naas_abi_core.services.work.master.domain.models import InvalidRequest

METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
NEVER = (
    "/api/work/master",
    "/api/work/coordinators/requests",
    "/api/master",
    "/api/coordinators/requests",
    "/api/auth",
    "/api/account",
    "/api/users",
    "/api/iam",
)


def check_route(method: str, path: str) -> tuple[str, str]:
    """The method in capitals and the path, as the API will route them. Raises InvalidRequest."""
    method = method.upper()
    if method not in METHODS:
        raise InvalidRequest(f"`master_api` takes {', '.join(METHODS)}, not {method}.")
    route, _, _ = path.partition("?")
    decoded = unquote(route)
    if any(not char.isprintable() for char in path + decoded):
        # `move%0A` would be read as another route by the gate that asks the person, and as `move` by a looser match.
        # A line break in the query would read as the start of a body to the person who approves the call.
        raise InvalidRequest(
            "A path of the work service's API holds no control character."
        )
    if "#" in path or "#" in decoded:
        # A client drops a fragment before it sends the request: `/api/users#` would reach `/api/users`.
        raise InvalidRequest(
            f"{path} holds a `#`: a path of the work service's API never does."
        )
    if (
        not decoded.startswith("/api/")
        or "\\" in decoded
        or posixpath.normpath(decoded) != decoded.rstrip("/")
        or "//" in decoded
    ):
        lowered = posixpath.normpath(decoded).lower()
        if _never(lowered):
            raise _refused()
        raise InvalidRequest(
            f"{path} isn't a path of the work service's API: write it in full, like /api/work/tasks/44."
        )
    lowered = decoded.lower().rstrip("/")
    if _never(lowered):
        raise _refused()
    if lowered.endswith("/stream"):
        raise InvalidRequest(
            f"{route} is a live stream, which never ends: read the snapshot it streams instead."
        )
    return method, path


def route_of(path: str) -> str:
    """The route a path reaches, as the rules on its tasks read it: without its query, decoded, normalised, in small
    letters and with no `/` at its end. `/api/work/%74asks/0044/` reaches `/api/work/tasks/0044`."""
    route, _, _ = path.partition("?")
    return posixpath.normpath(unquote(route)).lower().rstrip("/")


def _never(lowered: str) -> bool:
    return any(lowered == never or lowered.startswith(never + "/") for never in NEVER)


def _refused() -> InvalidRequest:
    return InvalidRequest(
        "The Master never calls the Master's own routes, the login routes, the coordinators' requests or the users': "
        "people approve its requests and coordinators', and manage users, in the web app."
    )
