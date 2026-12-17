"""``CredentialDelivery`` adapters: in memory (tests) and local (single-user
development). A sandbox adapter gives placeholders instead: the sandbox
resolves them at its egress, so the agent never holds a real value."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from typing import Any

from naas_abi_core.services.agent_session.AgentSessionPorts import Profile, Session
from naas_abi_core.services.agent_session.LoginPorts import LoginToken
from naas_abi_core.services.agent_session.ProfilePorts import (
    CredentialDelivery,
    LoginLaunch,
    refuse_on_machine,
)

SINGLE_USER_ONLY = (
    "The local credential adapter gives the agent real secret values: it runs "
    "only with single_user_development: true"
)
# The header that carries the session's MCP key.
MCP_KEY_HEADER = "Authorization"


def bearer(key: str | None) -> dict[str, str]:
    return {} if not key else {MCP_KEY_HEADER: f"Bearer {key}"}


class CredentialDeliveryInMemoryAdapter(CredentialDelivery):
    """Records what it gives (tests). A slot gets ``values[key name]`` when
    given, else a placeholder ``credential:<key name>``; a login gets the
    placeholder ``login:<login id>``. The MCP header holds the real key (as the
    local adapter's). ``rotates``: whether it changes the key under a live
    agent (a sandbox's provider does; False: the runner restarts the agent
    between turns). ``logins``: whether it gives an agent a login.

    ``held``: what each session's "sandbox" holds now, as a sandbox's
    providers would (variable -> ``secret:<key>`` or ``login:<id>``), until
    ``revoke``. ``login_tokens``: the token each session got last (in
    memory, for the tests' checks; its ``repr`` shows ``***``). ``unusable``:
    the keys the owner may not ``Use``: ``usable`` leaves them out, and a
    launch that names one is refused before it gives anything. ``broken``:
    each launch fails after it was asked, as a restart in the middle would."""

    def __init__(
        self,
        values: Mapping[str, str] | None = None,
        *,
        rotates: bool = True,
        logins: bool = True,
    ) -> None:
        self.values = dict(values or {})
        self.rotates_live = rotates
        self.takes_logins = logins
        self.launched: list[tuple[str, tuple[str, ...]]] = []  # (session, key names)
        # (session, login id, variable, provider, the variable it replaced)
        self.launched_logins: list[tuple[str, str, str, str, str]] = []
        self.login_tokens: dict[str, LoginToken] = {}
        self.held: dict[str, dict[str, str]] = {}
        self.rotated: list[str] = []
        self.revoked: list[str] = []
        # The key each session's agent uses now: the one of its header, or of
        # its last rotation (the agent's MCP calls read it).
        self.current: dict[str, str] = {}
        self.unusable: set[str] = set()
        self.broken = False
        self._lock = threading.Lock()

    def usable(self, session: Session, profile: Profile) -> tuple[str, ...]:
        return tuple(
            key for _env, _provider, key in profile.secrets if key not in self.unusable
        )

    def _refuse(self, keys: list[str]) -> None:
        """Before anything is given: a key its owner may not use, or a broken delivery."""
        refused = [key for key in keys if key in self.unusable]
        if refused:
            raise PermissionError(
                f"The secret {refused[0]} is not available to this session"
            )
        if self.broken:
            raise RuntimeError("The delivery stopped before it gave anything")

    def launch(self, session: Session, profile: Profile) -> dict[str, str]:
        refuse_on_machine(session)
        self._refuse([key for _env, _provider, key in profile.secrets])
        with self._lock:
            self.launched.append((session.id, tuple(k for _, _, k in profile.secrets)))
            held = self.held.setdefault(session.id, {})
            for _kind, env, _provider, _replaces in profile.logins:
                held.pop(env, None)  # a login the agent held goes first
            for env, _provider, key in profile.secrets:
                held[env] = f"secret:{key}"
        return {
            env: self.values.get(key, f"credential:{key}")
            for env, _provider, key in profile.secrets
        }

    def launch_login(
        self, session: Session, profile: Profile, login: LoginLaunch
    ) -> dict[str, str]:
        refuse_on_machine(session)
        if not self.takes_logins:
            raise NotImplementedError("This adapter gives no agent a login")
        if login.owner != session.owner:
            raise PermissionError("A login goes only to its owner's session")
        self._refuse([key for env, _p, key in profile.secrets if env != login.replaces])
        env = {
            name: self.values.get(key, f"credential:{key}")
            for name, _provider, key in profile.secrets
            if name != login.replaces
        }
        env[login.env] = f"login:{login.login_id}"
        with self._lock:
            self.launched_logins.append(
                (session.id, login.login_id, login.env, login.provider, login.replaces)
            )
            self.login_tokens[session.id] = login.token
            held = self.held.setdefault(session.id, {})
            held.pop(login.replaces, None)  # the key it replaces goes first
            for name, _provider, key in profile.secrets:
                if name != login.replaces:
                    held[name] = f"secret:{key}"
            held[login.env] = f"login:{login.login_id}"
        return env

    def mcp_headers(self, session: Session, key: str | None) -> dict[str, str]:
        refuse_on_machine(session)
        if key:
            with self._lock:
                self.current[session.id] = key
        return bearer(key)

    def rotate(self, session: Session, key: str) -> bool:
        refuse_on_machine(session)
        if not self.rotates_live:
            return False
        with self._lock:
            self.rotated.append(session.id)
            self.current[session.id] = key
        return True

    def revoke(self, session: Session) -> None:
        with self._lock:
            self.revoked.append(session.id)
            self.current.pop(session.id, None)
            self.held.pop(session.id, None)


class CredentialDeliveryLocalAdapter(CredentialDelivery):
    """Single-user development only: the real values, read from the engine's
    secret service as the session's owner (``secret:Use`` on each key), go
    into the agent process's environment, and the real MCP key into its
    header. It cannot change a key under a live agent (``rotate`` is False:
    the runner restarts the agent between turns)."""

    rotates_live = False

    def __init__(self, *, single_user_development: bool = False) -> None:
        if not single_user_development:
            raise ValueError(SINGLE_USER_ONLY)
        self._secrets: Any = None

    def wire_services(self, services: Any) -> None:
        self._secrets = services.secret if services.secret_available() else None

    def usable(self, session: Session, profile: Profile) -> tuple[str, ...] | None:
        if self._secrets is None:
            return None
        return tuple(self._secrets.usable([key for _e, _p, key in profile.secrets]))

    def launch(self, session: Session, profile: Profile) -> dict[str, str]:
        refuse_on_machine(session)
        if not profile.secrets:
            return {}
        if self._secrets is None:
            raise RuntimeError(
                "The profile needs secrets, and the engine has no secret service"
            )
        env: dict[str, str] = {}
        for name, _provider, key in profile.secrets:
            value = self._secrets.use(key)
            if value is None:
                # The key name only: never a value in an error.
                raise PermissionError(
                    f"The secret {key} is not available to this session"
                )
            env[name] = value
        return env

    def mcp_headers(self, session: Session, key: str | None) -> dict[str, str]:
        refuse_on_machine(session)
        return bearer(key)

    def rotate(self, session: Session, key: str) -> bool:
        refuse_on_machine(session)
        return False

    def revoke(self, session: Session) -> None:
        return None
