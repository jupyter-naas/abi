"""The credential that the agent of a coding environment holds, and its end.

Nexus makes no such environment any more, and thus no new key. A key that an older
version made works until it expires, or until its environment is deleted (the System
page, ``git_tokens.ending``).

The agent in such a workspace (the Continue extension) talks to the OpenAI gateway as
the user who owns the environment. It holds a *personal key* of that user
(``abi_pk_``), made for this environment alone:

* its audience is ``abi:delegated:coding``: the gateway (``/api/v1/*``) takes it,
  no other route and not the WebSocket does, and it is never a session;
* it is bound to the environment's sidecar (``resource``, its base URL), which is how
  the key of an environment is found and revoked. The gateway reaches no sidecar;
* it is narrowed (``abi_scope``) to what an agent of that workspace needs: the
  workspace's own resources and the platform's models and agents;
* it is stored hashed, expires (a year at most), is revoked with the environment, and
  ends with its owner.
"""

from __future__ import annotations

import asyncio
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    as_service_account,
)
from naas_abi_core.engine.nats_auth import CODING_AUDIENCE


def environment_resource(user_id: str, sidecar_base: str | None) -> str:
    """What a key is bound to: the sidecar of the environment, or, for one with no
    sidecar, a name that matches no environment."""
    return sidecar_base or f"coding/{user_id}"


def _revoke_for(iam: Any, user_id: str, resource: str) -> int:
    revoked = 0
    for key in iam.list_keys(user_id):
        if key.audience == CODING_AUDIENCE and key.resource == resource and key.revoked_at is None:
            iam.revoke_key(user_id, key.key_id)
            revoked += 1
    return revoked


def revoke_agent_keys(user_id: str, sidecar_base: str | None) -> int:
    """Revoke the keys of an environment that is going away. Best effort and
    quiet: a key that cannot be revoked still expires, and the owner can
    revoke it from their API keys."""
    iam = credentials.IAM()
    if iam is None:
        return 0
    try:
        with as_service_account("api"):
            return _revoke_for(iam, user_id, environment_resource(user_id, sidecar_base))
    except Exception as exc:  # noqa: BLE001 - never fail a deletion on a key
        logger.warning(f"Coding agent keys of {user_id} were not revoked: {exc}")
        return 0


async def arevoke_agent_keys(user_id: str, sidecar_base: str | None) -> int:
    return await asyncio.to_thread(revoke_agent_keys, user_id, sidecar_base)
