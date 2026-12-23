"""A new ontology given at creation: the "Access" section of the create form (#1718,
ADR ``20261202_ontology_created_as_named_graph``).

An ontology a workspace reads is one its offer names (``OfferOntologies``, by ref; a
created ontology's ref is its IRI). So a new one is given:

- to the creating workspace, always: its people read it within their level, its writers
  add classes and properties to it;
- to another workspace, to read (``OfferOntologies`` of its offer);
- to the organization, to read: every workspace of it, the ones made later too
  (``OfferOntologiesOrg``).

Each target was decided for the caller first (``workspaces/access_targets``), the same
decisions as for a graph. The offers are written by Nexus (``FeatureAccessService.
give_ontology``): nobody holds a new ontology's ref yet, so IAM's "grant only what you
hold" cannot decide it. Nothing is half done: a grant that fails takes back the ones
written before it, and the caller of ``share_new_ontology`` discards the ontology.

An imported ontology is given the same way, to its workspace (#2199). A deleted one is
taken out of every workspace's offer first (``withdraw_ontology``).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.feature_access.runtime import (
    get_feature_access_service,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.access_targets import AccessTarget
from naas_abi_core import logger


async def _give(offers: Any, user: Any, ref: str, target: AccessTarget) -> None:
    if target.kind == "organization":
        await offers.share_ontology_with_organization(user, target.id, ref)
    else:
        await offers.give_ontology(user, target.id, ref)


async def _take(offers: Any, user: Any, ref: str, target: AccessTarget) -> None:
    if target.kind == "organization":
        await offers.share_ontology_with_organization(user, target.id, ref, shared=False)
    else:
        await offers.take_ontology(user, target.id, ref)


async def share_new_ontology(
    user: Any,
    workspace_id: str,
    iri: str,
    targets: Sequence[AccessTarget],
    *,
    offers: Any = None,
) -> list[AccessTarget]:
    """Give the ontology ``iri`` to its workspace and to each of ``targets`` (already
    authorized). On a failure, the grants written are taken back and the error is
    raised. Answers the targets given, the creating workspace first."""
    offers = offers or get_feature_access_service()
    wanted = [AccessTarget("workspace", workspace_id), *targets]
    done: list[AccessTarget] = []
    try:
        for target in wanted:
            await _give(offers, user, iri, target)
            done.append(target)
    except Exception:
        for target in reversed(done):
            try:
                await _take(offers, user, iri, target)
            except Exception:  # noqa: BLE001 - the first error is the one said
                logger.exception(f"Taking back {iri} from {target} after a failed share")
        raise
    return done


async def withdraw_ontology(user: Any, iri: str, *, offers: Any = None) -> list[str]:
    """Take the ontology ``iri`` out of every workspace that reads it, given or shared by
    its organization: it is being deleted (#2199). Answers the workspaces' containers."""
    offers = offers or get_feature_access_service()
    return await offers.withdraw_ontology(user, iri)


async def restore_lost_ontologies(
    service: Any, *, offers: Any = None, memberships: Any = None
) -> list[str]:
    """Bring back the registry entries a platform rebuild removed before #2199
    (``OntologyService.lost_ontologies``): each in the workspace that made it, which its
    offer still gives it. Several workspaces give it (it was given to others): the one
    its creator is a member of. None, or still several: left out, and said in the log
    for an administrator. Answers the IRIs restored."""
    if memberships is None:
        from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS

        memberships = MEMBERSHIPS
    offers = offers or get_feature_access_service()
    restored: list[str] = []
    for entry in await service.lost_ontologies():
        holders = await offers.ontology_holders(entry.iri)
        if len(holders) > 1 and entry.creator:
            own = {workspace for _org, workspace in await memberships.workspaces_of(entry.creator)}
            holders = [workspace for workspace in holders if workspace in own]
        if len(holders) != 1:
            logger.warning(
                f"Ontology {entry.iri} lost its catalog entry and was not restored: "
                f"no single workspace made it ({holders or 'none gives it'})"
            )
            continue
        await service.restore_entry(entry, holders[0])
        restored.append(entry.iri)
    if restored:
        logger.info(f"Ontologies restored to their workspace's catalog: {restored}")
    return restored


__all__ = ["restore_lost_ontologies", "share_new_ontology", "withdraw_ontology"]
