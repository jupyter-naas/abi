"""One access policy per organization, its own, once (``organization_access_v2``; ADR
``20261211_single_organization_access``).

"<O> access" was the platform's policy on organization O, held by "<O> admins" below O and
the parent of every "<W> access" of O and of O's own policies; its admins could not write
it. ``organization_offer_v1`` (#1912) then put "<O> offer", owned by O, under it, in its
place, on the databases it ran on (``container_defaults.offer_policy_id``, a column only
they have). Now each organization has one policy, "<O> access", owned by O with no parent:
O's owners and admins narrow it, the platform admin widens and reopens it
(``container_defaults``). For each organization recorded, the move:

- **The platform's "<O> access" alone** (``organization_offer_v1`` never ran): gives it to
  O in place (``container_defaults.give_to_org``): its id, holders and sub-policies stay.
  Where IAM refuses (a document not written for O's scope, a holder or a sub-policy beyond
  O), it makes O's own copy of it instead, whole (Allows and Denies; one an earlier attempt
  made is found again), attaches it wherever the old one is attached within O before
  detaching that, and puts every policy owned within O whose parent was the old one under
  it.
- **"<O> access" and "<O> offer"** (``offer_policy_id`` recorded): "<O> offer" becomes "<O>
  access": renamed, described as an organization's access, with no parent, and its document
  what the two allowed together (``folded``: its Allows the platform's policy allows too,
  the Denies and caps of both). Every policy owned within O whose parent was the platform's
  policy goes under it, and whoever held the platform's policy within O holds it instead.

The organization then records it (``access_policy_id``), and the platform's policy is
deleted once that record is written (one IAM keeps, still attached beyond O or the parent
of a policy outside O, is reported and left: it bounds only those). Nobody gains or loses
access: a workspace's chain allows what it allowed. An organization that fails is left as it
was (what this made is taken back) and retried at the next start; the move is recorded in
``iam_migrations`` once nothing failed. As ``api``. Idempotent. It runs last of the start's
moves (``main._offer_moves``), after those that write "<O> access", so that a copy carries
what they wrote.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, NamedTuple

from naas_abi.apps.nexus.apps.api.app.services.coordination.runtime import INVALIDATION
from naas_abi.apps.nexus.apps.api.app.services.iam import access_levels, offer_moves
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CHANNEL,
    CONTAINER_DEFAULTS,
    NOTHING_SID,
    DefaultsRecord,
    SqlDefaultsStore,
    _pages,
    access_description,
    access_name,
    give_to_org,
    index_made_before,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import is_org_container, org_of
from naas_abi.apps.nexus.apps.api.app.services.iam.ontologies_offer import (
    EVERY_FILE_SID,
    has_every_file,
    with_every_file,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    offer_of,
    offer_section,
    with_offer,
    within_ceiling,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.IAMPorts import IAMNotFoundError, ResourceNotFoundError
from naas_abi_core.services.iam.names import PLATFORM, within_owner
from naas_abi_core.services.iam.policy import POLICY_VERSION
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

MIGRATION_NAME = "organization_access_v2"


class Organization(NamedTuple):
    record: DefaultsRecord
    label: str
    # Its "<O> offer", as ``organization_offer_v1`` recorded it; None where it never ran.
    offer: str | None = None


@dataclass
class Report:
    # Organizations whose "<O> access" was given to them in place.
    given: list[str] = field(default_factory=list)
    # ``{organization container: its own "<O> access"}``, made or folded from "<O> offer":
    # what the organization records.
    records: dict[str, str] = field(default_factory=dict)
    # ``{organization container: the platform's "<O> access"}``, deleted once recorded.
    retire: dict[str, str] = field(default_factory=dict)
    retired: list[str] = field(default_factory=list)
    # ``{organization container: why the platform's policy stays}``.
    kept: dict[str, str] = field(default_factory=dict)
    reparented: int = 0
    attached: int = 0
    detached: int = 0
    failed: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "given": sorted(self.given),
            "records": dict(sorted(self.records.items())),
            "retired": sorted(self.retired),
            "kept": dict(sorted(self.kept.items())),
            "reparented": self.reparented,
            "attached": self.attached,
            "detached": self.detached,
            "failed": dict(sorted(self.failed.items())),
        }


# -- one document from "<O> offer" and the platform's "<O> access" above it ------------


def _as_dict(document: Any) -> dict[str, Any]:
    return document.to_dict() if hasattr(document, "to_dict") else dict(document)


def _statements(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [dict(s) for s in document.get("statements") or []]


def _is_cap(sid: Any) -> bool:
    return isinstance(sid, str) and sid.rstrip("0123456789") == access_levels.CAP_SID


def _bounds_sections(document: Mapping[str, Any]) -> bool:
    """Whether every Allow of ``document`` is a section of the offer's form (or the
    ``Nothing`` placeholder, or every ontology file): then it bounds the sections of a policy
    below it, section by section. A ceiling of an older version (a wildcard) does not."""
    return all(
        s.get("effect") != "Allow"
        or offer_section(s.get("sid")) is not None
        or s.get("sid") in (NOTHING_SID, EVERY_FILE_SID)
        for s in _statements(document)
    )


def folded(own: Any, limit: Any) -> dict[str, Any]:
    """ "<O> offer" (``own``) and the platform's "<O> access" above it (``limit``) as one
    document, what a policy below the offer was bounded by through both: each section of the
    offer keeps what the limit allows too (``workspace_offer.within_ceiling``: features,
    module items, models, sources, ontology files), the closures of both (datasets, vectors,
    graphs, maps), the lowest access level cap of the two, and every other Deny of the limit.
    The offer's other statements are kept as they are. A limit of an older version (Allows in
    no section) bounds no section: its Denies alone are added. Pure."""
    mine_doc, limit_doc = _as_dict(own), _as_dict(limit)
    mine, theirs = offer_of(mine_doc), offer_of(limit_doc)
    every_mine, every_limit = has_every_file(mine_doc), has_every_file(limit_doc)
    drop_every_file = False
    if _bounds_sections(limit_doc):
        met = within_ceiling(mine, theirs)
        if every_limit:
            met = replace(met, ontologies=mine.ontologies)
        elif every_mine:
            # Every file below a limit naming some: those it names.
            met, drop_every_file = replace(met, ontologies=theirs.ontologies), True
    else:
        met = within_ceiling(mine, replace(mine, **_closures(theirs)))
    document = with_offer(mine_doc, met)
    if drop_every_file:
        document = with_every_file(document, False)
    caps = access_levels.ceiling_levels([mine_doc, limit_doc]) or {}
    if caps != access_levels.levels_of(mine_doc, "cap"):
        document = access_levels.with_levels(document, "cap", caps)
    statements = _statements(document)
    written = {
        (s.get("effect"), tuple(s.get("actions") or ()), tuple(s.get("resources") or ()))
        for s in statements
    }
    sids = {s.get("sid") for s in statements if s.get("sid")}
    for statement in _statements(limit_doc):
        sid = statement.get("sid")
        if statement.get("effect") != "Deny" or offer_section(sid) is not None or _is_cap(sid):
            continue
        key = (
            statement.get("effect"),
            tuple(statement.get("actions") or ()),
            tuple(statement.get("resources") or ()),
        )
        if key in written:
            continue
        if sid in sids:
            statement.pop("sid")  # the offer's own statement keeps the name
        statements.append(statement)
        written.add(key)
    return {"version": document.get("version") or POLICY_VERSION, "statements": statements}


def _closures(offer: Offer) -> dict[str, Any]:
    """What ``offer`` closes, as the fields of an ``Offer``."""
    return {
        "graphs_no_create": offer.graphs_no_create,
        "graphs_closed": offer.graphs_closed,
        "maps_closed": offer.maps_closed,
        "datasets_closed": offer.datasets_closed,
        "vectors_closed": offer.vectors_closed,
    }


# -- in IAM ---------------------------------------------------------------------------


def _within(owner: str, container: str) -> bool:
    return owner == container or owner.startswith(container + "/")


def _move_holders(
    iam: Any, container: str, old: str, new: str, undo: list[tuple[str, Any]], report: Report
) -> None:
    """Whoever holds ``old`` within ``container`` holds ``new`` there instead: attached
    first, then detached (a failure in between leaves both, never neither)."""
    held = {(a.principal_id, a.scope) for a in iam.list_attachments(policy_id=new)}
    for attachment in iam.list_attachments(policy_id=old):
        principal, scope = attachment.principal_id, attachment.scope
        if scope is None or not within_owner(container, scope):
            continue
        if (principal, scope) not in held:
            iam.attach_policy(new, principal, scope)
            undo.append(("attachment", (new, principal, scope)))
            report.attached += 1
        iam.detach_policy(old, principal, scope)
        undo.append(("detached", (old, principal, scope)))
        report.detached += 1


def _move_below(
    iam: Any, container: str, old: str, new: str, undo: list[tuple[str, Any]], report: Report
) -> None:
    """Every policy owned by ``container`` or one of its workspaces whose parent is ``old``
    goes under ``new``: the workspaces' "<W> access", and the organization's own policies."""
    for sub in iam.list_sub_policies(old):
        if str(sub.id) == new or not _within(str(sub.owner_scope), container):
            continue
        current = iam.get_policy(sub.id)
        if current.parent_id != old:
            continue
        iam.update_policy(current.id, expected_revision=current.revision, parent=new)
        undo.append(("parent", (str(current.id), old)))
        report.reparented += 1


def _remake(
    iam: Any,
    container: str,
    old: Any,
    made_before: Mapping[tuple[str, str, str], str],
    undo: list[tuple[str, Any]],
    report: Report,
) -> str:
    """O's own copy of the platform's "<O> access" (``old``), whole, with its holders and
    the policies below it: what IAM would not give O in place."""
    name, description = str(old.name), str(old.description)
    new = made_before.get((container, name, description))
    if new is None:
        new = str(
            iam.create_policy(
                name, _as_dict(old.document), description=description, scope=container
            ).id
        )
        undo.append(("policy", new))
    _move_holders(iam, container, str(old.id), new, undo, report)
    _move_below(iam, container, str(old.id), new, undo, report)
    return new


def _fold(
    iam: Any,
    container: str,
    label: str,
    limit: Any,
    offer_id: str,
    undo: list[tuple[str, Any]],
    report: Report,
) -> str:
    """ "<O> offer" (``offer_id``) made "<O> access": named and described as one, no parent,
    ``folded`` with the platform's policy above it (``limit``), whose holders and policies
    below within O it takes."""
    offer = iam.get_policy(offer_id)
    iam.update_policy(
        offer.id,
        expected_revision=offer.revision,
        name=access_name(label),
        description=access_description(container, label),
        parent="",
        document=folded(offer.document, limit.document),
    )
    undo.append(("restore", offer))
    _move_holders(iam, container, str(limit.id), offer_id, undo, report)
    _move_below(iam, container, str(limit.id), offer_id, undo, report)
    return offer_id


def _take_back(iam: Any, undo: list[tuple[str, Any]]) -> None:
    """Undo, last first, what one organization's attempt changed: it is left as it was."""
    for kind, what in reversed(undo):
        try:
            if kind == "attachment":
                iam.detach_policy(*what)
            elif kind == "detached":
                iam.attach_policy(*what)
            elif kind == "parent":
                policy_id, parent = what
                current = iam.get_policy(policy_id)
                iam.update_policy(policy_id, expected_revision=current.revision, parent=parent)
            elif kind == "restore":
                current = iam.get_policy(what.id)
                iam.update_policy(
                    what.id,
                    expected_revision=current.revision,
                    name=what.name,
                    description=what.description,
                    parent=what.parent_id or "",
                    document=_as_dict(what.document),
                )
            else:
                iam.delete_policy(what)
        except Exception:  # noqa: BLE001 - the original failure is what is reported
            logger.exception(f"Could not take back the {kind} {what}")


