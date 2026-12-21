"""Each organization's access as an allow-list, once (``organization_allow_lists_v1``,
issue #2137).

The access move (``access_model_v1``) converted each workspace's "<W> access" from the
ceiling of an older version (a wildcard and its Denies) into an allow-list
(``access_model.convert_ceiling``), but gave an organization's "<O> access" only the offer
sections its workspaces chose (``offer_features``), keeping its wildcards: ``Modules``
(``${scope}/module:agent/*``, ``module:app/*``...) and ``Features``
(``${scope}/nexus:feature/*``). ``organization_access_v2`` then gave each organization that
policy in place, wildcards included. Such a policy narrows nothing, so Organization settings
› Features could not switch anything in it (``feature_access.is_allow_list``,
``NotAnAllowListError``), and no later move converted it.

This move does, for each organization recorded (``container_defaults``) whose "<O> access"
is no allow-list (``feature_access.is_allow_list``):

- **What its wildcards allowed, item by item** (``access_model.ceiling_offer``, as the
  workspaces' were converted): a module type's wildcard becomes every module of that type
  the deployment has (``Universe``: what the engine lists, what IAM's policies name, and
  what the organization's workspaces offer, so that every one of them still offers only
  what its organization allows), as whole modules; the features' wildcard every enabled
  feature of the deployment and every feature its workspaces offer.
- **And what its workspaces offer of the modules**: the older ceiling had no wildcard for
  a module type added since (``module:job``), while a move that widened a workspace's offer
  left its organization alone, as if it allowed everything (``container_defaults.widen_offer``
  leaves a ceiling to this conversion). Such an item, offered and refused by the
  organization's bound, is allowed now, as the move meant.
- **Minus what it denied**: a Deny of a module item takes that item out, of the expansion
  and of the module sections it already held (a whole module a Deny reaches in part is
  named item by item, the denied one left out). The Denies are then gone: the allow-list
  says it.
- **Everything else kept as it is**: its other offer sections (models, search sources,
  ontology files, graphs, maps, datasets, vectors, files), the access level caps and grants
  (``access_levels``), the every-file statement of the ontologies (``ontologies_offer``). A
  module's declared actions (``Actions<service>``) are no part of an offer: dropped and
  named in the report, as the access move did for the workspaces.

Nobody loses access: the organization allows what it allowed of every item the deployment
has, and each of its workspaces still offers what it offered. An item a module adds later is
not in the allow-list (its whole module is): that is what an allow-list is, and the
organization's admins or the platform admin add it in Organization settings.

A statement of a shape no older version wrote (a Deny of every module of a type, of a
feature, an Allow on anything else) stops that organization's conversion, and so does a
whole module it denies in part whose other items the deployment does not name (a remote
module whose worker is not seen yet, ``NotNamedError``: converted, the module would be gone
whole, issue #2055's lesson). The organization is left as it was, named in the log, and
retried at the next start, up to ``MAX_ATTEMPTS`` starts: then the move is recorded with it
``pending`` and a warning (its access still allows everything, its Features page says so).
The move is recorded in ``iam_migrations`` once nothing failed. A recorded access policy IAM
no longer has is named (``missing``) and skipped. What each organization gained in its allow-list,
what was dropped, is logged and recorded. ``dry_run`` writes nothing
(``abi iam migrate-org-access --dry-run``). As ``api``. Idempotent: an allow-list is left
alone. It runs last of the start's offer moves (``main._offer_moves``), after
``organization_access`` (one "<O> access" per organization, its own) and
``organization_refusals`` (which reads the Denies this takes out).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import offer_moves
from naas_abi.apps.nexus.apps.api.app.services.iam.access_model import (
    AccessModelStop,
    Universe,
    _module_pattern,
    ceiling_offer,
    engine_universe,
    named_universe,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    NOTHING_SID,
    enabled_features,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    is_org_container,
    is_workspace_container,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.ontologies_offer import EVERY_FILE_SID
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    SECTIONS,
    WHOLE_MODULE,
    Item,
    Offer,
    offer_of,
    offer_section,
    offer_statements,
    with_offer,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.IAMPorts import IAMNotFoundError, ResourceNotFoundError
from naas_abi_core.services.iam.policy import POLICY_VERSION
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

MIGRATION_NAME = "organization_allow_lists_v1"
# Its starts that left an organization failed (``{"attempts": n}``), until it is recorded.
ATTEMPTS_NAME = f"{MIGRATION_NAME}.attempts"
# The starts it retries a failed organization before it is recorded with it pending.
MAX_ATTEMPTS = 5
# The module sections, whose items a Deny of the older ceiling may name.
_MODULE_SIDS = frozenset(sid for sid, _actions in SECTIONS.values())


class NotNamedError(AccessModelStop):
    """A whole module its access allowed (a wildcard, or the module named whole) and denied
    in part, none of whose other items the deployment names: converted, the module would be
    gone whole, and with it every item the Deny left allowed. The organization is left as it
    was until a start that lists the module (its worker seen)."""


@dataclass(frozen=True)
class Conversion:
    """An organization's access as an allow-list: its document, and what it names now that
    its sections did not (``added``: by section, ``module/name``, ``module/*`` for a whole
    module, or the feature's key), what of it was dropped (a module's declared actions) and
    what its Denies took out of the module sections it held (``denied``)."""

    document: dict[str, Any]
    added: dict[str, list[str]]
    dropped: list[str]
    denied: dict[str, list[str]]


@dataclass
class Report:
    dry_run: bool = False
    # ``{organization container: what it gained in its sections, what was dropped}``.
    converted: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Organizations whose access was an allow-list already.
    kept: list[str] = field(default_factory=list)
    # ``{organization container: why it was not converted}``: retried at the next start.
    failed: dict[str, str] = field(default_factory=dict)
    # ``{organization container: its recorded access policy}`` IAM no longer has: nothing
    # to convert, named.
    missing: dict[str, str] = field(default_factory=dict)
    # Recorded after ``MAX_ATTEMPTS`` starts with these still failed (``failed``'s).
    pending: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "converted": dict(sorted(self.converted.items())),
            "kept": sorted(self.kept),
            "failed": dict(sorted(self.failed.items())),
            "missing": dict(sorted(self.missing.items())),
            "pending": dict(sorted(self.pending.items())),
        }

    def lines(self) -> list[str]:
        """The report, one line per organization and section, for a person."""
        title = "Organization allow-lists" + (" (dry run)" if self.dry_run else "")
        out = [
            f"{title}: {len(self.converted)} converted, {len(self.kept)} already allow-lists, "
            f"{len(self.failed)} failed"
        ]
        for container, done in sorted(self.converted.items()):
            out.append(f"{done.get('policy') or container} ({container})")
            for section, names in sorted((done.get("added") or {}).items()):
                out.append(f"  + {section} ({len(names)}): {', '.join(names)}")
            for section, names in sorted((done.get("denied") or {}).items()):
                out.append(f"  - {section}, denied ({len(names)}): {', '.join(names)}")
            for what in done.get("dropped") or ():
                out.append(f"  dropped: {what}")
        for container, why in sorted(self.failed.items()):
            out.append(f"Not converted: {container}: {why}")
        for container, policy_id in sorted(self.missing.items()):
            out.append(f"No access policy in IAM: {container} records {policy_id}")
        return out


# -- one document ---------------------------------------------------------------------


def _as_dict(document: Any) -> dict[str, Any]:
    return document.to_dict() if hasattr(document, "to_dict") else dict(document)


def _statements(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [dict(s) for s in document.get("statements") or []]


def _set_aside(sid: Any) -> bool:
    """A statement an allow-list holds beside its offer sections, kept as it is: the
    access levels' caps and grants, the every-file statement of the ontologies."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.access_levels import (
        CAP_SID,
        GRANT_SID,
    )

    if not isinstance(sid, str):
        return False
    return sid == EVERY_FILE_SID or sid.rstrip("0123456789") in (CAP_SID, GRANT_SID)


def _older(statement: Mapping[str, Any]) -> bool:
    """A statement of the older ceiling: in no offer section, neither the ``Nothing``
    placeholder nor set aside (``_set_aside``)."""
    sid = statement.get("sid")
    return offer_section(sid) is None and sid != NOTHING_SID and not _set_aside(sid)


def _named(items: Iterable[Item]) -> list[str]:
    return sorted(f"{module}/{name}" for module, name in items)


def is_allow_list(document: Any) -> bool:
    """``feature_access.is_allow_list``: what Organization settings can switch."""
    from naas_abi.apps.nexus.apps.api.app.services.feature_access.service import (
        is_allow_list as allow_list,
    )

    return allow_list(document)


def _unnamed(
    statements: Sequence[Mapping[str, Any]], universe: Universe, offer: Offer
) -> list[str]:
    """``kind of module`` for each whole module ``statements`` allow and deny in part that
    ``offer``, the conversion, keeps nothing of: the deployment names none of its other
    items (``NotNamedError``)."""
    whole: dict[str, set[str]] = {kind: set() for kind in SECTIONS}
    denied: dict[str, set[str]] = {kind: set() for kind in SECTIONS}
    for statement in statements:
        effect = statement.get("effect")
        for resource in statement.get("resources") or ():
            found = _module_pattern(resource)
            if found is None:
                continue
            kind, module, name = found
            for each in list(SECTIONS) if kind == "*" else [kind]:
                if effect == "Allow" and module == "*":
                    whole[each] |= universe.modules(each)
                elif effect == "Allow" and name == WHOLE_MODULE:
                    whole[each].add(module)
                elif effect == "Deny" and module != "*" and name != WHOLE_MODULE:
                    denied[each].add(module)
    return sorted(
        f"{kind} of {module}"
        for kind in SECTIONS
        for module in denied[kind] & whole[kind]
        if not any(item[0] == module for item in offer.items(kind))
    )


def convert(
    document: Any,
    *,
    universe: Universe,
    features: Iterable[str],
    offered: Offer | None = None,
) -> Conversion | None:
    """``document``, an organization's access, as an allow-list; None when it is one
    already. ``universe``: the module items its wildcards stood for; ``features``: what its
    features' wildcard stood for; ``offered``: what its workspaces offer, whose module
    items it allows too (its Denies taking theirs out). ``AccessModelStop`` on a statement of
    a shape no older version wrote, or a result that is no allow-list; ``NotNamedError`` when a whole module
    denied in part would be gone whole. Pure."""
    features = tuple(features)  # read by two expansions
    raw = _as_dict(document)
    if is_allow_list(raw):
        return None
    statements = _statements(raw)
    older = [s for s in statements if _older(s)]
    # Its module sections are read as plain Allows beside the wildcards, so that a Deny of
    # the older ceiling takes its items out of them too (IAM let the Deny win over both).
    held_modules = [
        {k: v for k, v in s.items() if k != "sid"}
        for s in statements
        if offer_section(s.get("sid")) in _MODULE_SIDS and s.get("effect") == "Allow"
    ]
    # What its workspaces offer of the modules that this reading leaves out, read as plain
    # Allows too: a module type the older ceiling had no wildcard for (jobs) was widened in
    # its workspaces alone. Its Denies still take theirs out.
    base, _dropped = ceiling_offer(
        {"statements": [*older, *held_modules]}, universe=universe, features=features
    )
    outside = (
        Offer(
            **{
                kind: frozenset(i for i in offered.items(kind) if not base.offers(kind, *i))
                for kind in SECTIONS
            }
        )
        if offered
        else Offer()
    )
    workspaces_modules = [
        {k: v for k, v in s.items() if k != "sid"}
        for s in offer_statements(outside)
        if offer_section(s.get("sid")) in _MODULE_SIDS and s.get("effect") == "Allow"
    ]
    reading = [*older, *held_modules, *workspaces_modules]
    expanded, dropped = ceiling_offer({"statements": reading}, universe=universe, features=features)
    unnamed = _unnamed(reading, universe, expanded)
    if unnamed:
        raise NotNamedError(
            f"it allows {', '.join(unnamed)} but for what it denies, and the deployment names "
            "none of the rest (a module whose worker is not seen yet): converted, the module "
            "would be gone whole"
        )
    held = offer_of(raw)
    offer: Offer = replace(
        held,
        **{kind: expanded.items(kind) for kind in SECTIONS},
        features=frozenset(held.features | expanded.features),
    )
    kept = {
        "version": raw.get("version") or POLICY_VERSION,
        "statements": [s for s in statements if not _older(s)],
    }
    converted = with_offer(kept, offer)
    if not is_allow_list(converted):
        raise AccessModelStop("the converted access is no allow-list")
    added: dict[str, list[str]] = {}
    denied: dict[str, list[str]] = {}
    for kind in SECTIONS:
        new = _named(set(offer.items(kind)) - set(held.items(kind)))
        if new:
            added[kind] = new
        gone = _named(set(held.items(kind)) - set(offer.items(kind)))
        if gone:
            denied[kind] = gone
    new_features = sorted(set(offer.features) - set(held.features))
    if new_features:
        added["features"] = new_features
    return Conversion(converted, added, list(dropped), denied)


# -- in IAM ---------------------------------------------------------------------------


def _workspaces_of(org: str, policies: Mapping[str, str]) -> list[str]:
    """The access policies of ``org``'s workspaces, among ``policies``."""
    return [
        policy_id
        for container, policy_id in sorted(policies.items())
        if is_workspace_container(container) and container.startswith(org + "/")
    ]


def offered_by(iam: Any, policy_ids: Sequence[str]) -> Offer:
    """What the policies ``policy_ids`` (workspaces' access) offer together. One that is
    gone is skipped. As the caller."""
    total = Offer()
    for policy_id in policy_ids:
        try:
            total = total.merged(offer_of(iam.get_policy(policy_id).document))
        except (IAMNotFoundError, ResourceNotFoundError):
            continue
    return total


def _universe_of(offer: Offer) -> Universe:
    return Universe(**{kind: frozenset(offer.items(kind)) for kind in SECTIONS})


def pending(iam: Any, policies: Mapping[str, str]) -> dict[str, Any]:
    """``{organization container: its access policy}`` of each organization whose access is
    no allow-list, among ``policies`` (``offer_moves.access_policies``). As ``api``."""
    found: dict[str, Any] = {}
    with as_service_account("api"):
        for container, policy_id in sorted(policies.items()):
            if not is_org_container(container):
                continue
            try:
                policy = iam.get_policy(policy_id)
            except (IAMNotFoundError, ResourceNotFoundError):
                continue
            if not is_allow_list(policy.document):
                found[container] = policy
    return found


def apply(
    iam: Any,
    policies: Mapping[str, str],
    *,
    universe: Universe,
    features: Iterable[str],
    dry_run: bool = False,
) -> Report:
    """Each organization's access among ``policies`` (``{container: access policy}``, the
    organizations' and their workspaces') as an allow-list (``convert``), expanded over
    ``universe`` and what its workspaces offer, its features' wildcard over ``features`` and
    its workspaces' features. Written unless ``dry_run``. As ``api``."""
    report = Report(dry_run=dry_run)
    deployment_features = tuple(features)
    with as_service_account("api"):
        for container, policy_id in sorted(policies.items()):
            if not is_org_container(container):
                continue
            try:
                try:
                    policy = iam.get_policy(policy_id)
                except (IAMNotFoundError, ResourceNotFoundError):
                    logger.warning(f"{container}: its access policy {policy_id} is not in IAM")
                    report.missing[container] = policy_id
                    continue
                if is_allow_list(policy.document):
                    report.kept.append(container)
                    continue
                workspaces = offered_by(iam, _workspaces_of(container, policies))
                conversion = convert(
                    policy.document,
                    universe=universe.merged(_universe_of(workspaces)),
                    features=(*deployment_features, *sorted(workspaces.features)),
                    offered=workspaces,
                )
                if conversion is None:  # pragma: no cover - read as an allow-list above
                    report.kept.append(container)
                    continue
                if not dry_run:
                    iam.update_policy(
                        policy.id, expected_revision=policy.revision, document=conversion.document
                    )
                report.converted[container] = {
                    "policy": str(policy.name),
                    "added": conversion.added,
                    "denied": conversion.denied,
                    "dropped": conversion.dropped,
                }
            except Exception as exc:  # noqa: BLE001 - left as it was, retried at the next start
                logger.exception(f"{container}: its access is not an allow-list yet")
                report.failed[container] = str(exc)
    return report


def _summary(done: Mapping[str, Any]) -> str:
    added = done.get("added") or {}
    parts = [f"{len(names)} {section}" for section, names in sorted(added.items())]
    denied = done.get("denied") or {}
    parts += [f"{len(names)} {section} denied out" for section, names in sorted(denied.items())]
    if done.get("dropped"):
        parts.append(f"dropped {len(done['dropped'])} statements of declared actions")
    return ", ".join(parts) or "nothing added"


# -- the database ---------------------------------------------------------------------


async def deployment_universe(iam: Any) -> Universe:
    """The module items the deployment has: what the engine lists and what IAM's policies
    name (``access_model``)."""
    named = await run_in_threadpool(lambda: _as_engine(lambda: named_universe(iam)))
    return (await engine_universe()).merged(named)


def _as_engine(work: Any) -> Any:
    with as_service_account("engine"):
        return work()


async def migrate(
    db: AsyncSession,
    iam: Any,
    *,
    dry_run: bool = False,
    universe: Universe | None = None,
    features: Iterable[str] | None = None,
) -> Report | None:
    """Once: each organization's access as an allow-list. None when recorded. Not recorded
    while an organization failed, retried at the next start. ``dry_run``: the report alone,
    nothing written or recorded. ``universe`` and ``features`` default to the deployment's
    (the engine's and IAM's module items, ``enabled_features``)."""
    if not dry_run and await offer_moves.recorded(db, MIGRATION_NAME):
        return None
    policies = await offer_moves.access_policies(db)
    report = Report(dry_run=dry_run)
    if await run_in_threadpool(pending, iam, policies):
        if universe is None:
            universe = await deployment_universe(iam)
        if features is None:
            features = enabled_features()
        report = await run_in_threadpool(
            lambda: apply(iam, policies, universe=universe, features=features, dry_run=dry_run)
        )
    else:
        report.kept = sorted(c for c in policies if is_org_container(c))
    for container, done in sorted(report.converted.items()):
        logger.info(
            "Organization allow-lists%s: %s (%s) converted: %s",
            " (dry run)" if dry_run else "",
            done.get("policy"),
            container,
            _summary(done),
        )
    if dry_run:
        return report
    if report.converted:
        from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

        AUTHZ.forget_offers()  # an organization's offer is read from its access again
    if report.failed:
        attempts = int((await offer_moves.report_of(db, ATTEMPTS_NAME) or {}).get("attempts", 0))
        attempts += 1
        if attempts < MAX_ATTEMPTS:
            await offer_moves.rewrite(db, ATTEMPTS_NAME, {"attempts": attempts})
            logger.warning(
                "Organization allow-lists: %d organizations not converted yet (attempt %d of "
                "%d, next start): %s",
                len(report.failed),
                attempts,
                MAX_ATTEMPTS,
                report.failed,
            )
            return report
        report.pending = dict(report.failed)
        logger.warning(
            "Organization allow-lists: recorded after %d starts with %d organizations still "
            "in an older form, left to the platform admin (a module denied in part the "
            "deployment never listed, or a shape no older version wrote): %s",
            attempts,
            len(report.pending),
            report.pending,
        )
    await offer_moves.record(db, MIGRATION_NAME, report.to_dict())
    logger.info(
        "Organization allow-lists: %d converted, %d already allow-lists",
        len(report.converted),
        len(report.kept),
    )
    return report


async def migrate_from_cli(database_url: str, iam: Any, *, settings: Any = None) -> Report:
    """``abi iam migrate-org-access --dry-run``: the report of the move as it would be now,
    written nowhere. ``iam``: the project's, opened by the CLI; ``settings``: the project's
    ``nexus_config`` (its enabled features). The module items are those IAM's policies name
    and the workspaces offer (the CLI loads no module)."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    features: tuple[str, ...] = ()
    flags = getattr(settings, "feature_flags", None)
    if flags is not None:
        from naas_abi.apps.nexus.apps.api.app.core.feature_flags import enabled_feature_catalog

        features = tuple(enabled_feature_catalog(flags))
    engine = create_async_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db:
            report = await migrate(
                db,
                iam,
                dry_run=True,
                universe=_as_engine(lambda: named_universe(iam)),
                features=features,
            )
    finally:
        await engine.dispose()
    assert report is not None  # a dry run always reports
    return report


__all__ = [
    "ATTEMPTS_NAME",
    "MAX_ATTEMPTS",
    "MIGRATION_NAME",
    "Conversion",
    "NotNamedError",
    "Report",
    "apply",
    "convert",
    "deployment_universe",
    "migrate",
    "migrate_from_cli",
    "offered_by",
    "pending",
]
