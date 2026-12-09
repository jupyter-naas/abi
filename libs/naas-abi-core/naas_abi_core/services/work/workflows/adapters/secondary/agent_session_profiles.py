"""The agent profiles of a workspace on the `agent_session` service (`AgentProfiles`).

Each read runs in a worker thread, with the call's `CallContext` (the caller's, as the work service runs it on its
loop), inside the workspace's IAM container: the `agent_session` service reads the workspace from that container, and
checks `ListProfiles` and `GetProfile` as the caller. It gives each profile with `usable` (the caller holds
`UseProfile`) and `model_offered` (the workspace's offer names the profile's model: the `OfferCheck` that the host
which knows the offers registers on the service). The work service never reads an offer itself.

A profile the caller may not read is not there (None). A read the service cannot do is `ProfilesUnavailable`: a
recipe is never accepted on a read that failed.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from naas_abi_core.engine.call_context import inside
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    InvalidProfileError,
    ProfileNotFoundError,
)
from naas_abi_core.services.agent_session.ProfilePorts import ProfileView
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.work.workflows.domain.models import (
    ProfileChoice,
    ProfilesUnavailable,
)
from naas_abi_core.services.work.WorkPorts import WorkError

NOT_READ = "The agent profiles of this workspace cannot be read now: try again."


def choice_of(view: ProfileView) -> ProfileChoice:
    spec = view.profile.spec
    return ProfileChoice(
        id=view.profile.id,
        name=spec.name or view.profile.id,
        model=spec.model,
        usable=view.usable,
        model_offered=view.model_offered,
        program=spec.program,
    )


class AgentSessionProfiles:
    """`AgentProfiles` of the workspace `workspace_id` on `sessions` (the `agent_session` service, or its client).
    `container_of(workspace_id)`: the workspace's IAM container, read in the worker thread."""

    def __init__(
        self,
        sessions: Any,
        workspace_id: str,
        container_of: Callable[[str], str],
    ) -> None:
        self._sessions = sessions
        self._workspace = workspace_id
        self._container_of = container_of

    async def profile(self, profile_id: str) -> ProfileChoice | None:
        def read() -> ProfileChoice | None:
            with inside(self._container_of(self._workspace)):
                try:
                    view = self._sessions.get_profile(
                        profile_id, workspace_id=self._workspace
                    )
                except (
                    ProfileNotFoundError,
                    InvalidProfileError,
                    ResourceNotFoundError,
                    PermissionDeniedError,
                ):
                    return None
            return choice_of(view)

        return await self._read(read)

    async def profiles(self) -> list[ProfileChoice]:
        def read() -> list[ProfileChoice]:
            with inside(self._container_of(self._workspace)):
                views = self._sessions.list_profiles(workspace_id=self._workspace)
            return [choice_of(view) for view in views]

        return await self._read(read)

    @staticmethod
    async def _read(read: Callable[[], Any]) -> Any:
        try:
            return await asyncio.to_thread(read)
        except (ProfilesUnavailable, WorkError):
            raise  # a workspace that IAM does not know stays the work service's own refusal
        except Exception as exc:
            raise ProfilesUnavailable(NOT_READ) from exc