def apply(iam: Any, organizations: Mapping[str, Organization]) -> Report:
    """``organizations``: ``{organization container: Organization}``. Changes IAM alone: the
    records (``Report.records``) and the policies to retire are the caller's. As ``api``."""
    report = Report()
    with as_service_account("api"):
        made_before = index_made_before(_pages(iam.list_policies))
        for container, (record, label, offer_id) in sorted(organizations.items()):
            access = record.access_policy_id
            if not access or not is_org_container(container):
                continue
            undo: list[tuple[str, Any]] = []
            try:
                current = iam.get_policy(access)
                if offer_id and offer_id != access:
                    new = _fold(iam, container, label, current, offer_id, undo, report)
                elif str(current.owner_scope) == container:
                    new = access
                else:
                    refused = give_to_org(iam, access, container)
                    if refused is None:
                        report.given.append(container)
                        new = access
                    else:
                        logger.info(f"{container}: {access} is copied, not given: {refused}")
                        new = _remake(iam, container, current, made_before, undo, report)
                if new != access:
                    report.records[container] = new
                    report.retire[container] = access
                else:
                    # The platform's policy an earlier attempt recorded past but kept.
                    left = made_before.get(
                        (PLATFORM, access_name(label), access_description(container, label))
                    )
                    if left and left != access:
                        report.retire[container] = left
            except Exception as exc:  # noqa: BLE001 - left as it was, retried at the next start
                _take_back(iam, undo)
                logger.exception(f"{container}: its access is not its own yet")
                report.failed[container] = str(exc)
    return report


