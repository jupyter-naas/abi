"""The move's caches and activity log, in this process.

``LocalMoveCaches`` forgets what this process remembers of the workspace: its
container (``Authz.container_of``, 30 s), every workspace's offer (``forget_offers``)
and its defaults record (``ContainerDefaults``), which it keeps under its new name.
Each of the three also tells every other API process to forget it, over the broadcast
of ADR ``20261204_nexus_multi_process_state``; a lost message leaves each cache to its
own TTL. IAM's own caches are forgotten by IAM (``move_container``) here, and by the
store's revision elsewhere; the settings cache follows IAM's revision.

``ActivityLogMoveActivity`` records ``workspace.moved`` in the engine's activity log
(``ActivityLogService``), with the workspace, the organizations, the caller and the
people kept as members.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import authz as authz_module
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    ContainerDefaults,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.port import (
    MoveActivityPort,
    MoveCachesPort,
    MovedWorkspace,
)
from naas_abi_core import logger

MOVED_EVENT = "workspace.moved"


class LocalMoveCaches(MoveCachesPort):
    def __init__(self, *, defaults: ContainerDefaults = CONTAINER_DEFAULTS, authz: Any = None):
        self.defaults = defaults
        self.authz = authz or authz_module.AUTHZ

    def forget(self, workspace_id: str, before: str, after: str) -> None:
        self.authz.forget_workspace(workspace_id)
        self.authz.forget_offers()
        self.defaults.moved(before, after)


class ActivityLogMoveActivity(MoveActivityPort):
    """``service``: the engine's ``ActivityLogService`` when there is one (the app's
    ``state.activity_log_service``); without one the move is logged only."""

    def __init__(self, service: Callable[[], Any] | Any = None) -> None:
        self._service = service

    def _resolve(self) -> Any:
        return self._service() if callable(self._service) else self._service

    async def moved(self, moved: MovedWorkspace, caller: str) -> None:
        from naas_abi_core.services.activity_log.ActivityLogPort import ActivityEvent

        attributes = {
            "workspace_id": moved.workspace_id,
            "from_organization": moved.from_organization,
            "to_organization": moved.to_organization,
            "from_container": moved.before,
            "to_container": moved.after,
            "by": caller,
            # Those the move took out of the workspace and kept as its members.
            "kept": list(moved.kept),
        }
        logger.info(f"{MOVED_EVENT}: {attributes}")
        try:
            service = self._resolve()
            if service is None:
                return
            event = ActivityEvent(actor_id=caller, event_type=MOVED_EVENT, attributes=attributes)
            # ``record`` may cross the bus: off the event loop, the call's identity kept.
            await asyncio.to_thread(service.record, event)
        except Exception:  # noqa: BLE001 - the move stands
            logger.exception(f"{MOVED_EVENT} of {moved.workspace_id} is not in the activity log")
