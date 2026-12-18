"""Bring the offers IAM holds up to this version's sections, at every start.

An offer ("<W> access", "<O> access", the platform's) is written once and rewritten
when someone changes it: a section's actions changed since (Orchestrations added
``ReadAllWorkflowRuns`` and ``ReadAllPipelineRuns`` to the Workflows and Pipelines
sections, and a Jobs section, ADR ``20261130_workspace_orchestrations``) would
not reach the offers written before, and the ceiling would refuse the new actions.

``upgrade_offers`` rewrites, in place, each offer whose module sections name other
actions than ``SECTIONS`` does, or that offers a module's workflows or pipelines
whole but not its jobs (a shared module offered whole offers every item of it). What
each offers is kept; an offer that is up to date is not written. Idempotent.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    SECTIONS,
    WHOLE_MODULE,
    Offer,
    in_offer_form,
    offer_of,
    offer_section,
    with_offer,
)
from naas_abi_core.services.iam import module_scopes

_log = logging.getLogger(__name__)

# Each module section's sid and the actions this version writes in it.
_ACTIONS_OF_SID = {
    sid: sorted(f"{module_scopes.SERVICE}:{a}" for a in actions)
    for sid, actions in SECTIONS.values()
}


def _statements(document: Any) -> list[dict[str, Any]]:
    raw = document.to_dict() if hasattr(document, "to_dict") else document
    return [s for s in (raw or {}).get("statements") or () if isinstance(s, dict)]


def _whole_runnables(offer: Offer) -> set[tuple[str, str]]:
    """The modules whose workflows or pipelines the offer names whole."""
    return {
        item
        for kind in ("workflows", "pipelines")
        for item in offer.items(kind)
        if item[1] == WHOLE_MODULE
    }


def upgraded(document: Any) -> Offer | None:
    """The offer ``document`` should hold now, or None when it is up to date (or is
    no allow-list this module wrote: the access migration's)."""
    if not in_offer_form(document):
        return None
    stale = False
    for statement in _statements(document):
        base = offer_section(statement.get("sid"))
        wanted = _ACTIONS_OF_SID.get(base or "")
        if wanted is not None and sorted(statement.get("actions") or ()) != wanted:
            stale = True
    offer = offer_of(document)
    missing = _whole_runnables(offer) - set(offer.jobs)
    if not stale and not missing:
        return None
    return replace(offer, jobs=frozenset(offer.jobs | missing))


def upgrade_offers(iam: Any, *, pages: Callable[..., list[Any]] | None = None) -> int:
    """Rewrite every offer ``upgraded`` finds stale; how many were. As the caller's
    account (``api`` at start). One that fails is logged and left for the next start."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.levels import _pages

    done = 0
    for policy in (pages or _pages)(iam.list_policies):
        wanted = upgraded(policy.document)
        if wanted is None:
            continue
        try:
            iam.update_policy(
                policy.id,
                expected_revision=policy.revision,
                document=with_offer(policy.document, wanted),
            )
            done += 1
        except Exception:  # noqa: BLE001 - the next start tries again
            _log.exception(f"The offer {policy.id} ({policy.name}) could not be upgraded")
    if done:
        from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

        AUTHZ.forget_offers()
    return done
