from __future__ import annotations

import re
import secrets
import threading
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from naas_abi_core.utils.Logger import logger
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    PHASE_ERROR,
    PHASE_PROVISIONING,
    PHASE_RUNNING,
    PHASE_STOPPED,
    AccessDeniedError,
    CodingEnvironmentError,
    ICodingEnvironmentAdapter,
    WorkspaceAccess,
    WorkspaceNameConflictError,
    WorkspaceNotFoundError,
    WorkspaceStatus,
    WorkspaceTemplate,
)

# Coder build/workspace status strings -> normalized phase.
_RUNNING = {"running"}
_STOPPED = {"stopped", "deleted"}
_ERROR = {"failed", "canceled"}
# Page size when listing every owner's workspaces (admin view).
_ADMIN_PAGE_SIZE = 100


# A Coder API key: a 10-character id, a dash, its secret.
_API_KEY = re.compile(r"([A-Za-z0-9]{10})-[A-Za-z0-9]+")
# How often the admin token's end is read (it is renewed close to it).
_RENEWAL_CHECK_SECONDS = 3600
_DAY = 86400

# Site roles that administer Coder: such a user is never handed to a principal.
_ADMIN_ROLES = frozenset({"owner", "user-admin", "template-admin", "auditor"})


class CoderAdapter(ICodingEnvironmentAdapter):
    """Secondary adapter for Coder OSS (~v2.34.x) over its REST API.

    Headless: a backend service holds the deployment admin token and acts on
    behalf of users. The ``session`` is injectable (anything with a
    ``requests``-style ``.request()``), so the adapter is unit-testable
    without a network.

    NOTE: a few details (scoped-token ``scopes``/``allow_list`` shape, the
    app-proxy ``coder_session_token`` redemption query param) are flagged
    UNCERTAIN in the assessment and must be validated against the live
    deployment in the embedding prototype.
    """

    def __init__(
        self,
        *,
        access_url: str,
        wildcard_access_url: str,
        admin_token: str,
        organization: str = "default",
        default_template_id: str | None = None,
        default_token_lifetime_seconds: int = 3600,
        workspace_autostop_ms: int = 3_600_000,
        timeout: int = 30,
        session: Any | None = None,
        admin_token_lifetime_seconds: int = 30 * _DAY,
        admin_token_renew_before_seconds: int = 10 * _DAY,
    ) -> None:
        self._access_url = access_url.rstrip("/")
        self._wildcard_access_url = wildcard_access_url
        self._admin_token = admin_token
        self._organization = organization
        self._default_template_id = default_template_id
        self._token_lifetime_seconds = default_token_lifetime_seconds
        self._workspace_autostop_ms = workspace_autostop_ms
        self._timeout = timeout
        self._principals: dict[str, str] = {}  # external id -> Coder user id
        self._session = session if session is not None else _default_session()
        self._org_id: str | None = None
        self._admin_token_lifetime = admin_token_lifetime_seconds
        self._admin_token_renew_before = admin_token_renew_before_seconds
        self._next_renewal_check = 0.0
        self._renewal_lock = threading.Lock()

    # -- HTTP plumbing ------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        json: dict | None = None,
    ) -> dict:
        if token is None:
            self._renew_admin_token_if_due()
        url = f"{self._access_url}/api/v2{path}"
        headers = {
            "Coder-Session-Token": token or self._admin_token,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        response = self._session.request(
            method, url, headers=headers, json=json, timeout=self._timeout
        )
        status = getattr(response, "status_code", 0)
        if status >= 400:
            self._raise_for_status(status, _safe_text(response))
        if not getattr(response, "content", b""):
            return {}
        return response.json()

    # -- the admin token's renewal -----------------------------------------

    @staticmethod
    def _utcnow() -> datetime:
        return datetime.now(UTC)

    def _renew_admin_token_if_due(self) -> None:
        """Replace the admin token with a new one of ``admin_token_lifetime``
        once it ends within ``admin_token_renew_before``. Read at most once an
        hour; a failure is logged and tried again an hour later.

        The new token lives in this process only: at a restart the engine reads
        the one the deployment holds (``coding-init`` mints a new one when that
        one ends within ten days)."""
        match = _API_KEY.fullmatch(self._admin_token or "")
        if match is None or time.monotonic() < self._next_renewal_check:
            return
        with self._renewal_lock:
            if time.monotonic() < self._next_renewal_check:
                return
            self._next_renewal_check = time.monotonic() + _RENEWAL_CHECK_SECONDS
            current = self._admin_token
            try:
                key = self._request(
                    "GET", f"/users/me/keys/{match.group(1)}", token=current
                )
                ends = datetime.fromisoformat(
                    str(key.get("expires_at") or "").replace("Z", "+00:00")
                )
                left = (ends - self._utcnow()).total_seconds()
                if left > self._admin_token_renew_before:
                    return
                created = self._request(
                    "POST",
                    "/users/me/keys/tokens",
                    token=current,
                    json={
                        "token_name": f"nexus-admin-{secrets.token_hex(4)}",
                        "lifetime": self._admin_token_lifetime * 1_000_000_000,
                    },
                )
                self._admin_token = str(created["key"])
                logger.info("The Coder admin token was renewed for this process")
            except (CodingEnvironmentError, KeyError, ValueError) as exc:
                logger.warning(f"The Coder admin token was not renewed: {exc}")

    @staticmethod
    def _raise_for_status(status: int, detail: str) -> None:
        if status in (401, 403):
            raise AccessDeniedError(detail or "access denied", status=status)
        if status == 404 or (status == 400 and "uuid" in detail.lower()):
            # 404 = no such workspace; 400 "Invalid UUID" = a malformed id (e.g.
            # a stale id left from a previously-configured backend). Both mean
            # the workspace can't be acted on -> not found.
            raise WorkspaceNotFoundError(
                detail or "workspace not found", status=status
            )
        if status == 409 or (
            status == 400 and CoderAdapter._looks_like_name_conflict(detail)
        ):
            # Coder often returns 400 + validations[{field:name, unique}] rather
            # than 409 when the workspace name is already taken.
            raise WorkspaceNameConflictError(
                detail or "name conflict", status=status
            )
        raise CodingEnvironmentError(
            f"Coder API request failed ({status}): {detail}", status=status
        )

    @staticmethod
    def _looks_like_name_conflict(detail: str) -> bool:
        text = (detail or "").lower()
        if "already exists" in text:
            return True
        if "already in use" in text and "unique" in text:
            return True
        return '"field":"name"' in text and "unique" in text

    def _organization_id(self) -> str:
        if self._org_id is None:
            org = self._request("GET", f"/organizations/{self._organization}")
            self._org_id = org["id"]
        return self._org_id

    # -- Port implementation ------------------------------------------------

    def ensure_user(
        self,
        *,
        external_id: str,
        email: str,
        username: str,
        vouched_email: bool = False,
    ) -> str:
        # Coder usernames are strict (lowercase alphanumeric + single hyphens,
        # <=32 chars); map the display name / email to a valid one.
        coder_username = (
            _sanitize_coder_username(username)
            or _sanitize_coder_username(email.split("@", 1)[0])
            or "abi-user"
        )
        try:
            user = self._request("GET", f"/users/{coder_username}")
        except CodingEnvironmentError as exc:
            if exc.status != 404:
                raise
        else:
            # A username comes from a display name anyone can choose: the user
            # is the caller's only if bound to it here, or if a first party
            # vouches for the email the user carries. Never an administrator.
            if self._principals.get(external_id) != user["id"] and not (
                self._may_claim(user, email, vouched_email)
            ):
                raise AccessDeniedError(
                    f"Coder user {coder_username} belongs to another principal"
                )
            return self._remember(external_id, self._activate_if_needed(user))
        try:
            created = self._request(
                "POST",
                "/users",
                json={
                    "email": email,
                    "username": coder_username,
                    # login_type=none: user has no native login; only the backend's
                    # admin-minted tokens can act as them. (Deprecated upstream in
                    # favour of Premium service accounts — see assessment §5.)
                    "login_type": "none",
                    "organization_ids": [self._organization_id()],
                },
            )
        except CodingEnvironmentError as exc:
            if exc.status not in (400, 409):
                raise
            # Coder keys users by email too: the principal's account made under
            # an older username (a display name) follows it to the new one.
            older = self._user_by_email(email)
            if older is None:
                raise
            if self._principals.get(external_id) != older["id"] and not (
                self._may_claim(older, email, vouched_email)
            ):
                raise AccessDeniedError(
                    f"The Coder user of {email} belongs to another principal"
                ) from exc
            self._request(
                "PUT",
                f"/users/{older['id']}/profile",
                json={"username": coder_username, "name": older.get("name") or ""},
            )
            return self._remember(external_id, self._activate_if_needed(older))
        return self._remember(external_id, self._activate_if_needed(created))

    def _user_by_email(self, email: str) -> dict | None:
        wanted = email.strip().lower()
        if not wanted:
            return None
        found = self._request("GET", f"/users?q={quote(wanted, safe='@')}")
        users = found.get("users", []) if isinstance(found, dict) else found
        for user in users or []:
            if str(user.get("email") or "").strip().lower() == wanted:
                return user
        return None

    def _may_claim(self, user: dict, email: str, vouched_email: bool) -> bool:
        if user["id"] in self._principals.values():
            return False  # bound to another principal in this process
        if any(
            (role.get("name") if isinstance(role, dict) else role) in _ADMIN_ROLES
            for role in user.get("roles") or ()
        ):
            return False
        if not vouched_email or not email:
            return False
        return str(user.get("email") or "").strip().lower() == email.strip().lower()

    def _remember(self, external_id: str, user_id: str) -> str:
        # Coder keeps no principal id: the binding lasts for this process, and
        # callers ensure the user before acting for it (CodingEnvironmentService).
        self._principals[external_id] = user_id
        return user_id

    def find_user(self, *, external_id: str) -> str | None:
        return self._principals.get(external_id)

    def _activate_if_needed(self, user: dict) -> str:
        """Ensure the Coder user is active and return its id.

        API-created ``login_type=none`` users are parked as ``dormant``; a
        dormant user can't own workspaces or have tokens minted ("User is not
        active … contact an admin"). Activate unless already active, and
        tolerate the "already active" race (400) so repeated ensure_user stays
        idempotent.
        """
        user_id = user["id"]
        # Coder user statuses are active | dormant | suspended; only the latter
        # two need reactivating. (Missing status -> nothing to do.)
        if user.get("status") not in ("dormant", "suspended"):
            return user_id
        try:
            self._request("PUT", f"/users/{user_id}/status/activate")
        except CodingEnvironmentError as exc:
            if exc.status != 400:
                raise
        return user_id

    def list_templates(self) -> list[WorkspaceTemplate]:
        org = self._organization_id()
        templates = self._request("GET", f"/organizations/{org}/templates")
        items = templates if isinstance(templates, list) else templates.get("templates", [])
        return [
            WorkspaceTemplate(
                id=t["id"],
                name=t.get("name", ""),
                active_version_id=t.get("active_version_id", ""),
            )
            for t in items
        ]

    def provision(
        self,
        *,
        user_id: str,
        template_id: str,
        name: str,
        params: dict[str, str] | None = None,
    ) -> WorkspaceStatus:
        org = self._organization_id()
        body: dict[str, Any] = {
            "template_id": template_id,
            "name": name,
            "automatic_updates": "never",
        }
        if self._workspace_autostop_ms:
            body["ttl_ms"] = self._workspace_autostop_ms
        if params:
            body["rich_parameter_values"] = [
                {"name": k, "value": v} for k, v in params.items()
            ]
        workspace = self._request(
            "POST",
            f"/organizations/{org}/members/{user_id}/workspaces",
            json=body,
        )
        return self._to_status(workspace)

    def start(
        self, *, workspace_id: str, params: dict[str, str] | None = None
    ) -> WorkspaceStatus:
        self._build(workspace_id, "start", params=params)
        return self.get_status(workspace_id=workspace_id)

    def stop(self, *, workspace_id: str) -> WorkspaceStatus:
        self._build(workspace_id, "stop")
        return self.get_status(workspace_id=workspace_id)

    def delete(self, *, workspace_id: str) -> None:
        # If a previous delete already failed (e.g. the shared base image was
        # in use under an older template), a normal destroy will just fail the
        # same way and leave the workspace stuck — blocking its name forever.
        # Detect that and force-remove (orphan), which skips the failing
        # provisioner destroy so the record is always freed.
        orphan = False
        try:
            workspace = self._request("GET", f"/workspaces/{workspace_id}")
            build = workspace.get("latest_build", {}) or {}
            if build.get("transition") == "delete" and build.get("status") in (
                "failed",
                "canceled",
            ):
                orphan = True
        except CodingEnvironmentError:
            pass
        self._build(workspace_id, "delete", orphan=orphan)

    def _build(
        self,
        workspace_id: str,
        transition: str,
        *,
        orphan: bool = False,
        params: dict[str, str] | None = None,
    ) -> dict:
        body: dict[str, Any] = {"transition": transition}
        if orphan:
            body["orphan"] = True
        if params:
            body["rich_parameter_values"] = [
                {"name": k, "value": v} for k, v in params.items()
            ]
        return self._request(
            "POST",
            f"/workspaces/{workspace_id}/builds",
            json=body,
        )

    def get_parameters(self, *, workspace_id: str) -> dict[str, str]:
        """Return rich-parameter name->value for the workspace's latest build."""
        workspace = self._request("GET", f"/workspaces/{workspace_id}")
        build_id = (workspace.get("latest_build") or {}).get("id")
        if not build_id:
            return {}
        result = self._request("GET", f"/workspacebuilds/{build_id}/parameters")
        items = result if isinstance(result, list) else result.get("parameters", [])
        out: dict[str, str] = {}
        for item in items or []:
            name = item.get("name")
            if not name:
                continue
            value = item.get("value")
            out[str(name)] = "" if value is None else str(value)
        return out

    def list_environments(self, *, user_id: str) -> list[WorkspaceStatus]:
        # Coder's workspace filter matches by owner *username*, not id, so
        # resolve the username from the user id first, then list.
        user = self._request("GET", f"/users/{user_id}")
        owner = user.get("username") or user_id
        query = quote(f"owner:{owner}", safe=":")
        result = self._request("GET", f"/workspaces?q={query}")
        items = result.get("workspaces", []) if isinstance(result, dict) else result
        # Skip workspaces mid-deletion: Coder keeps them in the list (status
        # "deleting") until the delete build finishes, which would otherwise
        # surface as a spurious "provisioning" entry right after a delete.
        return [
            self._to_status(w) for w in (items or []) if not self._is_deleting(w)
        ]

    def list_all_environments(self) -> list[WorkspaceStatus]:
        # Every owner's workspaces (the admin token sees them all), page by page.
        statuses: list[WorkspaceStatus] = []
        offset = 0
        while True:
            result = self._request(
                "GET", f"/workspaces?limit={_ADMIN_PAGE_SIZE}&offset={offset}"
            )
            items = result.get("workspaces", []) if isinstance(result, dict) else result
            items = items or []
            statuses.extend(
                self._to_status(w) for w in items if not self._is_deleting(w)
            )
            offset += len(items)
            total = result.get("count") if isinstance(result, dict) else None
            if not items or len(items) < _ADMIN_PAGE_SIZE or (
                isinstance(total, int) and offset >= total
            ):
                return statuses

    def get_status(self, *, workspace_id: str) -> WorkspaceStatus:
        workspace = self._request("GET", f"/workspaces/{workspace_id}")
        return self._to_status(workspace)

    def get_logs(self, *, workspace_id: str) -> list[str]:
        workspace = self._request("GET", f"/workspaces/{workspace_id}")
        lines: list[str] = []
        # Provisioner (Terraform) logs — "Creating container…", "Apply complete!".
        build_id = (workspace.get("latest_build", {}) or {}).get("id")
        if build_id:
            for entry in self._safe_logs(f"/workspacebuilds/{build_id}/logs"):
                if entry.get("output"):
                    lines.append(entry["output"])
        # Agent startup-script logs — installing code-server, cloning the repo, …
        agent_id = self._first_agent_id(workspace)
        if agent_id:
            for entry in self._safe_logs(f"/workspaceagents/{agent_id}/logs"):
                if entry.get("output"):
                    lines.append(entry["output"])
        return lines[-200:]

    def _safe_logs(self, path: str) -> list[dict]:
        try:
            result = self._request("GET", path)
        except CodingEnvironmentError:
            return []
        return result if isinstance(result, list) else []

    def get_access(
        self, *, workspace_id: str, user_id: str, app_slug: str
    ) -> WorkspaceAccess:
        token = self._mint_token(user_id=user_id, workspace_id=workspace_id)
        workspace = self._request("GET", f"/workspaces/{workspace_id}")
        owner = workspace.get("owner_name") or user_id
        name = workspace.get("name", "")
        agent = self._first_agent_name(workspace) or "main"
        host = self._app_host()
        base_url = self.build_app_url(
            slug=app_slug,
            agent=agent,
            workspace=name,
            owner=owner,
            wildcard_host=host,
        )
        # The token seeds a first-party app-proxy cookie via the redemption
        # query param; it is NOT a header the iframe could send. (§5a)
        url = f"{base_url}?coder_session_token={token}"
        return WorkspaceAccess(url=url, token=token, expires_at=None)

    def get_workspace_ui_url(self, *, workspace_id: str) -> str:
        """Public Coder dashboard URL for the workspace (not an app embed)."""
        workspace = self._request("GET", f"/workspaces/{workspace_id}")
        owner = workspace.get("owner_name") or "me"
        name = workspace.get("name") or ""
        if not name:
            raise WorkspaceNotFoundError(f"workspace {workspace_id} has no name")
        return self.build_workspace_ui_url(
            access_url=self._access_url, owner=owner, name=name
        )

    @staticmethod
    def build_workspace_ui_url(*, access_url: str, owner: str, name: str) -> str:
        """Assemble ``{access_url}/@{owner}/{name}`` for the Coder UI."""
        base = access_url.rstrip("/")
        return f"{base}/@{quote(owner, safe='')}/{quote(name, safe='')}"

    # -- helpers ------------------------------------------------------------

    def _mint_token(self, *, user_id: str, workspace_id: str) -> str:
        # Go time.Duration serializes to integer nanoseconds.
        lifetime_ns = self._token_lifetime_seconds * 1_000_000_000
        # A token that opens the workspace's apps and nothing else (verified
        # against v2.34.1: the field is singular `scope`). It rides in the app
        # URL, so it never falls back to an unscoped token, which would open
        # the Coder API as the user: a Coder that refuses the scope gets none.
        # Unique per mint: get_access is called repeatedly (page load / resume)
        # and Coder rejects a duplicate token name.
        result = self._request(
            "POST",
            f"/users/{user_id}/keys/tokens",
            json={
                "token_name": f"abi-{workspace_id}-{secrets.token_hex(4)}",
                "lifetime": lifetime_ns,
                "scope": "application_connect",
            },
        )
        return result["key"]

    def _app_host(self) -> str:
        host = self._request("GET", "/applications/host")
        # API returns {"host": "*.coder.example.com"}; fall back to config.
        raw = host.get("host") or self._wildcard_access_url
        # Coder appends the access-URL port (the internal HTTP port, e.g. :7080)
        # to the wildcard it echoes. Apps are reached through the TLS edge on the
        # standard https port, so strip that internal port — otherwise the iframe
        # loads https://…:7080 (plaintext) and the TLS handshake fails
        # (SSL_ERROR_RX_RECORD_TOO_LONG).
        return re.sub(r":\d+$", "", raw)

    @staticmethod
    def _first_agent_id(workspace: dict) -> str | None:
        for resource in (
            workspace.get("latest_build", {}).get("resources", []) or []
        ):
            for agent in resource.get("agents", []) or []:
                if agent.get("id"):
                    return agent["id"]
        return None

    @staticmethod
    def _first_agent_name(workspace: dict) -> str | None:
        for resource in (
            workspace.get("latest_build", {}).get("resources", []) or []
        ):
            for agent in resource.get("agents", []) or []:
                if agent.get("name"):
                    return agent["name"]
        return None

    @staticmethod
    def build_app_url(
        *, slug: str, agent: str, workspace: str, owner: str, wildcard_host: str
    ) -> str:
        """Assemble the subdomain app URL (§4c).

        ``wildcard_host`` is the ``*.coder.example.com`` form returned by
        ``GET /applications/host``.
        """
        base = wildcard_host.removeprefix("*.")
        subdomain = f"{slug}--{agent}--{workspace}--{owner}".lower()
        return f"https://{subdomain}.{base}/"

    @classmethod
    def _to_status(cls, workspace: dict) -> WorkspaceStatus:
        phase = cls._normalize_phase(workspace)
        # "ready" must mean the editor is actually serving, not merely that the
        # agent connected: the agent reports connected while its startup script
        # is still installing/launching code-server, and embedding the app then
        # yields a transient 502. Require the agent connected AND every app with
        # a healthcheck reporting healthy.
        agent_ready = (
            phase == PHASE_RUNNING
            and cls._agent_connected(workspace)
            and cls._apps_healthy(workspace)
        )
        return WorkspaceStatus(
            id=workspace.get("id", ""),
            name=workspace.get("name", ""),
            phase=phase,
            agent_ready=agent_ready,
            owner=workspace.get("owner_name") or "",
            template=workspace.get("template_name") or "",
            created_at=workspace.get("created_at") or None,
        )

    @staticmethod
    def _normalize_phase(workspace: dict) -> str:
        build = workspace.get("latest_build", {}) or {}
        job_status = (build.get("job", {}) or {}).get("status")
        ws_status = build.get("status")
        if job_status in _ERROR or ws_status in _ERROR:
            return PHASE_ERROR
        if ws_status in _RUNNING:
            return PHASE_RUNNING
        if ws_status in _STOPPED:
            return PHASE_STOPPED
        return PHASE_PROVISIONING

    @staticmethod
    def _agent_connected(workspace: dict) -> bool:
        for resource in (
            workspace.get("latest_build", {}).get("resources", []) or []
        ):
            for agent in resource.get("agents", []) or []:
                if agent.get("status") == "connected":
                    return True
        return False

    @staticmethod
    def _is_deleting(workspace: dict) -> bool:
        build = workspace.get("latest_build") or {}
        is_delete = build.get("transition") == "delete" or build.get("status") in (
            "deleting",
            "deleted",
        )
        if not is_delete:
            return False
        # Hide deletes that are cleanly in-progress or already gone, but SHOW
        # ones whose delete FAILED — otherwise a stuck workspace is invisible in
        # the UI yet still blocks its name. A failed delete surfaces as an
        # "error" the user can re-delete (which force-removes it).
        return build.get("status") not in ("failed", "canceled")

    @staticmethod
    def _apps_healthy(workspace: dict) -> bool:
        """True unless some app reports a not-yet-serving health.

        Coder app health is one of healthy | unhealthy | initializing |
        disabled (disabled == no healthcheck). Only the transient/failing
        states block readiness; an app with no healthcheck never does.
        """
        for resource in (
            workspace.get("latest_build", {}).get("resources", []) or []
        ):
            for agent in resource.get("agents", []) or []:
                for app in agent.get("apps", []) or []:
                    if app.get("health") in ("initializing", "unhealthy"):
                        return False
        return True


def _default_session() -> Any:
    import requests

    return requests.Session()


def _safe_text(response: Any) -> str:
    text = getattr(response, "text", "") or ""
    return text.strip()


def _sanitize_coder_username(raw: str) -> str:
    """Map an arbitrary display name / email local-part to a valid Coder
    username (``^[a-z0-9]+(-[a-z0-9]+)*$``, max 32 chars)."""
    slug = re.sub(r"[^a-z0-9]+", "-", raw.strip().lower()).strip("-")
    return slug[:32].strip("-")
