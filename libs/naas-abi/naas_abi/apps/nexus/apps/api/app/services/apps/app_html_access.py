"""Links for time-limited ``/app-html/`` access: IAM grants (``links.py``).

The link is a grant of the user who made it, for the audience
``abi:delegated:app``, bound to the path it opens (``resource``: a prefix below
``/app-html/``) and narrowed to nothing at the kernel: it opens pages, it does
not act as the user. Eight hours at most, revocable, and never a session.
"""

from __future__ import annotations

from datetime import datetime

from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.services.apps import links
from naas_abi.apps.nexus.apps.api.app.services.view_as.port import LinkView
from naas_abi_core.apps.api.abi_api_key_auth import (
    register_app_html_token_validator,
    routed_path,
)
from naas_abi_core.engine.nats_auth import APP_AUDIENCE, GRANT_KEY_PREFIX
from starlette.requests import Request


def validate_app_html_jwt(token: str, request: Request) -> bool:
    """Accept a link (an ``abi:delegated:app`` grant) that opens the requested
    path. Name kept: it validates what a request to ``/app-html/`` presents. A
    session is no credential here: the page's own link is, which the web app
    makes for the signed-in user."""
    if not token.startswith(GRANT_KEY_PREFIX):
        return False
    link = links.open_link(token, APP_AUDIENCE)
    if link is None or not link.resource.startswith(links.APP_HTML_ROOT):
        return False
    path = routed_path(request)
    if not path.startswith(link.resource):
        return False
    if link.resource == links.APP_HTML_ROOT:
        return True
    # A lock is an app's folder: the file asked for must be that app's, not one
    # of a module whose path continues it (``a.b`` app ``c`` vs module ``a.b.c``).
    from naas_abi.apps.nexus.apps.api.app.services.apps.adapters.primary.apps__primary_adapter__FastAPI import (  # noqa: E501
        app_html_root_of,
    )

    owner = app_html_root_of(path)
    return owner is None or owner == link.resource


def mint_app_html_access_token(
    *,
    user_id: str,
    expires_minutes: int | None = None,
    path_prefix: str | None = None,
    not_after: datetime | None = None,
    view: LinkView | None = None,
) -> tuple[str, int]:
    """Return ``(grant, expires_in_seconds)`` for ``/app-html/`` access: a link
    for ``user_id`` that opens ``path_prefix`` (default: every app), at most
    eight hours, and no longer than ``not_after`` (the link it is made from;
    ``view``: the view that made that one)."""
    minutes = expires_minutes or settings.app_html_access_token_expire_minutes
    resource = links.APP_HTML_ROOT
    if path_prefix:
        resource = path_prefix.strip()
        if not resource.startswith(links.APP_HTML_ROOT):
            raise ValueError("path_prefix must start with /app-html/")
    return links.mint_link(
        user_id=user_id,
        audience=APP_AUDIENCE,
        resource=resource,
        scope=(),
        minutes=minutes,
        not_after=not_after,
        description=f"app-html link: {resource}"[:200],
        view=view,
    )


def validate_app_api_grant(token: str, request: Request) -> bool:
    """Accept a bundled app's grant, sent as a bearer, on the API paths its app
    declares (``api_paths``) and the methods it may use there
    (``credentials.accepts``): the engine's guard of module routes
    (``module_routes``) asks this too, so a guarded module route answers the
    app's page as a route that checks its caller does. Never from the query: a
    URL carries no credential to an API."""
    from naas_abi.apps.nexus.apps.api.app.services.auth import credentials

    if not token.startswith(GRANT_KEY_PREFIX):
        return False
    authorization = request.headers.get("authorization", "")
    if authorization[7:].strip() != token or authorization[:7].lower() != "bearer ":
        return False
    credential = credentials.app_credential(token)
    return credential is not None and credentials.accepts(
        credential, routed_path(request), request.method
    )


def register_nexus_app_html_jwt_auth() -> None:
    """Wire Nexus's credentials into the engine's shared check (``/app-html/``
    and the guarded module routes): an app link on its own folder, and an app's
    grant on its declared API paths."""
    register_app_html_token_validator(validate_app_html_jwt)
    register_app_html_token_validator(validate_app_api_grant)