def retire(iam: Any, report: Report) -> None:
    """Delete the platform's "<O> access" of each organization that records its own now;
    one IAM keeps (still attached beyond O, or a parent outside it) is reported. As
    ``api``."""
    with as_service_account("api"):
        for container, policy_id in sorted(report.retire.items()):
            try:
                iam.delete_policy(policy_id)
            except (IAMNotFoundError, ResourceNotFoundError):
                pass
            except Exception as exc:  # noqa: BLE001 - it bounds only what still holds it
                logger.warning(f"{container}: the platform's {policy_id} stays: {exc}")
                report.kept[container] = f"{policy_id}: {exc}"
                continue
            report.retired.append(container)


# -- the database ---------------------------------------------------------------------


async def recorded_offers(db: AsyncSession) -> dict[str, str]:
    """``{organization container: its "<O> offer"}`` as ``organization_offer_v1`` recorded
    them, in a column only a database it ran on has (``offer_policy_id``)."""
    columns = await db.run_sync(
        lambda session: {
            c["name"] for c in inspect(session.connection()).get_columns("container_defaults")
        }
    )
    if "offer_policy_id" not in columns:
        return {}
    rows = await db.execute(
        text(
            "SELECT container, offer_policy_id FROM container_defaults "
            "WHERE offer_policy_id IS NOT NULL"
        )
    )
    return {str(container): str(offer) for container, offer in rows.all()}


