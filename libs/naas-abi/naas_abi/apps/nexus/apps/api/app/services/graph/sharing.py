"""A new graph given at creation: the "Access" section of the create form
(``workspaces/access_targets``, ADR ``20261202_graph_shared_with_organization``).

The targets were decided for the caller first (``authorize_targets``). Each grant is
then written as the caller, where IAM's "grant only what you hold" applies too:

- another workspace: its offer gives the graph to read (``GivenGraphs``) and, for
  ``write``, to write (``GivenGraphsWrite``), within each person's level there;
- the organization: the offer of each of its workspaces gives it to read
  (``GivenGraphsOrg``), and a workspace made later starts with it.

The graph is named as IAM placed it (in the creating workspace). Nothing is half done:
a grant that fails takes back the ones written before it, and the caller of
``share_new_graph`` discards the graph.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.feature_access.runtime import (
    get_feature_access_service,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary import graph_iam
from naas_abi.apps.nexus.apps.api.app.services.workspaces.access_targets import AccessTarget
from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account


def _placed_name(iri: str) -> str:
    with as_service_account("api"):
        return graph_iam.graph_name(iri)


async def _give(offers: Any, user: Any, name: str, target: AccessTarget) -> None:
    if target.kind == "organization":
        await offers.share_graph_with_organization(user, target.id, name)
    else:
        await offers.give_graph(user, target.id, name, write=target.access == "write")


async def _take(offers: Any, user: Any, name: str, target: AccessTarget) -> None:
    if target.kind == "organization":
        await offers.share_graph_with_organization(user, target.id, name, shared=False)
    else:
        await offers.take_graph(user, target.id, name)


async def share_new_graph(
    user: Any, iri: str, targets: Sequence[AccessTarget], *, offers: Any = None
) -> list[AccessTarget]:
    """Give the graph ``iri`` to each of ``targets`` (already authorized), as ``user``.
    On a failure, the grants written are taken back and the error is raised."""
    if not targets:
        return []
    offers = offers or get_feature_access_service()
    name = await asyncio.to_thread(_placed_name, iri)
    done: list[AccessTarget] = []
    try:
        for target in targets:
            await _give(offers, user, name, target)
            done.append(target)
    except Exception:
        for target in reversed(done):
            try:
                await _take(offers, user, name, target)
            except Exception:  # noqa: BLE001 - the first error is the one said
                logger.exception(f"Taking back {iri} from {target} after a failed share")
        raise
    return done


__all__ = ["share_new_graph"]
