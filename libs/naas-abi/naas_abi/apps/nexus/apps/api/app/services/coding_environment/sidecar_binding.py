"""Where Nexus reaches an environment's exec sidecar, kept right across builds.

A Coder workspace container is named ``coder-<owner account>-<workspace>``, at
each build. Accounts are named after stable ids now (``accounts``), so the
first build after that rename gives a workspace of before a new name: the
sidecar URL Nexus recorded (``CodingEnvironmentModel.sidecar_base``) and the
agent's key, bound to it (``agent_credentials``), would point at nothing.

``rebind_before_build`` is called just before a start that builds: when the
expected URL differs from the recorded one, it makes the agent a key bound to
the new URL (the old one is revoked), records the URL, and returns the build
parameters that hand the key to the workspace. A runtime whose adapter says
where its sidecar is (``get_runtime_binding``, ``local_directory``) is left alone.
"""

from __future__ import annotations

from typing import Any

from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.services.coding_environment import agent_credentials
from naas_abi_core import logger


async def rebind_before_build(
    *,
    coding: Any,
    db: Any,
    row: Any,
    user_id: str,
    workspace_id: str | None,
    expected_base: str | None,
    label: str = "",
) -> dict[str, str]:
    """The parameters the next build needs so its agent reaches the sidecar
    at ``expected_base``; empty when nothing moves."""
    if row is None or not expected_base or not row.sidecar_base:
        return {}
    if row.sidecar_base == expected_base:
        return {}
    binding = getattr(coding, "get_runtime_binding", None)
    if binding is not None and await run_in_threadpool(binding, workspace_id=row.id) is not None:
        return {}  # the adapter knows where its sidecar is
    old = str(row.sidecar_base)
    key = await agent_credentials.amint_agent_key(
        user_id=user_id,
        workspace_id=workspace_id,
        sidecar_base=expected_base,
        label=label,
    )
    await agent_credentials.arevoke_agent_keys(user_id, old)
    row.sidecar_base = expected_base
    try:
        await db.commit()
    except Exception:  # noqa: BLE001 - the build still gets the key; recorded next time
        await db.rollback()
    logger.info(f"Environment {row.id}: sidecar moves from {old} to {expected_base}")
    params = {"abi_token": key}
    if row.sidecar_secret:
        params["sidecar_secret"] = str(row.sidecar_secret)
    return params