async def organizations(db: AsyncSession) -> dict[str, Organization]:
    """Every organization Nexus recorded (``container_defaults``), with its name and its
    "<O> offer" when it has one."""
    names = {
        str(row[0]): str(row[1] or row[0])
        for row in (await db.execute(text("SELECT id, name FROM organizations"))).all()
    }
    offers = await recorded_offers(db)
    found: dict[str, Organization] = {}
    for record in await SqlDefaultsStore(db).all():
        org_id = org_of(record.container)
        if is_org_container(record.container) and org_id:
            found[record.container] = Organization(
                record, names.get(org_id, org_id), offers.get(record.container)
            )
    return found


async def migrate(db: AsyncSession, iam: Any) -> Report | None:
    """Once: each organization recorded has one "<O> access", its own. None when
    recorded."""
    if await offer_moves.recorded(db, MIGRATION_NAME):
        return None
    found = await organizations(db)
    report = await run_in_threadpool(apply, iam, found)
    store = SqlDefaultsStore(db)
    updated: list[DefaultsRecord] = []
    for container, access in report.records.items():
        # Written whole: the row's "<O> offer", where the column is, is cleared with it.
        record = replace(found[container].record, access_policy_id=access)
        await store.put(record)
        updated.append(record)
    await db.commit()
    for record in updated:
        CONTAINER_DEFAULTS.remember(record)
    await run_in_threadpool(retire, iam, report)
    changed = {*report.records, *report.given}
    for container in changed:
        INVALIDATION.tell_others(CHANNEL, container)
    if changed:
        from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

        AUTHZ.forget_offers()  # an organization's offer is read from its access again
    if report.failed:
        logger.warning(
            "Organization access: %d organizations not converted yet (next start): %s",
            len(report.failed),
            report.failed,
        )
        return report
    await offer_moves.record(db, MIGRATION_NAME, report.to_dict())
    logger.info("Organization access: %s", report.to_dict())
    return report


__all__ = [
    "MIGRATION_NAME",
    "Organization",
    "Report",
    "apply",
    "folded",
    "migrate",
    "organizations",
    "recorded_offers",
    "retire",
]
