"""Where Nexus reaches an environment's exec sidecar, kept right across builds.

A Coder workspace container is named ``coder-<owner account>-<workspace>``, at
each build. Accounts are named after stable ids now (``accounts``), so the
first build after that rename gives a workspace of before a new name: the
sidecar URL Nexus recorded (``CodingEnvironmentModel.sidecar_base``) and the
agent's key, bound to it (``agent_credentials``), would point at nothing.

``start_rebinding`` starts a workspace that is not running (a start builds
it). When the URL its build gives (``expected_base``, from the workspace's real
name) differs from the recorded one, the build gets a key bound to the new URL
(``abi_token``); only once the start succeeded is the URL recorded and the old
key revoked. A start that fails revokes the new key and changes nothing. A
runtime whose adapter says where its sidecar is (``get_runtime_binding``,
``local_directory``) is left alone.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.services.coding_environment import agent_credentials
from naas_abi_core import logger
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    PHASE_ERROR,
    PHASE_RUNNING,
    PHASE_STOPPED,
)


@dataclass
class _Rebind:
    row: Any
    environment_id: str
    user_id: str
    old: str
    new: str
    params: dict[str, str] = field(default_factory=dict)

    async def complete(self, db: Any) -> None:
        """The build gave the container its new name: record it, then revoke
        the old key. Not recorded (the commit failed), the old key stays and
        the next start moves it again: its mint revokes the key made here
        (one key per sidecar URL, ``agent_credentials.mint_agent_key``)."""
        environment = self.environment_id
        self.row.sidecar_base = self.new
        try:
            await db.commit()
        except Exception:  # noqa: BLE001 - the next start records it
            await db.rollback()
            try:
                # A rollback expires the row: read it again before any use.
                await db.refresh(self.row)
            except Exception:  # noqa: BLE001 - a session that cannot: set it back
                self.row.sidecar_base = self.old
            logger.warning(
                f"Environment {environment}: its new sidecar URL {self.new} was not "
                "recorded; the next start records it"
            )
            return
        await agent_credentials.arevoke_agent_keys(self.user_id, self.old)
        logger.info(f"Environment {environment}: sidecar moved from {self.old} to {self.new}")

    async def abandon(self) -> None:
        """The start failed: the new key goes, the recorded URL and key stay."""
        await agent_credentials.arevoke_agent_keys(self.user_id, self.new)


async def _prepare(
    *,
    coding: Any,
    row: Any,
    user_id: str,
    workspace_id: str | None,
    expected_base: str | None,
    label: str,
) -> _Rebind | None:
    if row is None or not expected_base or not row.sidecar_base:
        return None
    if row.sidecar_base == expected_base:
        return None
    binding = getattr(coding, "get_runtime_binding", None)
    if binding is not None and await run_in_threadpool(binding, workspace_id=row.id) is not None:
        return None  # the adapter knows where its sidecar is
    key = await agent_credentials.amint_agent_key(
        user_id=user_id,
        workspace_id=workspace_id,
        sidecar_base=expected_base,
        label=label,
    )
    params = {"abi_token": key}
    if row.sidecar_secret:
        params["sidecar_secret"] = str(row.sidecar_secret)
    return _Rebind(
        row=row,
        environment_id=str(row.id),
        user_id=user_id,
        old=str(row.sidecar_base),
        new=expected_base,
        params=params,
    )


async def _build_taken(coding: Any, environment_id: str) -> bool | None:
    """Whether a start that raised had its build taken, from the workspace's
    status read again: running, it was (the build holds the new key); stopped
    or in error, it was not. Anything else (``provisioning`` is also a
    workspace still stopping, whose start Coder refused), or a status that
    cannot be read, is unknown (None): the new key then stays, unrecorded,
    and the next move revokes it."""
    try:
        status = await run_in_threadpool(coding.get_status, workspace_id=environment_id)
    except Exception:  # noqa: BLE001 - unknown: neither recorded nor revoked
        return None
    if status.phase == PHASE_RUNNING:
        return True
    if status.phase in (PHASE_STOPPED, PHASE_ERROR):
        return False
    return None


async def start_rebinding(
    *,
    coding: Any,
    db: Any,
    row: Any,
    user_id: str,
    workspace_id: str | None,
    expected_base: str | None,
    label: str = "",
    params: dict[str, str] | None = None,
) -> Any:
    """``coding.start`` of ``row``'s workspace (stopped: the start builds it),
    with the build parameters that move its agent to ``expected_base`` when
    it differs from the recorded URL. Returns the start's status."""
    rebind = await _prepare(
        coding=coding,
        row=row,
        user_id=user_id,
        workspace_id=workspace_id,
        expected_base=expected_base,
        label=label,
    )
    merged = {**(params or {}), **(rebind.params if rebind else {})}
    environment = str(row.id)
    try:
        status = await run_in_threadpool(
            coding.start, workspace_id=environment, params=merged or None
        )
    except BaseException:
        if rebind is not None:
            taken = await _build_taken(coding, environment)
            if taken is True:
                # The build is queued with the new key (the start failed after
                # it, reading the status): the container gets the new name.
                await rebind.complete(db)
            elif taken is False:
                await rebind.abandon()
        raise
    if rebind is not None:
        await rebind.complete(db)
    return status
