"""The workspaces' offers, for the core ``agent_session`` service (its
``OfferCheck`` port): Nexus registers it at start.

The service asks with a session's container, the container of its start call,
at a start, at a resume, and at each prompt:

* the feature ``agent_session`` is offered when the deployment enables it
  (``feature_exists``) and the workspace's offer ("<W> access") names it, or
  the workspace has no allow-list yet (nothing narrows it);
* a model is offered when the offer's Models section names it, or names
  every model (``workspace_models.models_of``).

Outside a workspace, nothing is offered. The routes check the caller's own use
of the feature (``nexus:UseFeature``) on top of this, at each call.

The offer is read on Nexus's loop, where its database sessions live, from the
service's worker thread, which waits. An offer this cannot read raises: the
service then refuses (it fails closed).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.names import is_workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_models import models_of
from naas_abi_core.services.agent_session.ProfilePorts import OfferCheck

FEATURE = "agent_session"
# How long the service waits for a workspace's offer before it refuses.
READ_SECONDS = 10.0


class OfferNotReadError(RuntimeError):
    """The offer could not be read: the service refuses."""


class WorkspaceOfferCheck(OfferCheck):
    """``OfferCheck`` on the workspaces' offers, read on ``loop``."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def _offer(self, container: str) -> Any:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            # On the loop's own thread a wait would block it: the cached offer only.
            # An expired entry is not read: the offer may have changed since.
            cached = authz.AUTHZ._offers.get(container)
            if cached is None or cached[1] <= time.monotonic():
                raise OfferNotReadError(f"The offer of {container} is not read yet")
            return cached[0]
        future = asyncio.run_coroutine_threadsafe(authz.AUTHZ.offer_of(container), self._loop)
        return future.result(READ_SECONDS)

    @staticmethod
    def _in_workspace(container: str | None) -> bool:
        return bool(container) and is_workspace_container(container or "")

    def feature_offered(self, container: str | None) -> bool:
        if not authz.feature_exists(FEATURE) or not self._in_workspace(container):
            return False
        offer = self._offer(container or "")
        return offer is None or FEATURE in offer.features

    def model_offered(self, container: str | None, model: str) -> bool:
        if not self._in_workspace(container):
            return False
        return models_of(self._offer(container or "")).allows(model)

    def default_model(self, container: str | None) -> str | None:
        if not self._in_workspace(container):
            return None
        return models_of(self._offer(container or "")).default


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


__all__ = ["FEATURE", "NOT_SERVING", "OfferNotReadError", "WorkspaceOfferCheck", "install"]
