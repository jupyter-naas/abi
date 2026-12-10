"""The workspaces' offers, for the core ``agent_session`` service (its
``OfferCheck`` port): Nexus registers it at start.

The service asks with a session's container, the container of its start call,
at a start, at a resume, and at each prompt. That container is a workspace's,
or a work project's in a workspace (``.../nexus:workspace/W/work:project/P``: a
work run's session), whose workspace's offer applies:

* the feature ``agent_session`` is offered when the deployment enables it
  (``feature_exists``) and the workspace's offer ("<W> access") names it, or
  the workspace has no allow-list yet (nothing narrows it);
* a model is offered when the offer's Models section names it, or names
  every model (``workspace_models.models_of``).

Outside a workspace, and in any other container, nothing is offered.

``caller_may_use``: the caller's own use of the feature, ``nexus:UseFeature`` on
the workspace's ``nexus:feature/agent_session``, as the call's context gives the
caller. The service asks it at a start, a resume, a prompt and an answer, so
that a level or a Deny that keeps someone from the feature holds for every
caller of the service (a work run's start, a call over NATS), not only for the
agent session routes, which check it too.

``logins_offered``: people's own logins (the feature ``agent_session_logins``).
With no container, whether the platform offers it (``feature_exists``): adding a
login checks it, as logins are a person's own. With a container, whether the
workspace's offer names it too, and whether each offer above it (its
organisation's, the platform's) still offers it there, as the Features page says
"offered": an organisation that turns it off stops its members' logins in each of
its workspaces, even one whose own offer still names it. A login has no IAM check
of its own in the workspace (it is a person's, at the platform), so this check is
the one that bounds it.

The offer is read on Nexus's loop, where its database sessions live, from the
service's worker thread, which waits. An offer this cannot read raises: the
service then refuses (it fails closed).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import authz, runtime
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    SERVICE,
    WORKSPACE,
    is_workspace_container,
    nexus_resource,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_models import models_of
from naas_abi_core.services.agent_session.ProfilePorts import OfferCheck
from naas_abi_core.services.iam import names as core_names

FEATURE = "agent_session"
LOGINS_FEATURE = "agent_session_logins"
# How long the service waits for a workspace's offer before it refuses.
READ_SECONDS = 10.0
USE_FEATURE = "nexus:UseFeature"
# The containers in a workspace whose sessions use the workspace's offer: a work project.
NESTED = frozenset({("work", "project")})


def workspace_container_of(container: str | None) -> str | None:
    """The container of the workspace whose offer applies to ``container``: the
    workspace's own, or the workspace of a work project in it. None for any other
    container (a scope below one, an organization, the platform): nothing is
    offered there."""
    if not container:
        return None
    if is_workspace_container(container):
        return container
    if core_names.is_below(container):
        return None
    try:
        steps = core_names.parse_container(container)
    except (TypeError, ValueError):
        return None
    at = next(
        (
            i
            for i in range(len(steps) - 1, -1, -1)
            if (steps[i].service, steps[i].type) == (SERVICE, WORKSPACE)
        ),
        None,
    )
    if at is None or at == len(steps) - 1:
        return None
    if any((step.service, step.type) not in NESTED for step in steps[at + 1 :]):
        return None
    workspace = core_names.PLATFORM
    for step in steps[: at + 1]:
        workspace = core_names.container_name(step.service, step.type, step.value, parent=workspace)
    return workspace if is_workspace_container(workspace) else None


class OfferNotReadError(RuntimeError):
    """The offer could not be read: the service refuses."""


class WorkspaceOfferCheck(OfferCheck):
    """``OfferCheck`` on the workspaces' offers, read on ``loop``."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def _read(self, container: str, cache: dict[str, tuple[Any, float]], read: Any) -> Any:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            # On the loop's own thread a wait would block it: the cached value only.
            # An expired entry is not read: the offer may have changed since.
            cached = cache.get(container)
            if cached is None or cached[1] <= time.monotonic():
                raise OfferNotReadError(f"The offer of {container} is not read yet")
            return cached[0]
        future = asyncio.run_coroutine_threadsafe(read(container), self._loop)
        return future.result(READ_SECONDS)

    def _offer(self, container: str) -> Any:
        return self._read(container, authz.AUTHZ._offers, authz.AUTHZ.offer_of)

    def _ceiling(self, container: str) -> Any:
        return self._read(container, authz.AUTHZ._ceilings, authz.AUTHZ.ceiling_of)

    def feature_offered(self, container: str | None) -> bool:
        workspace = workspace_container_of(container)
        if not authz.feature_exists(FEATURE) or workspace is None:
            return False
        offer = self._offer(workspace)
        return offer is None or FEATURE in offer.features

    def model_offered(self, container: str | None, model: str) -> bool:
        workspace = workspace_container_of(container)
        if workspace is None:
            return False
        return models_of(self._offer(workspace)).allows(model)

    def default_model(self, container: str | None) -> str | None:
        workspace = workspace_container_of(container)
        if workspace is None:
            return None
        return models_of(self._offer(workspace)).default

    def logins_offered(self, container: str | None) -> bool:
        if not authz.feature_exists(LOGINS_FEATURE):
            return False
        if container is None:
            return True
        workspace = workspace_container_of(container)
        if workspace is None:
            return False
        offer = self._offer(workspace)
        if offer is not None and LOGINS_FEATURE not in offer.features:
            return False
        # What the workspace names, its organisation (or the platform) may no
        # longer offer: the Features page's "offered" (``feature_access.service``).
        from naas_abi.apps.nexus.apps.api.app.services.feature_access.service import offered

        ceiling = list(self._ceiling(workspace))
        resource = nexus_resource("feature", container=workspace, id=LOGINS_FEATURE)
        return not ceiling or offered(ceiling, resource, workspace)

    def caller_may_use(self, container: str | None) -> bool:
        """Whether the call's caller may use the feature in the workspace of
        ``container`` (IAM, as the call's context: a person through ``api``)."""
        workspace = workspace_container_of(container)
        if not authz.feature_exists(FEATURE) or workspace is None:
            return False
        switch = nexus_resource("feature", container=workspace, id=FEATURE)
        return bool(runtime.iam().authorize(USE_FEATURE, switch).allowed)


NOT_SERVING = (
    "services.agent_session needs the Nexus API to be the serving engine in NATS "
    "mode (nats.engine.role: serve, or ABI_ENGINE_ROLE=serve): the serving engine "
    "checks each workspace's offer, and only Nexus can read it. This API is a NATS "
    "client of another engine. Make the API the serving engine, or remove "
    "services.agent_session."
)


def install(service: Any, loop: asyncio.AbstractEventLoop, *, offer_check: bool = True) -> None:
    """Register the check with the in-process ``agent_session`` service: the
    serving engine's, or a standby's (it holds the owner's service from its load,
    so the check is there when it takes the lease).

    A service over NATS means this API is a client of another engine, which
    cannot read the offers: with the offer check on, Nexus refuses to start
    (``NOT_SERVING``) rather than serve sessions that are all refused."""
    register = getattr(service, "register_offer_check", None)
    if callable(register):
        register(WorkspaceOfferCheck(loop))
    elif offer_check:
        raise RuntimeError(NOT_SERVING)


__all__ = [
    "FEATURE",
    "LOGINS_FEATURE",
    "NOT_SERVING",
    "OfferNotReadError",
    "WorkspaceOfferCheck",
    "install",
    "workspace_container_of",
]
