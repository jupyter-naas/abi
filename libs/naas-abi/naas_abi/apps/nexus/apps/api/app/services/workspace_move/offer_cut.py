"""What a move does to "<W> access" (``workspace_offer``): pure, no IAM.

Two cuts, both listed in the move's plan before it is made:

- **Ties to the old organization O1** (``cut_from``): the given names inside O1 but
  outside W (``GivenOrgFiles`` of O1, ``GivenGraphs*`` and ``GivenMaps`` naming O1's
  graphs and maps) are dropped, and so are the resources of statements in no section
  that name O1 outside W. What W gives of its own, and of the platform, stays.
- **What the new organization O2 does not offer** (``bounded_by``): "<W> access" is a
  sub-policy of "<O2> access" after the move, so an item of its instance and id
  sections that O2's chain does not name grants nothing there: it is removed. The
  module items follow ``workspace_offer.ceiling_of`` (what the Features settings show
  as the ceiling); the id sections (features, search sources, ontologies, models) are
  met with each policy of the chain written as an allow-list. A chain not written as
  one (a ceiling of an older version) bounds nothing here. Given sections and W's own
  Denies are never bounded by the chain (core "Given statements"): they stay, and so
  does Settings, which no offer switches (``feature_flags.PINNED_FEATURES``). The
  created ontologies W was given (``OfferOntologies``, their IRIs, ``created_ontologies``)
  stay too: the move opens them in O2's access, as giving one does (issue #2295).

Every name here is of the old path: the service writes the result under the new one
(``names.rebased_json``) once IAM moved the container.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.feature_flags import PINNED_FEATURES
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import NOTHING_SID
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    EVERY_MODEL,
    EVERY_ONTOLOGY,
    ID_SECTIONS,
    SECTIONS,
    WHOLE_MODULE,
    _meet,
    _statement_parts,
    _statements_of,
    ceiling_of,
    in_offer_form,
    offer_of,
    offer_section,
    with_offer,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_source import is_created_id
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.port import OfferItem
from naas_abi_core.services.iam.names import within

# The ``Offer`` fields holding absolute names the workspace is given.
GIVEN_NAME_FIELDS = ("graphs_read", "graphs_write", "graphs_all", "graphs_write_all", "maps")


def _item(kind: str, item: tuple[str, str]) -> OfferItem:
    module, name = item
    return OfferItem(kind, f"{module}/{name}" if name != WHOLE_MODULE else f"{module}/*")


def _outside(name: str, organization: str, workspace: str) -> bool:
    """Whether ``name`` (a name or a pattern) sits in ``organization`` but not in
    ``workspace``: a resource of the old organization."""
    return within(name, organization) and not within(name, workspace)


def cut_from(
    document: Any, organization: str | None, workspace: str
) -> tuple[dict[str, Any], tuple[OfferItem, ...]]:
    """``document`` without what names ``organization``'s resources (its container's
    name) outside ``workspace``; what was dropped. ``organization`` None (a workspace
    in none): nothing to cut."""
    statements = _statements_of(document)
    if organization is None:
        return {"version": _version(document), "statements": _plain(statements)}, ()
    from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_of

    dropped: list[OfferItem] = []
    offer = offer_of(document)
    org_id = org_of(organization)
    if offer.org_files is not None and offer.org_files.organization == org_id:
        dropped.append(OfferItem("org_files", offer.org_files.mode))
        offer = replace(offer, org_files=None)
    for field_name in GIVEN_NAME_FIELDS:
        names: frozenset[str] = getattr(offer, field_name)
        gone = sorted(n for n in names if _outside(n, organization, workspace))
        if gone:
            dropped += [OfferItem(field_name, n) for n in gone]
            left_names: dict[str, Any] = {field_name: names - set(gone)}
            offer = replace(offer, **left_names)
    kept_statements: list[dict[str, Any]] = []
    for statement in statements:
        sid, effect, actions, resources = _statement_parts(statement)
        if offer_section(sid) is not None:
            kept_statements.append(_dict(sid, effect, actions, resources))
            continue
        gone = [r for r in resources if _outside(r, organization, workspace)]
        dropped += [OfferItem(sid or "statement", r) for r in gone]
        left = [r for r in resources if r not in gone]
        if left:
            kept_statements.append(_dict(sid, effect, actions, left))
    if not dropped:
        return {"version": _version(document), "statements": _plain(statements)}, ()
    return with_offer({"statements": kept_statements}, offer), tuple(dropped)


def created_ontologies(document: Any) -> frozenset[str]:
    """The created ontologies (IRIs) ``document`` ("<W> access") was given to read: the
    move keeps them and opens them in the new organization's access (issue #2295)."""
    return frozenset(ref for ref in offer_of(document).ontologies if is_created_id(ref))


def bounded_by(document: Any, chain: Sequence[Any]) -> tuple[dict[str, Any], tuple[OfferItem, ...]]:
    """``document`` with its instance and id sections met with ``chain`` (the
    documents of the new parent and of the policies above it, nearest first); what was
    removed."""
    offer = offer_of(document)
    trimmed: list[OfferItem] = []
    ceiling = ceiling_of(chain)
    kept: dict[str, Any] = {}
    if ceiling is not None:
        for kind in SECTIONS:
            items = offer.items(kind)
            met = frozenset(_meet(items, ceiling.items(kind)))
            trimmed += [_item(kind, i) for i in sorted(items - met)]
            kept[kind] = met
    uppers = [d for d in chain if in_offer_form(d)]
    for field_name, (sid, _action, _type) in ID_SECTIONS.items():
        ids = set(offer.ids(field_name))
        # Kept whatever the chain offers, and never named as trimmed: Settings, never an
        # offer switch (``feature_flags.PINNED_FEATURES``), and the created ontologies,
        # which the move opens in the new organization (#2295).
        pinned: set[str] = set()
        if field_name == "features":
            pinned = ids & set(PINNED_FEATURES)
        elif field_name == "ontologies":
            pinned = set(created_ontologies(document))
        for upper in uppers:
            if not _bounds(upper, sid):
                continue
            allowed = offer_of(upper).ids(field_name)
            if (field_name == "models" and EVERY_MODEL in allowed) or (
                field_name == "ontologies" and EVERY_ONTOLOGY in allowed
            ):
                continue
            if field_name == "ontologies" and EVERY_ONTOLOGY in ids:
                # Every file below a parent naming some: the ones it names (#2016).
                ids = (ids - {EVERY_ONTOLOGY}) | set(allowed)
            ids &= allowed
        ids |= pinned
        trimmed += [OfferItem(field_name, i) for i in sorted(offer.ids(field_name) - ids)]
        kept[field_name] = frozenset(ids)
    default_model = offer.default_model
    if default_model is not None and any(_bounds(u, ID_SECTIONS["models"][0]) for u in uppers):
        models = kept.get("models", offer.models)
        if default_model not in models and EVERY_MODEL not in models:
            trimmed.append(OfferItem("default_model", default_model))
            default_model = None
    if not trimmed:
        return {"version": _version(document), "statements": _plain(_statements_of(document))}, ()
    bounded = replace(offer, **kept, default_model=default_model)
    return with_offer(document, bounded), tuple(trimmed)


def next_document(
    document: Any,
    *,
    organization: str | None,
    workspace: str,
    chain: Sequence[Any],
) -> tuple[dict[str, Any], tuple[OfferItem, ...], tuple[OfferItem, ...]]:
    """ "<W> access" after the move (old names): cut from ``organization``, then
    bounded by ``chain``; with what was dropped and what was trimmed."""
    cut, dropped = cut_from(document, organization, workspace)
    bounded, trimmed = bounded_by(cut, chain)
    return bounded, dropped, trimmed


def _bounds(document: Any, sid: str) -> bool:
    """Whether an allow-list of the chain bounds the id section ``sid``: it writes that
    section, or it offers nothing at all (``Nothing``, a new organization's)."""
    sids = {offer_section(_statement_parts(s)[0]) for s in _statements_of(document)}
    names = {_statement_parts(s)[0] for s in _statements_of(document)}
    return sid in sids or NOTHING_SID in names


def _version(document: Any) -> str:
    from naas_abi_core.services.iam.policy import POLICY_VERSION

    if isinstance(document, dict):
        return str(document.get("version") or POLICY_VERSION)
    return str(getattr(document, "version", None) or POLICY_VERSION)


def _dict(sid: Any, effect: str, actions: list[str], resources: list[str]) -> dict[str, Any]:
    return {
        **({"sid": sid} if sid else {}),
        "effect": effect,
        "actions": list(actions),
        "resources": list(resources),
    }


def _plain(statements: Sequence[Any]) -> list[dict[str, Any]]:
    return [_dict(*_statement_parts(s)) for s in statements]


__all__ = ["GIVEN_NAME_FIELDS", "bounded_by", "cut_from", "next_document"]
