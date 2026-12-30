"""Workspace settings > General › Features and Agents/Apps: what a workspace offers,
written into its access policy "<W> access" (``iam/workspace_offer``, ADR
``20261120_access_levels_and_groups``).

"<W> access" is the workspace's allow-list and its ceiling: a feature, an agent or
an app is offered in W when its section of "<W> access" names it. Everyone is the
feature in the ``OfferFeatures`` section, Nobody is the feature out of it: one
policy for the workspace, never a "Feature · X" policy per feature (those an older
version wrote stay listed among the other policies naming the feature, until the
access migration retires them). Who holds "<W> access" is its groups': today the
workspace's admins, then everyone in the workspace group (S2), each within what
their level gives. Only… is not a workspace setting any more: a group holding a
policy for the feature gives it to some people.

Its Files part gives what lies outside the workspace (``iam/given_files``, ADR
``20261125_offer_gives_outside_resources``): Organization, Platform and System Files,
each Off, Read or Read and write, as given sections of "<W> access". Whoever holds a
section may give it; a workspace's admin may narrow or remove one, never add it. Its
Graphs part (``iam/given_graphs``), written by Settings › Graphs: the graphs it is given
to read or write, every graph of its organization, and what it closes of its own. Its
Maps part (``iam/given_maps``), written by Settings › Maps › Access: the deployment's
feeds and basemaps it uses, and those other workspaces share with it. Its
ontologies (``OfferOntologies``, by ref): Settings › Ontologies and the Configuration's
Ontologies section, each file assigned only by whoever may assign it there
(``AssignOntology`` in the workspace's organization).

Every write is an ordinary IAM call made as the caller and audited first
(``iam:UpdatePolicy`` on "<W> access"), so IAM's own rules apply: grant only what
you hold, within the organization's access (its parent). A save asks IAM first, as the
caller, whether it may change the policy, and answers nothing of it to one who may not
(#1342). On top of them a row changes only for a caller who holds the feature there.
Other policies naming the feature are listed with it ("also granted / denied by"): a
Deny of theirs still wins.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS, PINNED_FEATURES
from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import (
    is_created_ontology,
    is_platform_ontology,
    ontology_matches_seed,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access import bounds as above_bounds
from naas_abi.apps.nexus.apps.api.app.services.feature_access.port import (
    CHOICES,
    FeatureChange,
    FeaturePolicyStore,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import (
    access_levels,
    default_org_offer,
    given_datasets,
    given_files,
    given_graphs,
    given_maps,
    given_vectors,
    levels,
    ontologies_offer,
    platform_offer,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import runtime as iam_runtime
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.given_files import (
    LABELS,
    MODES,
    OFF,
    ORDER,
    ORG_FILES,
    Mode,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    PLATFORM,
    is_workspace_container,
    nexus_resource,
    org_container,
    org_of,
    workspace_of,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    EVERY_ONTOLOGY,
    GRAPH_FIELDS,
    SECTIONS,
    WHOLE_MODULE,
    Known,
    Offer,
    OrgFiles,
    ceiling_of,
    in_offer_form,
    offer_of,
    partly_denied,
    refused_part,
    with_offer,
    without_denied,
)
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.port import IamGateway
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources import (
    AdminAction,
    AdminAuditLog,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources_service import run_audited
from naas_abi_core.engine.call_context import as_service_account, current_call_context
from naas_abi_core.services.iam import module_scopes
from naas_abi_core.services.iam.IAMPorts import (
    GrantableCatalog,
    IAMConflictError,
    IAMNotFoundError,
    IIAMService,
    PermissionDeniedError,
    Policy,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.IAMService import attachment_resource, policy_resource
from naas_abi_core.services.iam.names import matches, substitute
from naas_abi_core.services.iam.policy import MAX_DOCUMENT_BYTES, Statement
from starlette.concurrency import run_in_threadpool

_log = logging.getLogger(__name__)

USE_FEATURE = "nexus:UseFeature"
AUDIT_SERVICE = "iam"
MAX_PRINCIPALS = 100
PRINCIPAL_PREFIXES = ("usr_", "grp_")
# Policies read at a workspace to find the others naming a feature.
MAX_POLICY_SCAN = 2000
# A chain is at most this deep (core's ``policy.MAX_DEPTH``).
MAX_CHAIN = 8
# The target of Platform settings › Access › New organizations: "Default organization
# access" (``default_org_offer``), the offer a new organization copies. Edited at the
# platform, as "Platform access" is, bounded by what the platform offers.
DEFAULT_ORGANIZATION = "default-organization"

ContainerOf = Callable[[str], Awaitable[str | None]]
DefaultsOf = Callable[[str], Awaitable[Any]]
Features = Callable[[], Sequence[str]]
# The deployment's ontology files as Settings › Ontologies names them (``id``, ``path``,
# ``name``, ``module``) and the ids the caller may assign to the workspace
# (``AssignOntology`` in its organization); None where the deployment lists none.
OntologyListing = tuple[list[dict[str, Any]], set[str]]
OntologyCatalog = Callable[[Any, str], Awaitable[OntologyListing | None]]
# The deployment's datasets as ``(namespace, name)``, as the caller lists them (Settings ›
# Datasets): the namespaces an offer may close.
DatasetCatalog = Callable[[], Awaitable[list[tuple[str, str]]]]
# The vector collections an offer may give or close, as the caller lists them: those placed
# in no workspace (a workspace's own are always its own).
VectorCatalog = Callable[[], Awaitable[list[str]]]
# Whose each dataset namespace is (``datasets/owners.Owner``: ``.kind``, ``.id``; None for
# nobody's), and the namespaces the deployment shares, in lower case (#1935).
DatasetOwners = Callable[[list[str]], Awaitable[Mapping[str, Any]]]
SharedDatasets = Callable[[], frozenset[str]]
# What the deployment says of each namespace (``datasets/namespaces.py``): ``{namespace:
# {"label": ..., "description": ...}}``, the namespaces it says nothing of left out.
DatasetAbout = Callable[[list[str]], Mapping[str, Mapping[str, str | None]]]


def is_container(target: str) -> bool:
    """Whether a page's target names a container (an organization's: its "<O> access",
    which its owners and admins and the platform's edit with the same pages) rather than a
    workspace by its id."""
    return target.startswith("abi:")


def is_org_level(target: str) -> bool:
    """Whether a page edits an organization's access or the one a new organization copies,
    rather than a workspace's: what its workspaces may offer. An ontology file is offered
    there whole (``EVERY_FILE``) or by name (#1913)."""
    return is_container(target) or target == DEFAULT_ORGANIZATION


def is_allow_list(document: Any) -> bool:
    """Whether ``document``, an access policy's, is an allow-list (``in_offer_form``) once the
    statements its pages write beside the offer sections are set aside: the access levels
    (``access_levels``, caps and grants) and an organization's every-file statement
    (``ontologies_offer``). With nothing else it allows nothing: an allow-list too. A ceiling
    of an older version (a wildcard and its Denies) is not: it narrows nothing, everything is
    allowed until a start converts it (a workspace's: ``access_model``; an organization's:
    ``organization_allow_lists``), so its items are not switched here."""
    rest = ontologies_offer.with_every_file(document, False)
    kept = [s for s in rest["statements"] if not _is_level(s.get("sid"))]
    return not kept or in_offer_form({"statements": kept})


def _is_level(sid: Any) -> bool:
    return isinstance(sid, str) and sid.rstrip("0123456789") in (
        access_levels.CAP_SID,
        access_levels.GRANT_SID,
    )


def older_form(name: str) -> str:
    """Why an access policy that is no allow-list is not changed here."""
    return (
        f"{name} does not narrow anything yet: everything is allowed. It is in an older "
        "form (wildcards), which Nexus converts into an allow-list when it starts; items "
        "cannot be switched here until then. If it is still so after a restart, the "
        "start's log names why."
    )


class NotAnAllowListError(IAMConflictError):
    """The access policy a page writes is no allow-list yet (``is_allow_list``): nothing in it
    is changed (409)."""


class WildcardNotNamedError(IAMConflictError):
    """A write of a workspace's "<W> access" that is not under its organization's would keep
    a wildcard it already offered and its organization denies in part (every model with one
    denied, a whole module with one agent denied), which IAM refuses there, and the
    deployment's list could not name the rest item by item (not readable, or naming none
    of them): nothing is changed (409, issue #2055), rather than taking the wildcard out
    whole."""

    def __init__(
        self, policy_name: str, left: Mapping[str, Sequence[str]], *, listed: bool
    ) -> None:
        self.left = {section: list(names) for section, names in left.items()}
        what = "; ".join(
            "every model (*)"
            if section == "models"
            else f"{section} of " + ", ".join(n.removesuffix("/*") for n in names)
            for section, names in sorted(self.left.items())
        )
        why = (
            "the deployment's list of models and module items names none of the rest (a "
            "module whose worker is not seen yet, a registry listing no model)"
            if listed
            else "the deployment's list of models and module items could not be read"
        )
        super().__init__(
            f"No change made to {policy_name}: its organization denies part of {what}, and "
            f"{why}, so the rest cannot be offered one by one. Try again once it is listed "
            "(the module's worker running, the model registry reachable), or take that "
            "wildcard out of the offer."
        )


def _allow_list(target: Policy | None, access_id: str | None) -> bool:
    """Whether the policy a page reads (``target``) narrows by its sections: always for
    another policy of the container (what it grants its holders), for the container's own
    access policy when it is an allow-list (``is_allow_list``)."""
    return target is None or target.id != access_id or is_allow_list(target.document)


def _owner(policy: Any, container: str) -> str:
    """Where ``policy`` lives, for IAM's decision on changing it: its owner (an
    organization's "<O> access" the platform still owns, until ``organization_access``
    gives it to the organization), else ``container``."""
    return str(getattr(policy, "owner_scope", None) or container)


def feature_label(key: str) -> str:
    return key[:1].upper() + key[1:]


def _expands_to(pattern: str, resource: str, scope: str) -> bool:
    expanded = substitute(pattern, {"scope": scope, "principal.id": None, "user.id": None})
    return expanded is not None and matches(expanded, resource)


def names_feature(
    statement: Statement, resource: str, scope: str, action: str = USE_FEATURE
) -> bool:
    """Whether ``statement``, attached at ``scope``, names ``action`` (``UseFeature`` by
    default) on ``resource``."""
    return any(matches(a, action) for a in statement.actions) and any(
        _expands_to(pattern, resource, scope) for pattern in statement.resources
    )


def offered(chain: Sequence[Policy], resource: str, scope: str, action: str = USE_FEATURE) -> bool:
    """Whether a sub-policy of ``chain[0]`` attached at ``scope`` may grant ``action`` on
    ``resource`` (a feature by default): an Allow of every policy of the chain names it and
    no Deny of theirs does."""
    if not chain:
        return False
    for policy in chain:
        statements = policy.document.statements
        if not any(
            s.effect == "Allow" and names_feature(s, resource, scope, action) for s in statements
        ):
            return False
        if any(
            s.effect == "Deny" and names_feature(s, resource, scope, action) for s in statements
        ):
            return False
    return True


def holds(
    grantable: Sequence[GrantableCatalog], resource: str, scope: str, action: str = USE_FEATURE
) -> bool:
    """Whether the caller may grant ``action`` (``UseFeature`` by default) on
    ``resource`` at ``scope`` (IAM's ``grantable``, what ``/publishers`` answers): they
    hold it there."""
    for catalog in grantable:
        for granted in catalog.actions:
            held = (
                granted.action if ":" in granted.action else f"{catalog.service}:{granted.action}"
            )
            if not matches(held, action):
                continue
            if any(_expands_to(p, resource, scope) for p in granted.resources) and not any(
                _expands_to(p, resource, scope) for p in granted.excluded
            ):
                return True
    return False


def holds_statements(grantable: Sequence[GrantableCatalog], statements: Sequence[dict]) -> bool:
    """Whether the caller holds every action of ``statements`` on each of their
    resources, at the platform (``grantable`` of ``abi:``): what IAM's held check of a
    given section asks. A resource pattern is matched as written (``abi:*`` holds
    ``abi:nexus:platform_file/*``), so it may say less than IAM would, never more."""
    return all(
        holds(grantable, resource, PLATFORM, action)
        for statement in statements
        for action in statement["actions"]
        for resource in statement["resources"]
    )


def _actor_id(user: Any) -> str:
    found = user if isinstance(user, str) else getattr(user, "id", None)
    if found:
        return str(found)
    named = current_call_context().user
    return named.id if named is not None else "unknown"


def _ref(policy: Policy) -> dict[str, Any]:
    return {"id": policy.id, "name": policy.name, "owner_scope": policy.owner_scope}


ONLY_REFUSED = (
    "Only… is not a workspace setting any more: {label} is offered to the whole "
    "workspace or to nobody. A group holding a policy for {label} gives it to some people."
)
# What a save tells a caller IAM does not let change the policy it writes: nothing of the
# policy (#1342).
CHANGE_REFUSED = "IAM does not let you change this policy."


def check_changes(changes: Sequence[FeatureChange], features: Sequence[str]) -> None:
    """Refuse (``ValueError``) a batch naming an unknown feature twice or at all, an
    unknown choice, or Only… with nobody (or something but users and groups)."""
    seen: set[str] = set()
    if not changes:
        raise ValueError("No change to save")
    for change in changes:
        if change.feature not in features:
            raise ValueError(f"{change.feature!r} is not a feature of this deployment")
        if change.feature in seen:
            raise ValueError(f"{feature_label(change.feature)} is changed twice")
        seen.add(change.feature)
        if change.choice not in CHOICES:
            raise ValueError(f"{change.choice!r} is not Everyone, Only… or Nobody")
        if change.choice == "only":
            if not change.principals:
                raise ValueError(f"Only…: choose who may use {feature_label(change.feature)}")
            if len(change.principals) > MAX_PRINCIPALS:
                raise ValueError(f"Only…: at most {MAX_PRINCIPALS} members and groups")
            if not all(p.startswith(PRINCIPAL_PREFIXES) for p in change.principals):
                raise ValueError("Only…: choose members and groups")
        elif change.principals:
            raise ValueError(f"{change.choice}: names nobody")


@dataclass(frozen=True)
class OfferChange:
    """Whether the workspace offers an agent, app, workflow or pipeline of a module
    (``kind``: ``agents``, ``apps``, ``workflows``, ``pipelines``; ``name`` ``*``
    for the whole module)."""

    kind: str
    module: str
    name: str
    offered: bool


def check_offer_changes(changes: Sequence[OfferChange]) -> None:
    if not changes:
        raise ValueError("No change to save")
    for change in changes:
        if change.kind not in SECTIONS:
            raise ValueError(f"{change.kind!r} is not agents, apps, workflows, pipelines or jobs")
        if not change.module.strip() or not change.name.strip():
            raise ValueError("Name the module and the item (* for the whole module)")


def _offer_json(offer: Offer) -> dict[str, Any]:
    return {
        **{
            kind: [{"module": m, "name": n} for m, n in sorted(offer.items(kind))]
            for kind in SECTIONS
        },
        "search_sources": sorted(offer.search_sources),
    }


def _ceiling_json(ceiling: Offer | None) -> dict[str, Any] | None:
    """The ceiling as the settings read it: each kind's items allowed above (``*``: the
    whole module); None when nothing bounds it."""
    if ceiling is None:
        return None
    return {
        kind: [{"module": m, "name": n} for m, n in sorted(ceiling.items(kind))]
        for kind in SECTIONS
    }


def _with_ceilings(
    rows: list[dict[str, Any]], ceilings: Mapping[str, str] | None
) -> list[dict[str, Any]]:
    """Each row with ``ceiling``: the highest level the policies above allow it (None:
    nothing above caps it)."""
    return [
        {**row, "ceiling": None if ceilings is None else ceilings.get(row["key"], "admin")}
        for row in rows
    ]


def models_json(
    offer: Offer,
    available: list[str] | None = None,
    bounds: Sequence[above_bounds.Bound] = (),
) -> dict[str, Any]:
    """The Models section as the offer editor shows it: the models W uses (``*``: every
    one), its default model, whether it uses every model, and the chat models the
    caller may list (``available``: what the editor offers to pick). What the policies
    above leave open (``bounds``, #1913): ``ceiling``, the models they let be named (None:
    every one); ``every_closed_by``, the nearest naming some only (no ``*`` below it);
    ``closed``, each model listed that one closes, by its name."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_models import (
        EVERY_MODEL,
        models_of,
    )

    models = models_of(offer)
    offered = sorted(models.offered) if models.offered is not None else [EVERY_MODEL]
    listed = sorted({*(available or []), *(models.offered or ())})
    closed = {m: by for m in listed if (by := above_bounds.model_closed_by(bounds, m))}
    return {
        "offered": offered,
        "default": models.default,
        "every": not models.restricted,
        "available": list(available or []),
        "ceiling": above_bounds.models_ceiling(bounds),
        "every_closed_by": above_bounds.every_model_closed_by(bounds),
        "closed": closed,
    }


def sources_closed(bounds: Sequence[above_bounds.Bound]) -> dict[str, str]:
    """Each search source the policies above close (``bounds``), by the nearest closing it:
    no policy below offers it (#1913)."""
    from naas_abi.apps.nexus.apps.api.app.services.search.sources import ALL_SOURCES

    return {s: by for s in ALL_SOURCES if (by := above_bounds.source_closed_by(bounds, s))}


def listed_chat_models() -> list[str]:
    """The chat models of the engine's registry the caller may list (``ListModels``, in
    the caller's context); none without an engine."""
    try:
        from naas_abi import ABIModule
        from naas_abi_core.models.Model import ChatModel

        registry = ABIModule.get_instance().engine.services.model_registry
        return sorted(
            {
                cid
                for cid, model in registry.list_registered_models()
                if isinstance(model, ChatModel)
            }
        )
    except Exception:  # noqa: BLE001 - no engine (a test): nothing listed to pick from
        return []


def check_file_changes(changes: Mapping[str, str]) -> None:
    """Refuse (``ValueError``) no change, an unknown section or a mode it does not have."""
    if not changes:
        raise ValueError("Name a file section to change")
    for key, mode in changes.items():
        if key not in MODES:
            raise ValueError(f"{key!r} is not org_files, platform_files or system_files")
        if mode not in MODES[key]:
            raise ValueError(f"{LABELS[key]} is one of {', '.join(MODES[key])}, not {mode!r}")


def file_mode(offer: Offer, key: str) -> Mode:
    """The mode ``offer`` gives a file section (``off`` when it gives none)."""
    if key == ORG_FILES:
        return offer.org_files.mode if offer.org_files is not None else OFF
    return getattr(offer, key) or OFF


def with_file_mode(offer: Offer, key: str, mode: Mode, organization: str | None) -> Offer:
    """``offer`` giving the file section ``key`` in ``mode`` (``off``: not at all)."""
    if key == ORG_FILES:
        if mode != OFF and not organization:
            raise ValueError(
                "This workspace belongs to no organization: it has no Organization Files"
            )
        return replace(offer, org_files=OrgFiles(str(organization), mode) if mode != OFF else None)
    return replace(offer, **{key: mode if mode != OFF else None})


def _gives(key: str) -> str:
    if key == ORG_FILES:
        return "Only an admin of the organization or a platform admin gives Organization Files."
    return f"Only a platform admin gives {LABELS[key]}."


def file_rows(
    offer: Offer,
    *,
    organization: str | None,
    grantable: Sequence[GrantableCatalog],
    access: Policy | None,
    widen: bool,
) -> list[dict[str, Any]]:
    """The Files rows of the offer: each section's mode, the modes the caller may choose
    (any they hold, and any narrower than the current one) and why they may not change
    it. No Organization Files row for a workspace in no organization."""
    rows: list[dict[str, Any]] = []
    for key in MODES:
        if key == ORG_FILES and organization is None:
            continue
        mode = file_mode(offer, key)
        choices = [mode]
        if access is not None and widen:
            choices = [
                m
                for m in MODES[key]
                if given_files.narrower_or_equal(m, mode)
                or holds_statements(grantable, given_files.statements(key, m, organization))
            ]
        editable = len(choices) > 1
        reason: str | None = None
        if access is None:
            reason = "This workspace has no access policy yet."
        elif not widen:
            reason = f"IAM does not let you change {access.name}."
        elif not editable:
            reason = _gives(key)
        rows.append(
            {
                "key": key,
                "label": LABELS[key],
                "mode": mode,
                "modes": list(MODES[key]),
                "choices": sorted(choices, key=ORDER.index),
                "editable": editable,
                "reason": reason,
            }
        )
    return rows


def my_files_json() -> dict[str, str]:
    """My Files, a setting of the deployment (``feature_flags.viewer_my_files``):
    every Member writes theirs; Viewers read theirs, or have none."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.levels import viewer_my_files

    return {"members": "write", "viewers": "read" if viewer_my_files() else "none"}


def check_source_changes(changes: Mapping[str, bool]) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.search.sources import ALL_SOURCES

    if not changes:
        raise ValueError("Name a source to change")
    unknown = sorted(set(changes) - set(ALL_SOURCES))
    if unknown:
        raise ValueError(f"Not a search source: {', '.join(unknown)}")


ASSIGNS_ONTOLOGY = "an administrator of its organization may (nexus:AssignOntology)"


def _closes(entries: Iterable[str], entry: str) -> bool:
    """Whether ``entries`` close ``entry`` (a namespace, or one of its datasets): its
    namespace whole, or that very dataset."""
    namespaces, datasets = given_datasets.split_entries(entries)
    namespace, name = given_datasets.split_entry(entry)
    return namespace.lower() in namespaces or (
        name is not None and (namespace.lower(), name.lower()) in datasets
    )


def dataset_rows(
    tables: Sequence[tuple[str, str]],
    closed: Iterable[str],
    closed_above: Iterable[str],
    *,
    editable: bool,
    above: str | None,
    closed_by: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """The Datasets rows of an offer, by namespace (A to Z): its tables, whether the
    deployment still has it, whether it is offered (closed neither here nor above), and
    whether the caller may change it (never what the ceiling above closes). A namespace is
    offered whole or dataset by dataset (as a module its items): ``datasets`` lists its
    tables A to Z, each offered or not, and changeable only while its namespace is offered.
    ``closed_by``: the policy that closes an entry above (lower case), when it is not
    ``above``."""
    counts = Counter(namespace for namespace, _name in tables)
    here, here_datasets = given_datasets.split_entries(closed)
    ceiling, ceiling_datasets = given_datasets.split_entries(closed_above)
    closure_namespaces = [given_datasets.split_entry(e)[0] for e in [*closed_above, *closed]]
    known = {ns.lower(): ns for ns in [*closure_namespaces, *counts]}
    who_above = above or "the organization"
    by = {k.lower(): v for k, v in (closed_by or {}).items()}
    rows: list[dict[str, Any]] = []
    for key in sorted(known):
        namespace = known[key]
        tables_here = sum(n for ns, n in counts.items() if ns.lower() == key)
        names_here = sorted({name for ns, name in tables if ns.lower() == key})
        is_above = key in ceiling
        offered = key not in here and not is_above
        row_editable = editable and not is_above
        reason = None
        if is_above:
            reason = f"Not offered by {by.get(key, who_above)}: open it there first."
        elif not editable:
            reason = "Only who may change this access policy changes it."
        datasets: list[dict[str, Any]] = []
        for name in names_here:
            one_above = (key, name.lower()) in ceiling_datasets
            datasets.append(
                {
                    "name": name,
                    "offered": offered
                    and not one_above
                    and (key, name.lower()) not in here_datasets,
                    "closed_above": is_above or one_above,
                    "editable": row_editable and offered and not one_above,
                    "reason": (
                        f"Not offered by {by.get(f'{key}/{name.lower()}', who_above)}: "
                        "open it there first."
                    )
                    if one_above and not is_above
                    else None,
                }
            )
        rows.append(
            {
                "namespace": namespace,
                "tables": tables_here,
                "datasets": datasets,
                "available": tables_here > 0,
                "offered": offered,
                "closed_above": is_above,
                "editable": row_editable,
                "reason": reason,
            }
        )
    return rows


ANOTHERS = "Another workspace's own, or a person's: never used here."


def _source(owner: Any, key: str, workspace_id: str, shared: frozenset[str], given: bool) -> Any:
    """Why a workspace may use a namespace: ``own`` (placed in it or declared its),
    ``person`` (a person's own), ``workspace`` (another workspace's), ``shared``, ``given``;
    None when it does not."""
    if owner is not None:
        if owner.is_of(workspace_id):
            return "own"
        return "workspace" if owner.kind == "workspace" else "person"
    if key in shared:
        return "shared"
    return "given" if given else None


def given_dataset_rows(
    tables: Sequence[tuple[str, str]],
    given: Iterable[str],
    closed: Iterable[str],
    closed_above: Iterable[str],
    *,
    workspace_id: str,
    shared: frozenset[str],
    owners: Mapping[str, Any],
    editable: bool,
    givable: Callable[[str], bool],
    above: str | None,
    closed_by: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """The Datasets rows of a workspace's own page, by namespace (A to Z): every namespace
    the caller lists (and any given or closed one it lost), its tables, why the workspace
    uses it (``source``: ``own``, ``shared``, ``given``; ``person`` and ``workspace`` for
    another's own; None), whether it is given whole (``given``), used (``offered``), closed
    above, and what the caller may do: give it (``givable``: who holds it, the platform
    admin), take it back or close it (``editable``: who may change "<W> access"). A
    workspace's own namespace is always used: no row changes it. ``datasets`` lists each
    namespace's tables the same way, each given, closed or not. ``closed_by``: the policy
    that closes an entry above (lower case), when it is not ``above``."""
    counts = Counter(namespace for namespace, _name in tables)
    given_ns, given_ds = given_datasets.split_entries(given)
    here, here_datasets = given_datasets.split_entries(closed)
    ceiling, ceiling_datasets = given_datasets.split_entries(closed_above)
    named = [given_datasets.split_entry(e)[0] for e in [*given, *closed_above, *closed]]
    known = {ns.lower(): ns for ns in [*named, *counts]}
    # Each namespace's tables, by lower-case namespace: read once, not per row.
    table_names: dict[str, set[str]] = {}
    for ns, name in tables:
        table_names.setdefault(ns.lower(), set()).add(name)
    table_counts = Counter({ns.lower(): 0 for ns in counts})
    for ns, n in counts.items():
        table_counts[ns.lower()] += n
    who_above = above or "the organization"
    by = {k.lower(): v for k, v in (closed_by or {}).items()}
    rows: list[dict[str, Any]] = []
    for key in sorted(known):
        namespace = known[key]
        whole = key in given_ns
        some = whole or any(ns == key for ns, _n in given_ds)
        source = _source(owners.get(namespace), key, workspace_id, shared, some)
        own = source == "own"
        # Another workspace's own, or a person's: never used here, never given (an older
        # gift can still be taken back).
        anothers = source in ("person", "workspace")
        is_above = key in ceiling
        reaches = source in ("shared", "given")
        offered = own or (reaches and not is_above and key not in here)
        row_editable = editable and not own and not is_above
        reason = None
        if own:
            reason = "The workspace's own: always used."
        elif anothers:
            reason = ANOTHERS
        elif is_above:
            reason = f"Not offered by {by.get(key, who_above)}: open it there first."
        elif not editable:
            reason = "Only who may change this access policy changes it."
        # A dataset of a namespace closed here is not picked alone: reopen the namespace.
        dataset_editable = row_editable and key not in here
        datasets: list[dict[str, Any]] = []
        for name in sorted(table_names.get(key, ())):
            pair = (key, name.lower())
            one_given = whole or pair in given_ds
            one_above = pair in ceiling_datasets
            datasets.append(
                {
                    "name": name,
                    "given": one_given,
                    "offered": own
                    or (
                        offered
                        and not one_above
                        and pair not in here_datasets
                        and (one_given or source == "shared")
                    ),
                    "closed_above": is_above or one_above,
                    "editable": dataset_editable and not one_above,
                    "givable": dataset_editable
                    and not anothers
                    and not whole
                    and not one_above
                    and givable(f"{namespace}/{name}"),
                    "reason": (
                        f"Not offered by {by.get(f'{key}/{name.lower()}', who_above)}: "
                        "open it there first."
                    )
                    if one_above and not is_above
                    else None,
                }
            )
        rows.append(
            {
                "namespace": namespace,
                "tables": table_counts.get(key, 0),
                "datasets": datasets,
                "available": key in table_counts,
                "source": source,
                "given": whole,
                "offered": offered,
                "closed_above": is_above,
                "editable": row_editable,
                "givable": row_editable and not anothers and not whole and givable(namespace),
                "reason": reason,
            }
        )
    return rows


def given_vector_rows(
    collections: Sequence[str],
    given: Iterable[str],
    closed: Iterable[str],
    closed_above: Iterable[str],
    *,
    editable: bool,
    givable: Callable[[str], bool],
    above: str | None,
    closed_by: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """The Vectors rows of a workspace's own page, A to Z: each collection placed in no
    workspace that the caller lists (and any given or closed one it lost), whether it is
    given (``given``) and used (``offered``: given, closed neither here nor above), and what
    the caller may do: give it (``givable``: who holds it, the platform admin), take it back
    (``editable``). ``closed_by``: the policy that closes a collection above, when not
    ``above``."""
    gifts, here, ceiling, known = set(given), set(closed), set(closed_above), set(collections)
    who_above = above or "the organization"
    by = closed_by or {}
    rows: list[dict[str, Any]] = []
    for name in sorted(known | gifts | here | ceiling):
        is_above = name in ceiling
        reason = None
        if is_above:
            reason = f"Not offered by {by.get(name.lower(), who_above)}: open it there first."
        elif not editable:
            reason = "Only who may change this access policy changes it."
        row_editable = editable and not is_above
        rows.append(
            {
                "collection": name,
                "available": name in known,
                "given": name in gifts,
                "offered": name in gifts and name not in here and not is_above,
                "closed_above": is_above,
                "editable": row_editable,
                "givable": row_editable and name not in gifts and givable(name),
                "reason": reason,
            }
        )
    return rows


def vector_rows(
    collections: Sequence[str],
    closed: Iterable[str],
    closed_above: Iterable[str],
    *,
    editable: bool,
    above: str | None,
    closed_by: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """The Vectors rows of an offer, A to Z: each collection the caller lists (or any closed
    one it lost), whether the deployment still has it, whether it is offered (closed neither
    here nor above), and whether the caller may change it (never what the ceiling above
    closes). ``closed_by``: the policy that closes a collection above, when not ``above``."""
    here, ceiling, known = set(closed), set(closed_above), set(collections)
    who_above = above or "the organization"
    by = closed_by or {}
    rows: list[dict[str, Any]] = []
    for name in sorted(known | here | ceiling):
        is_above = name in ceiling
        reason = None
        if is_above:
            reason = f"Not offered by {by.get(name.lower(), who_above)}: open it there first."
        elif not editable:
            reason = "Only who may change this access policy changes it."
        rows.append(
            {
                "collection": name,
                "available": name in known,
                "offered": name not in here and not is_above,
                "closed_above": is_above,
                "editable": editable and not is_above,
                "reason": reason,
            }
        )
    return rows


def _document_bytes(document: Any) -> int:
    """The size of a policy document as IAM measures it (``MAX_DOCUMENT_BYTES``)."""
    data = document.to_dict() if hasattr(document, "to_dict") else document
    return len(json.dumps(data, separators=(",", ":"), default=str).encode())


def _refs_naming(entry: Mapping[str, Any] | None, ref: str, refs: Iterable[str]) -> set[str]:
    """The ``refs`` that name ``ref`` (a catalog id): itself, or any alias of its file."""
    return {
        r
        for r in refs
        if r == ref
        or (entry is not None and ontology_matches_seed(entry["path"], entry["module"], [r]))
    }


def ontology_rows(
    refs: Iterable[str],
    entries: Sequence[Mapping[str, Any]],
    assignable: set[str],
    *,
    access: Policy | None,
    widen: bool,
    bounds: Sequence[above_bounds.Bound] = (),
    every: bool = False,
) -> list[dict[str, Any]]:
    """The Ontologies rows of the offer, by label: each file of the deployment, whether
    the offer names it (by any of its refs; ``every``: an organization's access allowing
    every file), whether the caller may assign it, and why they may not change it. A file
    the offer names stays removable; one it does not is given only by whoever may assign
    it, never one a policy above closes (``bounds``: ``closed_above``, #1913). A ref no
    file answers to is a row of its own (``available`` false), to remove; ``*``
    (``EVERY_ONTOLOGY``, said by ``every``) is none."""
    refs = set(refs) - {EVERY_ONTOLOGY}
    named: set[str] = set()
    rows: list[dict[str, Any]] = []

    def reason(editable: bool, closed_by: str | None) -> str | None:
        if access is None:
            return "This workspace has no access policy yet."
        if not widen:
            return f"IAM does not let you change {access.name}."
        if closed_by is not None:
            return f"Not offered by {closed_by}: open it there first."
        return None if editable else f"Not yours to assign: {ASSIGNS_ONTOLOGY}."

    for entry in entries:
        hits = _refs_naming(entry, entry["id"], refs)
        named |= hits
        # The platform ontology is every workspace's (#2234): always on, no offer changes it.
        platform = bool(entry.get("platform"))
        # Every file is every file of the catalog: a created ontology is given by its IRI.
        on = platform or (every and not is_created_ontology(entry)) or bool(hits)
        may_give = not platform and entry["id"] in assignable
        closed_by = (
            None
            if platform
            else above_bounds.ontology_closed_by(
                bounds, lambda above, e=entry: bool(_refs_naming(e, e["id"], above))
            )
        )
        editable = (
            not platform
            and access is not None
            and widen
            and (on or (may_give and closed_by is None))
        )
        rows.append(
            {
                "id": entry["id"],
                "label": entry.get("name") or entry["id"],
                "module": entry.get("module"),
                "offered": on,
                "available": True,
                "assignable": may_give,
                "closed_above": closed_by is not None,
                "editable": editable,
                "reason": None if platform else reason(editable, closed_by),
                "platform": platform,
            }
        )
    for ref in sorted(refs - named):
        editable = access is not None and widen
        closed_by = above_bounds.ontology_closed_by(
            bounds, lambda above, r=ref: bool(_refs_naming(None, r, above))
        )
        rows.append(
            {
                "id": ref,
                "label": ref,
                "module": None,
                "offered": True,
                "available": False,
                "assignable": False,
                "closed_above": closed_by is not None,
                "editable": editable,
                "reason": reason(editable, closed_by),
            }
        )
    return sorted(rows, key=lambda row: (str(row["label"]).lower(), row["id"]))


# The agent the platform offers whoever uses agents (Access › Features, Agents).
ABI_AGENT = ("naas_abi", "Abi")


def feature_agents(key: str) -> list[tuple[str, str]]:
    """The Naas Abi agents a feature brings (``naas_abi.agents.feature.registry``): its office
    agent (Files: the Files agent), and for Agents, Abi, the platform's agent."""
    from naas_abi.agents.feature.registry import FEATURE_AGENTS

    items = [("naas_abi", spec.name) for spec in FEATURE_AGENTS if key in spec.feature_keys]
    return [*items, ABI_AGENT] if key == "agents" else items


def with_feature(
    offer: Offer,
    key: str,
    on: bool,
    *,
    agents: bool = True,
    allowed: Callable[[tuple[str, str]], bool] = lambda _item: True,
) -> Offer:
    """``offer`` giving ``key`` (or not), and with it its Naas Abi agents (``feature_agents``):
    a feature given offers those the policies above it allow (``allowed``: an agent they do
    not offer is left out, the feature still given), one taken back takes them back. Not at
    the platform, whose offer is features alone."""
    features = offer.features | {key} if on else offer.features - {key}
    if not agents:
        return replace(offer, features=features)
    brought = {item for item in feature_agents(key) if not on or allowed(item)}
    kept = (offer.agents | brought) if on else (offer.agents - brought)
    return replace(offer, features=features, agents=frozenset(kept))


def _default_org_offer_id() -> str | None:
    """The id of "Default organization access", read from IAM's store as ``api`` (Nexus
    reading its own configuration, as ``platform_offer`` does)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import runtime
    from naas_abi_core.engine.call_context import as_service_account

    with as_service_account("api"):
        return default_org_offer.policy_id(runtime.iam())


def _read_as_api(policy_id: str, organization_access: str) -> tuple[Policy | None, bool]:
    """``policy_id`` as ``api`` reads it (Nexus reading what it is about to write as the
    caller, who IAM checks then), None when gone, and whether it is under the organization's
    access ``organization_access`` in IAM (``container_defaults.is_under``)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import runtime
    from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import is_under

    try:
        with as_service_account("api"):
            iam = runtime.iam()
            policy = iam.get_policy(policy_id)
            return policy, is_under(iam, policy, organization_access)
    except (IAMNotFoundError, ResourceNotFoundError):
        return None, False


@dataclass(frozen=True)
class _Heal:
    """What a write of a workspace's "<W> access" drops first (``_healed``): the
    workspace's container, the documents of its organization's "<O> access" and the
    policies above it (nearest first), whether "<W> access" is under it in IAM (``under``:
    then IAM takes a Deny's part of a wildcard back, and no wildcard is named), what the
    deployment has (``known``, read only when a wildcard needs naming) and what it removes
    from the document as read before the write (``removed``, ``refused_part``), for the
    activity's detail."""

    container: str
    documents: list[Any]
    under: bool = False
    known: Known | None = None
    removed: dict[str, list[str]] = field(default_factory=dict)

    def detail(self, detail: str) -> str:
        """``detail``, and what the write drops first (``healed=features:-documents...``)."""
        if not self.removed:
            return detail
        healed = ";".join(
            f"{section.rstrip('+')}:{'+' if section.endswith('+') else '-'}{','.join(names)}"
            for section, names in sorted(self.removed.items())
        )
        return f"{detail};healed={healed}" if detail else f"healed={healed}"


def _healed(policy: Policy, heal: _Heal) -> Any:
    """``policy`` ("<W> access") without what its organization's access denies (``heal``:
    the workspace's container and its organization's chain, ``workspace_offer.without_denied``):
    a workspace written before its organization denied something (or by an older version,
    issue #2052) is saved again, narrowed. Where "<W> access" is not under its organization's,
    a wildcard a Deny reaches in part is named item by item, or kept when it cannot be (the
    write is then refused: ``_require_named``, issue #2055); under it, IAM accepts the
    wildcard: kept. Its document as it is when nothing is denied."""
    offer = offer_of(policy.document)
    met = without_denied(
        offer, heal.documents, heal.container, heal.known, name_wildcards=not heal.under
    )
    if met == offer:
        return policy.document
    _log.info(
        f"{policy.name} ({policy.id}): dropped what its organization denies: "
        f"{refused_part(offer, met)}"
    )
    return with_offer(policy.document, met)


def _require_named(before: Any, final: Any, heal: _Heal, policy_name: str) -> None:
    """Refuse (``WildcardNotNamedError``, 409) to write ``final`` while it keeps a wildcard
    the document already held (``before``, as healed) that its organization denies in part
    and that could not be named item by item, where "<W> access" is not under its
    organization's: IAM refuses it there (the caller's holdings deny part of it and the
    chain does not take it back), and taking it out whole would take every model or a whole
    module from the workspace (issue #2055). Under its organization's, IAM accepts it: nothing
    is refused here. A wildcard the change adds is IAM's to decide, as any addition; a change
    that takes the wildcard out goes."""
    if heal.under:
        return
    already = partly_denied(offer_of(before), heal.documents, heal.container)
    if not already:
        return
    still = partly_denied(offer_of(final), heal.documents, heal.container)
    left = {
        section: kept
        for section, names in still.items()
        if (kept := [n for n in names if n in already.get(section, ())])
    }
    if left:
        raise WildcardNotNamedError(policy_name, left, listed=heal.known is not None)


@dataclass(frozen=True)
class _PlatformRecord:
    """The platform's defaults, as a container's: "Platform access", no groups."""

    access_policy_id: str
    members_group_id: str | None = None
    admins_group_id: str | None = None


def _workspace_offers(iam: Any) -> Iterator[tuple[str, Any, Offer]]:
    """Every workspace's access policy ("<W> access"), with its owner and its offer, page
    by page. As whoever calls (``api``)."""
    after: str | None = None
    while True:
        page = iam.list_policies(limit=500, after=after)
        for policy in page.items:
            owner = str(getattr(policy, "owner_scope", ""))
            if is_workspace_container(owner):
                yield owner, policy, offer_of(policy.document)
        after = page.next_after
        if not after:
            return


class FeatureAccessService:
    def __init__(
        self,
        gateway: IamGateway,
        store: FeaturePolicyStore,
        audit: AdminAuditLog,
        *,
        container_of: ContainerOf,
        defaults_of: DefaultsOf,
        features: Features,
        ontology_catalog: OntologyCatalog | None = None,
        dataset_catalog: DatasetCatalog | None = None,
        vector_catalog: VectorCatalog | None = None,
        dataset_owners: DatasetOwners | None = None,
        shared_datasets: SharedDatasets | None = None,
        dataset_about: DatasetAbout | None = None,
        known: Callable[[], Awaitable[Known]] | None = None,
    ) -> None:
        self._gateway = gateway
        self._known = known
        self._store = store
        self._audit = audit
        self._container_of = container_of
        self._defaults_of = defaults_of
        self._features = features
        self._ontology_catalog = ontology_catalog
        self._dataset_catalog = dataset_catalog
        self._vector_catalog = vector_catalog
        self._dataset_owners = dataset_owners
        self._shared_datasets = shared_datasets or (lambda: frozenset())
        self._dataset_about = dataset_about or (lambda _names: {})

    # -- reading --------------------------------------------------------------------

    async def _where(self, workspace_id: str) -> tuple[str, Any]:
        """The container and its defaults (its access policy). ``workspace_id`` is a
        workspace's id, an organization's container (``abi:...``, ``org_container``):
        Organization › Access edits "<O> access" as a workspace's pages edit "<W> access";
        or the platform (``PLATFORM``): Platform › Access › Features edits "Platform
        access", what the platform offers its organizations (``platform_offer``); or the
        offer a new organization copies (``DEFAULT_ORGANIZATION``), at the platform too."""
        if workspace_id == DEFAULT_ORGANIZATION:
            policy_id = await run_in_threadpool(_default_org_offer_id)
            if policy_id is None:
                raise IAMNotFoundError(
                    "Default organization access is not made yet: the next start makes it"
                )
            return PLATFORM, _PlatformRecord(policy_id)
        if workspace_id == PLATFORM:
            policy_id = await run_in_threadpool(platform_offer.policy_id)
            if policy_id is None:
                raise IAMNotFoundError("Platform access is not made yet: the next start makes it")
            return PLATFORM, _PlatformRecord(policy_id)
        if is_container(workspace_id):
            # "<O> access": Organization settings and Platform settings (an organization
            # picked atop) edit the same policy; IAM decides who may write what.
            record = await self._defaults_of(workspace_id)
            if record is None:
                raise IAMNotFoundError("Organization not found")
            return workspace_id, record
        container = await self._container_of(workspace_id)
        if container is None:
            raise IAMNotFoundError("Workspace not found")
        return container, await self._defaults_of(container)

    async def read(
        self, user: Any, workspace_id: str, policy_id: str | None = None
    ) -> dict[str, Any]:
        """Each enabled feature: whether the policy edited (``policy_id``, "<W> access"
        by default: the workspace's offer) allows it (Everyone) or not (Nobody), the
        other policies naming it there, whether the ceiling above offers it, and whether
        the caller may change it."""
        container, record = await self._where(workspace_id)
        session = self._gateway.bind(user)
        features = self._feature_keys(container)
        organization = await self._organization_chain(container, workspace_id)
        return await run_in_threadpool(
            self._snapshot,
            session,
            workspace_id,
            container,
            record,
            features,
            policy_id,
            organization,
        )

    async def _organization_chain(self, container: str, workspace_id: str) -> list[Policy]:
        """A workspace's organization's "<O> access" and the policies above it, nearest
        first, read from the organization's record; empty for an organization's own page,
        the platform's or a workspace in no organization."""
        if workspace_id == PLATFORM or is_org_level(workspace_id):
            return []
        ceiling_id = await self._ceiling_id(container, workspace_id)
        return await run_in_threadpool(self._chain, ceiling_id) if ceiling_id else []

    def _target(
        self, container: str, access_id: str | None, policy_id: str | None
    ) -> Policy | None:
        """The policy a page edits: "<W> access" by default (the workspace's offer),
        or another policy the workspace owns, not managed by IAM (what it grants its
        holders, within the offer)."""
        if not policy_id or policy_id == access_id:
            return self._gateway.policy(access_id) if access_id else None
        policy = self._gateway.policy(policy_id)
        if policy is None or policy.owner_scope != container:
            raise IAMNotFoundError("This workspace has no such policy")
        if policy.managed:
            raise ValueError(f"{policy.name} is managed by IAM: it is not edited here")
        return policy

    def _choices(
        self, session: IIAMService, container: str, access: Policy | None
    ) -> list[dict[str, Any]]:
        """The policies a page may edit: "<W> access" first, then the workspace's own
        policies the caller may list, by name."""
        others = sorted(
            (
                p
                for p in self._policies_at(session, container)
                if not p.managed
                and p.owner_scope == container
                and (access is None or p.id != access.id)
            ),
            key=lambda p: p.name.lower(),
        )
        return [_ref(p) for p in ([access] if access is not None else []) + others]

    def _above(self, access_id: str | None, target: Policy | None) -> list[Policy]:
        """The policies bounding ``target`` (the policy edited): above "<W> access" for
        the workspace's offer, "<W> access" and above it for another of its policies (the
        ceiling Features shows, issue #1690)."""
        chain = self._chain(access_id)
        on_offer = target is None or not chain or target.id == chain[0].id
        return chain[1:] if on_offer else chain

    @staticmethod
    def _bounding(
        session: IIAMService,
        workspace_id: str,
        access_id: str | None,
        target: Policy | None,
        above: list[Policy],
    ) -> list[Policy]:
        """The policies whose allow-list a page shows as its ceiling: those above the
        policy edited (``above``); on an organization's "<O> access", which has none, the
        policy itself for a caller who may not widen it (its owners and admins hold it, so
        they only narrow, and see no module or level beyond it, as a workspace's admins see
        what their organization allows). Whoever may change the platform's policies (the
        platform admin) widens it: nothing bounds their page."""
        if (
            above
            or target is None
            or target.id != access_id
            or workspace_id in (PLATFORM, DEFAULT_ORGANIZATION)
            or not is_container(workspace_id)
        ):
            return above
        widens = session.authorize("iam:UpdatePolicy", policy_resource("*", PLATFORM)).allowed
        return [] if widens else [target]

    def _chain(self, policy_id: str | None) -> list[Policy]:
        """The access policy and the policies above it, read as Nexus (the ceiling is
        shown to whoever may see the workspace's configuration)."""
        chain: list[Policy] = []
        while policy_id and len(chain) < MAX_CHAIN:
            policy = self._gateway.policy(policy_id)
            if policy is None:
                break
            chain.append(policy)
            policy_id = policy.parent_id
        return chain

    def _principal(self, principal_id: str) -> dict[str, Any]:
        record = self._gateway.principal(principal_id)
        kind = (
            record.kind
            if record is not None
            else ("group" if principal_id.startswith("grp_") else "user")
        )
        name = (record.display_name or record.name or record.email) if record is not None else None
        return {"id": principal_id, "kind": kind, "name": name or principal_id}

    @staticmethod
    def _policies_at(session: IIAMService, container: str) -> list[Policy]:
        found: list[Policy] = []
        after: str | None = None
        try:
            while len(found) < MAX_POLICY_SCAN:
                page = session.list_policies(after=after, scope=container)
                found += list(page.items)
                after = page.next_after
                if not after:
                    break
        except PermissionDeniedError:
            return []
        return found

    def _can(self, session: IIAMService, container: str, access_id: str | None) -> dict[str, bool]:
        any_policy = policy_resource("*", container)
        any_attachment = attachment_resource("*", "*", container)
        access = self._gateway.policy(access_id) if access_id else None
        widen = (
            access is not None
            and session.authorize(
                "iam:UpdatePolicy", policy_resource(str(access.id), _owner(access, container))
            ).allowed
        )
        return {
            "create": session.authorize("iam:CreatePolicy", any_policy).allowed,
            "attach": session.authorize("iam:AttachPolicy", any_attachment).allowed,
            "detach": session.authorize("iam:DetachPolicy", any_attachment).allowed,
            "widen": widen,
        }

    def _snapshot(
        self,
        session: IIAMService,
        workspace_id: str,
        container: str,
        record: Any,
        features: list[str],
        policy_id: str | None = None,
        organization: Sequence[Policy] = (),
    ) -> dict[str, Any]:
        access_id = getattr(record, "access_policy_id", None)
        members_id = getattr(record, "members_group_id", None)
        can = self._can(session, container, access_id)
        chain = self._chain(access_id)
        # What bounds "<W> access": the policies above it, else (one not under its
        # organization's, issue #2052) its organization's access read from its record.
        upper = chain[1:] or list(organization)
        access = chain[0] if chain else None
        target = self._target(container, access_id, policy_id)
        on_offer = target is None or access is None or target.id == access.id
        if not on_offer and target is not None:
            can = {
                **can,
                "widen": session.authorize(
                    "iam:UpdatePolicy", policy_resource(target.id, _owner(target, container))
                ).allowed,
            }
        offer = offer_of(target.document) if target is not None else Offer()
        grantable = session.grantable(container)
        target_id = target.id if target is not None else access_id
        # The offer new organizations copy is bounded by what the platform offers: no IAM
        # chain (a copy, never a child), Nexus's own ceiling (``platform_offer``).
        platform_ceiling = (
            platform_offer.offered() if workspace_id == DEFAULT_ORGANIZATION else None
        )
        # At the platform, "Platform access" alone: the organizations' own are their pages'.
        others = (
            []
            if container == PLATFORM
            else [
                p
                for p in self._policies_at(session, container)
                if not p.managed and p.id != target_id
            ]
        )
        attached: dict[str, bool] = {}

        def is_attached(policy_id: str) -> bool:
            if policy_id not in attached:
                attached[policy_id] = bool(session.list_attachments(policy_id=policy_id))
            return attached[policy_id]

        rows = []
        for key in features:
            resource = nexus_resource("feature", container=container, id=key)
            also = []
            for other in others:
                effects = {
                    s.effect
                    for s in other.document.statements
                    if names_feature(s, resource, container)
                }
                if effects:
                    also.append(
                        {
                            **_ref(other),
                            "effect": "Deny" if "Deny" in effects else "Allow",
                            "attached": is_attached(other.id),
                        }
                    )
            rows.append(
                self._row(
                    key,
                    resource,
                    container,
                    access=target,
                    offer=offer,
                    can=can,
                    # The ceiling: for "<W> access", what the organization offers (the
                    # chain above it; a workspace in none has nothing above it); for
                    # another policy, what the workspace offers.
                    offered_here=(
                        key in platform_ceiling
                        if platform_ceiling is not None
                        else (
                            (offered(upper, resource, container) if upper else True)
                            if on_offer
                            else (offered(chain, resource, container) if chain else True)
                        )
                    ),
                    held=holds(grantable, resource, container),
                    also=also,
                )
            )
        return {
            "workspace_id": workspace_id,
            "scope": container,
            "access_policy": _ref(access) if access is not None else None,
            # The policy edited, and those that may be ("<W> access" first).
            "policy": _ref(target) if target is not None else None,
            "policies": (
                [_ref(access)]
                if container == PLATFORM and access is not None
                else self._choices(session, container, access)
            ),
            "members_group": self._principal(members_id) if members_id else None,
            "can": can,
            # False for an access policy in an older form (``is_allow_list``): its rows read
            # as written on its page, a write is refused (409).
            "allow_list": _allow_list(target, access_id),
            "features": rows,
        }

    @staticmethod
    def _row(
        key: str,
        resource: str,
        container: str,
        *,
        access: Policy | None,
        offer: Offer,
        can: dict[str, bool],
        offered_here: bool,
        held: bool,
        also: list[dict[str, Any]],
    ) -> dict[str, Any]:
        label = feature_label(key)
        in_section = key in offer.features
        # Allowed by "<W> access" otherwise than by its Features section (a ceiling
        # of an older version, a statement written on its page): shown, not rewritten.
        by_hand = access is not None and not in_section and offered([access], resource, container)
        choice = "everyone" if in_section or by_hand else "nobody"
        reason: str | None = None
        if access is None:
            reason = "This workspace has no access policy yet."
        elif by_hand:
            reason = f"{access.name} allows {label} on its policy page: change it there."
        elif not held and (offered_here or not in_section):
            # Taking back what the organization refuses needs no holding: it only narrows
            # (issue #2052). Giving it is refused (``_refusal``: not offered).
            reason = f"You do not hold {label} here, so you cannot give it or take it back."
        elif not can["widen"]:
            reason = f"IAM does not let you change {access.name}."
        return {
            "key": key,
            "label": label,
            "choice": choice,
            # Who gets it where it is offered: the levels that have it.
            "levels": levels.levels_with(key),
            "principals": [],
            "policy": _ref(access) if access is not None else None,
            "hand_edited": by_hand,
            "offered": offered_here,
            "held": held,
            "editable": reason is None,
            "reason": reason,
            "also": also,
        }

    # -- changing -------------------------------------------------------------------

    async def save(
        self,
        user: Any,
        workspace_id: str,
        changes: Sequence[FeatureChange],
        policy_id: str | None = None,
    ) -> dict[str, Any]:
        """Apply each change, feature by feature, as the caller, to the policy edited
        (``policy_id``, "<W> access" by default); a refused one is named in ``errors``
        and the others still apply. Answers the state after. A caller IAM does not let
        change the policy is refused first (``PermissionDeniedError``, 403), before
        anything of it is read."""
        container, record = await self._where(workspace_id)
        features = self._feature_keys(container)
        check_changes(changes, features)
        # Who may not change the policy reads nothing of it here, even by a save that
        # changes nothing.
        access_id = getattr(record, "access_policy_id", None)
        edited = await run_in_threadpool(self._target, container, access_id, policy_id)
        if edited is None:
            raise IAMNotFoundError("This workspace has no access policy yet")
        await self._may_change(user, container, edited)
        before = await self.read(user, workspace_id, policy_id)
        target_id = (before.get("policy") or {}).get("id")
        # The policies above the one written: a feature's agents go in where they allow them.
        target = await run_in_threadpool(self._gateway.policy, target_id) if target_id else None
        above = (
            await run_in_threadpool(self._chain, target.parent_id)
            if target is not None and target.parent_id
            else []
        )

        def agent_allowed(item: tuple[str, str]) -> bool:
            resource = module_scopes.scope_resource(
                module_scopes.AGENT, item[0], item[1], container=container
            )
            use_agent = f"{module_scopes.SERVICE}:{module_scopes.USE_ACTION[module_scopes.AGENT]}"
            return not above or offered(above, resource, container, use_agent)

        rows = {row["key"]: row for row in before["features"]}
        errors: dict[str, str] = {}
        for change in changes:
            row = rows[change.feature]
            refusal = self._refusal(row, change, before)
            if refusal is not None:
                errors[change.feature] = refusal
                continue
            if (change.choice == "everyone") == (row["choice"] == "everyone"):
                continue
            try:
                await self._set_offer(
                    user,
                    workspace_id,
                    target_id,
                    f"feature-access.{change.choice}",
                    f"{workspace_id}/{change.feature}",
                    lambda offer, key=change.feature, on=change.choice == "everyone": with_feature(
                        offer, key, on, agents=workspace_id != PLATFORM, allowed=agent_allowed
                    ),
                    access_id=getattr(record, "access_policy_id", None),
                )
            except (PermissionDeniedError, IAMNotFoundError, IAMConflictError, ValueError) as exc:
                errors[change.feature] = str(exc)
        if workspace_id == PLATFORM:
            # What every organization may offer changed: read at the next question.
            platform_offer.forget()
        after = await self.read(user, workspace_id, policy_id)
        return {**after, "errors": errors}

    async def _may_change(self, user: Any, container: str, policy: Policy) -> None:
        """Refuse (``PermissionDeniedError``) a caller IAM does not let change ``policy``
        (``iam:UpdatePolicy``, asked as the caller), before a save reads anything of it:
        the refusal names nothing of it. IAM checks the write itself again."""
        session = self._gateway.bind(user)
        resource = policy_resource(policy.id, _owner(policy, container))
        decision = await run_in_threadpool(session.authorize, "iam:UpdatePolicy", resource)
        if not decision.allowed:
            raise PermissionDeniedError(message=CHANGE_REFUSED)

    def _feature_keys(self, container: str) -> list[str]:
        """The features a page lists: at the platform, every known one but the pinned
        (Platform access switches them); elsewhere, those the platform offers."""
        if container == PLATFORM:
            return [key for key in KNOWN_FEATURE_KEYS if key not in PINNED_FEATURES]
        return list(self._features())

    @staticmethod
    def _refusal(row: dict[str, Any], change: FeatureChange, state: dict[str, Any]) -> str | None:
        if change.choice == "only":
            return ONLY_REFUSED.format(label=row["label"])
        if not row["editable"]:
            return row["reason"]
        if change.choice != "nobody" and not row["offered"]:
            edited, access = state.get("policy"), state.get("access_policy")
            if edited and access and edited.get("id") != access.get("id"):
                return (
                    f"{row['label']} is not offered in this workspace: "
                    f"{access.get('name')} allows it first."
                )
            return (
                f"{row['label']} is not offered in this workspace's organization: "
                "a platform administrator widens it first."
            )
        return None

    async def _set_offer(
        self,
        user: Any,
        workspace_id: str,
        policy_id: str | None,
        operation: str,
        resource_id: str,
        change: Callable[[Offer], Offer],
        *,
        access_id: str | None,
        detail: str = "",
    ) -> None:
        """Rewrite the sections of ``policy_id`` ("<W> access", or another policy of the
        workspace) as the caller, audited first: read again here, so a change made meanwhile
        is kept (and the revision checked). ``access_id``: the container's access policy,
        refused when it is no allow-list (``_set_document``)."""
        await self._set_document(
            user,
            policy_id,
            operation,
            resource_id,
            lambda document: with_offer(document, change(offer_of(document))),
            access_id=access_id,
            detail=detail,
            workspace_id=workspace_id,
        )

    async def _organization_above(
        self, workspace_id: str | None, policy_id: str | None, access_id: str | None
    ) -> _Heal | None:
        """For a write of a workspace's "<W> access" (``policy_id`` is ``access_id``), the
        workspace's container and the documents of its organization's "<O> access" and the
        policies above that, nearest first: what the write drops first (``_healed``). Read
        from the organization's record, not the IAM chain of "<W> access", which may not
        reach it, and whether "<W> access" is under it in IAM. What the deployment has is read
        when a wildcard of the offer needs naming item by item (not under it). None for any
        other write, or a workspace in no organization."""
        if (
            not workspace_id
            or not policy_id
            or policy_id != access_id
            or workspace_id == PLATFORM
            or is_org_level(workspace_id)
        ):
            return None
        container = await self._container_of(workspace_id)
        if container is None:
            return None
        chain = await self._organization_chain(container, workspace_id)
        if not chain:
            return None
        documents = [policy.document for policy in chain]
        current, under = await run_in_threadpool(_read_as_api, policy_id, chain[0].id)
        if current is None:
            return _Heal(container, documents)
        offer = offer_of(current.document)
        # A wildcard is named only where IAM refuses it as it is (not under the
        # organization's access), and what the deployment has read only then (#2055).
        known = (
            await self._known_items()
            if not under and partly_denied(offer, documents, container)
            else None
        )
        met = without_denied(offer, documents, container, known, name_wildcards=not under)
        return _Heal(container, documents, under, known, refused_part(offer, met))

    async def _known_items(self) -> Known | None:
        """What the deployment has (``container_defaults.deployment_known``, or the one
        given); None when it cannot be read."""
        try:
            if self._known is not None:
                return await self._known()
            from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
                deployment_known,
            )

            return await deployment_known()
        except Exception:  # noqa: BLE001 - a wildcard not named is kept, the write refused
            _log.warning("What the deployment has is not known", exc_info=True)
            return None

    async def _set_document(
        self,
        user: Any,
        policy_id: str | None,
        operation: str,
        resource_id: str,
        change: Callable[[Any], Any],
        *,
        access_id: str | None,
        detail: str = "",
        workspace_id: str | None = None,
    ) -> None:
        """Rewrite the document of ``policy_id`` (``change(document) -> document``) as the
        caller, audited first: read again here, so a change made meanwhile is kept (and
        the revision checked). The container's access policy (``access_id``) that is no
        allow-list yet is not rewritten (``NotAnAllowListError``, 409): its sections would
        say what it does not decide. A workspace's "<W> access" (``workspace_id``) first
        drops what its organization's access denies (``_healed``), then ``change`` applies:
        a write is never refused for a name the organization denies and the change only
        keeps, and what the change adds is IAM's to check as ever."""
        if not policy_id:
            raise IAMNotFoundError("This workspace has no access policy yet")
        above = await self._organization_above(workspace_id, policy_id, access_id)

        def write(session: IIAMService) -> None:
            policy = session.get_policy(policy_id)
            if policy.id == access_id and not is_allow_list(policy.document):
                raise NotAnAllowListError(older_form(policy.name))
            document = _healed(policy, above) if above is not None else policy.document
            final = change(document)
            if above is not None:
                _require_named(document, final, above, policy.name)
            session.update_policy(
                policy.id,
                expected_revision=policy.revision,
                document=final,
            )

        if above is not None:
            detail = above.detail(detail)
        await self._change(user, operation, resource_id, write, detail=detail)
        AUTHZ.forget_offers()  # what the workspace's lists show (``filter_scopes``)

    # -- agents, apps, workflows and pipelines ----------------------------------------

    async def read_offer(
        self, user: Any, workspace_id: str, policy_id: str | None = None
    ) -> dict[str, Any]:
        """The agents, apps, workflows and pipelines the policy edited (``policy_id``,
        "<W> access" by default: the workspace's offer) allows by name (or whole
        module), and whether the caller may change them."""
        container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)
        session = self._gateway.bind(user)
        listing = await self._ontology_listing(user, workspace_id)

        def snapshot() -> dict[str, Any]:
            access = self._gateway.policy(access_id) if access_id else None
            target = self._target(container, access_id, policy_id)
            offer = offer_of(target.document) if target is not None else Offer()
            widen = (
                target is not None
                and session.authorize(
                    "iam:UpdatePolicy", policy_resource(target.id, _owner(target, container))
                ).allowed
            )
            above = self._above(access_id, target)
            bounding = self._bounding(session, workspace_id, access_id, target, above)
            allow_list = _allow_list(target, access_id)
            # What the policies above leave open of the models, sources and ontology files
            # (#1913): what they close shows closed, by the nearest that closes it.
            bounds = above_bounds.bounds_of(above)
            available = listed_chat_models()
            return {
                "workspace_id": workspace_id,
                "scope": container,
                "access_policy": _ref(access) if access is not None else None,
                "policy": _ref(target) if target is not None else None,
                # At the platform, the policy edited alone: the organizations' own are
                # their pages'.
                "policies": (
                    [_ref(access)]
                    if container == PLATFORM and access is not None
                    else self._choices(session, container, access)
                ),
                "editable": widen,
                # False for an access policy in an older form (a wildcard ceiling): it narrows
                # nothing, so everything is allowed, and its items are not switched here
                # (``is_allow_list``; a write is refused, 409).
                "allow_list": allow_list,
                "whole_module": WHOLE_MODULE,
                "offered": _offer_json(offer),
                # What the policies above allow of the modules (None: nothing bounds it):
                # a workspace's settings show and offer that alone (issue #1690); an
                # organization's owners and admins, what "<O> access" allows (``_bounding``).
                "ceiling": _ceiling_json(
                    # Its own allow-list as written (caps and every-file statements aside);
                    # none when it is no allow-list (it bounds nothing).
                    (offer if allow_list else None)
                    if bounding and bounding[0] is target
                    else ceiling_of([p.document for p in bounding])
                ),
                # Each search source the policies above close, by the nearest closing it.
                "search_sources_closed": sources_closed(bounds),
                "files": file_rows(
                    offer,
                    organization=org_of(container),
                    # What the caller holds, given grants left out (IAM's ``grantable``).
                    grantable=session.grantable(PLATFORM) if widen else [],
                    access=target,
                    widen=widen,
                ),
                "my_files": my_files_json(),
                # Settings › Graphs edits it: shown here, not changed.
                "graphs": given_graphs.summary(offer),
                "models": models_json(offer, available, bounds),
                # Settings › Maps › Access edits it: shown here, not changed.
                "maps": given_maps.summary(offer),
                "ontologies": self._ontologies_json(
                    offer,
                    listing,
                    target,
                    widen,
                    bounds=bounds,
                    every=(
                        target is not None
                        and (
                            ontologies_offer.has_every_file(target.document)
                            if is_org_level(workspace_id)
                            else EVERY_ONTOLOGY in offer.ontologies
                        )
                    ),
                ),
            }

        return await run_in_threadpool(snapshot)

    async def save_offer(
        self,
        user: Any,
        workspace_id: str,
        changes: Sequence[OfferChange],
        policy_id: str | None = None,
    ) -> dict[str, Any]:
        """Offer (or stop offering) each item, in one write of "<W> access" as the
        caller: IAM refuses an item the caller does not hold
        (``PermissionDeniedError``, 403) or one beyond the organization's access
        (``ValueError``, 422), and then nothing changes."""
        check_offer_changes(changes)
        container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)
        target = await run_in_threadpool(self._target, container, access_id, policy_id)

        def apply(offer: Offer) -> Offer:
            items = {kind: set(offer.items(kind)) for kind in SECTIONS}
            for c in changes:
                (items[c.kind].add if c.offered else items[c.kind].discard)((c.module, c.name))
            return replace(offer, **{kind: frozenset(v) for kind, v in items.items()})

        detail = ",".join(
            f"{'+' if c.offered else '-'}{c.kind}:{c.module}/{c.name}" for c in changes
        )
        await self._set_offer(
            user,
            workspace_id,
            target.id if target is not None else None,
            "workspace-offer.update",
            workspace_id,
            apply,
            access_id=access_id,
        )
        state = await self.read_offer(user, workspace_id, policy_id)
        _log.info(f"Offer of {workspace_id} changed: {detail}")
        return state

    async def _edited_id(self, container: str, record: Any, policy_id: str | None) -> str | None:
        """The id of the policy a page writes: "<W> access" by default, or another policy
        of the workspace (``_target``: the settings column's Policy picker)."""
        access_id = getattr(record, "access_policy_id", None)
        if not policy_id or policy_id == access_id:
            return access_id
        target = await run_in_threadpool(self._target, container, access_id, policy_id)
        return target.id if target is not None else None

    async def save_search_sources(
        self,
        user: Any,
        workspace_id: str,
        changes: Mapping[str, bool],
        policy_id: str | None = None,
    ) -> dict[str, Any]:
        """Offer (or stop offering) search sources (``search.sources``), in one write
        of "<W> access" (or ``policy_id``, another policy of the workspace) as the
        caller: as ``save_offer``, IAM refuses a source the caller does not hold (403)
        or one beyond the organization's access (422)."""
        check_source_changes(changes)
        container, record = await self._where(workspace_id)
        edited = await self._edited_id(container, record, policy_id)

        def apply(offer: Offer) -> Offer:
            on = {s for s, offered in changes.items() if offered}
            off = {s for s, offered in changes.items() if not offered}
            return replace(offer, search_sources=(offer.search_sources | on) - off)

        await self._set_offer(
            user,
            workspace_id,
            edited,
            "workspace-offer.search-sources",
            workspace_id,
            apply,
            access_id=getattr(record, "access_policy_id", None),
        )
        detail = ",".join(f"{'+' if v else '-'}{k}" for k, v in sorted(changes.items()))
        _log.info(f"Search sources of {workspace_id} changed: {detail}")
        return await self.read_offer(user, workspace_id, policy_id)

    async def set_files(
        self,
        user: Any,
        workspace_id: str,
        changes: Mapping[str, str],
        policy_id: str | None = None,
    ) -> dict[str, Any]:
        """Give the workspace's people Organization, Platform or System Files
        (``{section: mode}``), in one write of "<W> access" as the caller: IAM refuses
        a section the change widens that the caller does not hold (403); narrowing or
        removing one needs only the right to change the policy. ``policy_id``: another
        policy of the workspace, written so instead. Answers the offer after."""
        check_file_changes(changes)
        container, record = await self._where(workspace_id)
        edited = await self._edited_id(container, record, policy_id)
        organization = org_of(container)
        if organization is None and changes.get(ORG_FILES, OFF) != OFF:
            raise ValueError(
                "This workspace belongs to no organization: it has no Organization Files"
            )

        def apply(offer: Offer) -> Offer:
            for key, mode in changes.items():
                offer = with_file_mode(offer, key, mode, organization)  # type: ignore[arg-type]
            return offer

        await self._set_offer(
            user,
            workspace_id,
            edited,
            "workspace-offer.files",
            workspace_id,
            apply,
            access_id=getattr(record, "access_policy_id", None),
            detail=",".join(f"{k}={v}" for k, v in sorted(changes.items())),
        )
        _log.info(f"Files given by {workspace_id}: {dict(sorted(changes.items()))}")
        return await self.read_offer(user, workspace_id, policy_id)

    async def set_models(
        self,
        user: Any,
        workspace_id: str,
        models: Sequence[str],
        default: str | None,
        policy_id: str | None = None,
    ) -> dict[str, Any]:
        """The chat models the workspace uses (``*``: every model its people's model
        sets allow) and its default model, which a model it does not offer is switched
        to (``iam/workspace_models``), in one write of "<W> access" as the caller: IAM
        refuses a model beyond the organization's access (422) or one the caller does not
        hold (403). A list needs one of its models as the default (422). Answers the
        offer after."""
        from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_models import validated

        wanted, wanted_default = validated(models, default)
        container, record = await self._where(workspace_id)
        edited = await self._edited_id(container, record, policy_id)
        await self._set_offer(
            user,
            workspace_id,
            edited,
            "workspace-offer.models",
            workspace_id,
            lambda offer: replace(offer, models=wanted, default_model=wanted_default),
            access_id=getattr(record, "access_policy_id", None),
            detail=f"models={','.join(sorted(wanted))},default={wanted_default or '-'}",
        )
        _log.info(f"Models of {workspace_id}: {sorted(wanted)}, default {wanted_default}")
        return await self.read_offer(user, workspace_id, policy_id)

    async def set_ontologies(self, user: Any, workspace_id: str, refs: Sequence[str]) -> Offer:
        """The ontology files the workspace offers (Settings › Ontologies, by ref), in one
        write of "<W> access" as the caller: IAM refuses a file beyond the organization's
        offer (422) or one the caller does not hold (403). Answers the offer after."""
        # The platform ontology is every workspace's (#2234): never written in an offer.
        cleaned = (str(r).strip() for r in refs)
        wanted = frozenset(r for r in cleaned if r and not is_platform_ontology(r))
        _container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)
        if EVERY_ONTOLOGY in wanted:
            # IAM bounds every file to what the chain names; said here rather than offered
            # in name only (#2016).
            above = await run_in_threadpool(self._above, access_id, None)
            closed_by = above_bounds.every_ontology_closed_by(above_bounds.bounds_of(above))
            if closed_by is not None:
                raise ValueError(
                    f"{closed_by} offers some ontology files only: this workspace offers "
                    "every file once it offers every one."
                )
        else:
            # Each file named: said here when they do not fit IAM's policy limit (#2016).
            policy = await run_in_threadpool(self._gateway.policy, access_id) if access_id else None
            if policy is not None:
                document = with_offer(
                    policy.document, replace(offer_of(policy.document), ontologies=wanted)
                )
                if _document_bytes(document) > MAX_DOCUMENT_BYTES:
                    raise ValueError(
                        f"Naming these {len(wanted)} ontology files goes beyond IAM's policy "
                        f"limit ({MAX_DOCUMENT_BYTES // 1024} KB): offer every ontology "
                        "instead, or fewer files."
                    )
        await self._set_offer(
            user,
            workspace_id,
            access_id,
            "workspace-offer.ontologies",
            workspace_id,
            lambda offer: replace(offer, ontologies=wanted),
            access_id=access_id,
        )
        _log.info(f"Ontologies of {workspace_id}: {len(wanted)} offered")
        policy = await run_in_threadpool(self._gateway.policy, access_id)
        return offer_of(policy.document)

    # -- datasets ----------------------------------------------------------------------

    async def _ceiling_id(self, container: str, workspace_id: str) -> str | None:
        """The policy just above the one a page edits: for a workspace, its organization's
        "<O> access"; none for an organization's own (it has no parent) or a workspace in no
        organization. The policies above it are its chain."""
        if is_container(workspace_id):
            return None
        org = org_of(container)
        if org is None:
            return None
        record = await self._defaults_of(org_container(org))
        return getattr(record, "access_policy_id", None)

    @staticmethod
    def _edits_own_access(workspace_id: str, edited_id: str | None, access_id: str | None) -> bool:
        """Whether a Datasets or Vectors page edits a workspace's own "<W> access", whose
        given section it writes (#1935). An organization's page, the platform's and another
        policy of the workspace close only: a given statement is a workspace bound's."""
        return (
            not is_container(workspace_id)
            and workspace_id not in (PLATFORM, DEFAULT_ORGANIZATION)
            and edited_id is not None
            and edited_id == access_id
        )

    async def _dataset_tables(self, workspace_id: str) -> tuple[list[tuple[str, str]], str | None]:
        if self._dataset_catalog is None:
            return [], "This deployment lists no dataset."
        try:
            return list(await self._dataset_catalog()), None
        except Exception:  # noqa: BLE001 - said on the page, the offer still read
            _log.warning(f"Datasets of {workspace_id} not listed", exc_info=True)
            return [], "The datasets could not be listed."

    def _closed_above(
        self, nearest: Sequence[Policy], ceiling: Policy | None, field: str
    ) -> tuple[frozenset[str], dict[str, str]]:
        """What the policies above the one edited close (``field``: ``datasets_closed`` or
        ``vectors_closed``): ``nearest`` ("<W> access" above another policy of the workspace),
        then ``ceiling`` and the policies above it (an organization's access); and, by entry
        (lower case), the name of the nearest that closes it."""
        closed: frozenset[str] = frozenset()
        names: dict[str, str] = {}
        chain = [*nearest, *(self._chain(ceiling.id) if ceiling is not None else [])]
        for policy in chain:
            entries = getattr(offer_of(policy.document), field)
            closed = closed | entries
            for entry in entries:
                names.setdefault(entry.lower(), policy.name)
        return closed, names

    def _ceilings(self, ceiling_id: str | None) -> list[str]:
        """``ceiling_id`` and the policies above it, nearest first."""
        return [str(policy.id) for policy in self._chain(ceiling_id)] if ceiling_id else []

    async def read_datasets(
        self, user: Any, workspace_id: str, policy_id: str | None = None
    ) -> dict[str, Any]:
        """The dataset namespaces of the deployment and whether the workspace uses each.

        On a workspace's own page ("<W> access"): its own namespaces (always), the shared
        ones and those its offer gives, less what it or "<O> access" above it closes
        (``given_dataset_rows``); and what the caller may give (who holds it), take back or
        close. On an organization's page (``workspace_id`` its container), or another
        policy of the workspace (``policy_id``), what it closes (``dataset_rows``): a
        namespace "<W> access" (or the organization) closes is closed above it."""
        container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)
        edited_id = await self._edited_id(container, record, policy_id)
        ceiling_id = await self._ceiling_id(container, workspace_id)
        session = self._gateway.bind(user)
        tables, error = await self._dataset_tables(workspace_id)
        gives = self._edits_own_access(workspace_id, edited_id, access_id)
        owners: Mapping[str, Any] = {}
        if gives and self._dataset_owners is not None:
            names = sorted({ns for ns, _n in tables})
            try:
                owners = await self._dataset_owners(names)
            except Exception:  # noqa: BLE001 - shown without owners, said on the page
                _log.warning(f"Dataset owners of {workspace_id} not read", exc_info=True)
                error = error or "Whose each namespace is could not be read."

        def snapshot() -> dict[str, Any]:
            access = self._gateway.policy(access_id) if access_id else None
            org_above = self._gateway.policy(ceiling_id) if ceiling_id else None
            if not edited_id:
                edited = None
            elif edited_id == access_id:
                edited = access
            else:
                edited = self._gateway.policy(edited_id)
            offer = offer_of(edited.document) if edited is not None else Offer()
            # Another policy works within "<W> access": what the workspace closes is closed above.
            above = org_above
            nearest: list[Policy] = []
            if edited is not None and access is not None and edited.id != access.id:
                nearest, above = [access], access
            above_closed, closed_by = self._closed_above(nearest, org_above, "datasets_closed")
            editable = (
                edited is not None
                and session.authorize(
                    "iam:UpdatePolicy", policy_resource(edited.id, _owner(edited, container))
                ).allowed
            )
            above_name = above.name if above is not None else None
            if gives:
                grantable = session.grantable(PLATFORM) if editable else []
                rows = given_dataset_rows(
                    tables,
                    offer.datasets,
                    offer.datasets_closed,
                    above_closed,
                    workspace_id=workspace_id,
                    shared=self._shared_datasets(),
                    owners=owners,
                    editable=editable,
                    givable=lambda entry: holds_statements(
                        grantable, given_datasets.statements(given=[entry])
                    ),
                    above=above_name,
                    closed_by=closed_by,
                )
            else:
                rows = dataset_rows(
                    tables,
                    offer.datasets_closed,
                    above_closed,
                    editable=editable,
                    above=above_name,
                    closed_by=closed_by,
                )
            said = self._dataset_about([row["namespace"] for row in rows])
            for row in rows:
                about = said.get(row["namespace"]) or {}
                row["label"] = about.get("label")
                row["description"] = about.get("description")
            return {
                "workspace_id": workspace_id,
                "scope": container,
                "access_policy": _ref(access) if access is not None else None,
                "policy": _ref(edited) if edited is not None else None,
                "ceiling": _ref(above) if above is not None else None,
                "editable": editable,
                "gives": gives,
                # False for an access policy in an older form (``is_allow_list``): what it
                # closes is not changed here (409).
                "allow_list": _allow_list(edited, access_id),
                "rows": rows,
                "error": error,
            }

        return await run_in_threadpool(snapshot)

    async def set_datasets(
        self,
        user: Any,
        workspace_id: str,
        changes: Mapping[str, bool],
        policy_id: str | None = None,
    ) -> dict[str, Any]:
        """Use (or stop using) dataset namespaces or single datasets (``{entry: offered}``),
        in one write of "<W> access" (or "<O> access") as the caller.

        On a workspace's own page (#1935): using one the workspace is not given gives it
        (``GivenDatasets``; IAM's held check: only who holds it, the platform admin) and
        reopens it where closed; using a shared one reopens it. Stopping takes a given one
        back (a workspace admin may), and closes a shared one or a dataset of a namespace
        used whole (``OfferDatasetsDeny``). A workspace's own namespace is always used
        (``ValueError``: 422). Elsewhere (an organization's page, another policy of the
        workspace: ``policy_id``) it closes and reopens only. A namespace the organization
        (or "<W> access", for another policy) closes is not reopened here (``ValueError``:
        422); IAM's own rules apply to the write: reopening lifts a Deny of the bound, the
        platform admin's alone. Answers the datasets after."""
        if not changes:
            raise ValueError("Name a dataset namespace to change")
        bad = [ns for ns in changes if not given_datasets.valid_entry(ns)]
        if bad:
            raise ValueError(f"Not a dataset namespace or dataset: {', '.join(sorted(bad))}")
        container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)
        edited_id = await self._edited_id(container, record, policy_id)
        ceiling_id = await self._ceiling_id(container, workspace_id)
        # The policies above the one written: the organization's, and "<W> access" for
        # another.
        ceilings = await run_in_threadpool(self._ceilings, ceiling_id)
        if access_id and edited_id != access_id:
            ceilings.append(access_id)
        if ceilings and any(changes.values()):
            for above_id in ceilings:
                above = await run_in_threadpool(self._gateway.policy, above_id)
                closed_above = offer_of(above.document).datasets_closed
                blocked = sorted(
                    entry for entry, on in changes.items() if on and _closes(closed_above, entry)
                )
                if blocked:
                    raise ValueError(
                        f"{', '.join(blocked)}: not offered by {above.name}; open it there first."
                    )
        if self._edits_own_access(workspace_id, edited_id, access_id):
            await self._give_datasets(user, workspace_id, access_id, changes)
            return await self.read_datasets(user, workspace_id, policy_id)

        def change(offer: Offer) -> Offer:
            closed = set(offer.datasets_closed)
            for entry, on in changes.items():
                namespace, name = given_datasets.split_entry(entry)
                in_namespace = {
                    e
                    for e in closed
                    if given_datasets.split_entry(e)[0].lower() == namespace.lower()
                }
                if name is None:
                    # The whole namespace. Closing covers its datasets and keeps their own
                    # closures (taking one out lifts a Deny, the platform admin's alone);
                    # reopening offers it whole.
                    if on:
                        closed -= in_namespace
                    else:
                        closed = {e for e in closed if e.lower() != namespace.lower()} | {namespace}
                    continue
                if any(given_datasets.split_entry(e)[1] is None for e in in_namespace):
                    if on:
                        raise ValueError(
                            f"{entry}: its namespace {namespace} is not offered; offer it first."
                        )
                    continue  # closed already, with its namespace
                closed = {e for e in closed if e.lower() != entry.lower()}
                if not on:
                    closed.add(entry)
            return replace(offer, datasets_closed=frozenset(closed))

        await self._set_offer(
            user,
            workspace_id,
            edited_id,
            "workspace-offer.datasets",
            workspace_id,
            change,
            access_id=access_id,
            detail=",".join(f"{'+' if on else '-'}{ns}" for ns, on in sorted(changes.items())),
        )
        _log.info(f"Datasets of {workspace_id}: {dict(changes)}")
        return await self.read_datasets(user, workspace_id, policy_id)

    async def _give_datasets(
        self, user: Any, workspace_id: str, access_id: str | None, changes: Mapping[str, bool]
    ) -> None:
        """``set_datasets`` on a workspace's own "<W> access": give, take back, close."""
        shared = self._shared_datasets()
        namespaces = sorted({given_datasets.split_entry(e)[0] for e in changes})
        owners = await self._dataset_owners(namespaces) if self._dataset_owners else {}
        own = sorted(
            entry
            for entry in changes
            if (owner := owners.get(given_datasets.split_entry(entry)[0])) is not None
            and owner.is_of(workspace_id)
        )
        if own:
            raise ValueError(f"{', '.join(own)}: the workspace's own, always used.")
        anothers = sorted(
            entry
            for entry, on in changes.items()
            if on and owners.get(given_datasets.split_entry(entry)[0]) is not None
        )
        if anothers:
            raise ValueError(f"{', '.join(anothers)}: another workspace's own, or a person's.")

        def lower(entries: Iterable[str]) -> set[str]:
            return {e.lower() for e in entries}

        def change(offer: Offer) -> Offer:
            given, closed = set(offer.datasets), set(offer.datasets_closed)
            for entry, on in changes.items():
                namespace, name = given_datasets.split_entry(entry)
                key = namespace.lower()
                in_given = {e for e in given if given_datasets.split_entry(e)[0].lower() == key}
                whole = any(given_datasets.split_entry(e)[1] is None for e in in_given)
                is_shared = key in shared
                if name is None:
                    if on:
                        # Reopened where closed, then given whole unless shared.
                        closed = {
                            e for e in closed if given_datasets.split_entry(e)[0].lower() != key
                        }
                        if not is_shared and not whole:
                            given = (given - in_given) | {namespace}
                    elif in_given:
                        # Taken back: a narrowing, any admin of the workspace's. Its
                        # closures stay (lifting a Deny is the platform admin's).
                        given -= in_given
                    elif is_shared:
                        closed = {e for e in closed if e.lower() != key} | {namespace}
                    continue
                if any(e.lower() == key for e in closed):
                    if on:
                        raise ValueError(
                            f"{entry}: its namespace {namespace} is not offered; offer it first."
                        )
                    continue  # closed already, with its namespace
                if on:
                    closed = {e for e in closed if e.lower() != entry.lower()}
                    if not is_shared and not whole and entry.lower() not in lower(in_given):
                        given.add(entry)
                elif entry.lower() in lower(in_given):
                    given = {e for e in given if e.lower() != entry.lower()}
                elif whole or is_shared:
                    closed.add(entry)
            return replace(offer, datasets=frozenset(given), datasets_closed=frozenset(closed))

        await self._set_offer(
            user,
            workspace_id,
            access_id,
            "workspace-offer.datasets",
            workspace_id,
            change,
            access_id=access_id,
            detail=",".join(f"{'+' if on else '-'}{ns}" for ns, on in sorted(changes.items())),
        )
        _log.info(f"Datasets of {workspace_id}: {dict(changes)}")

    async def read_vectors(
        self, user: Any, workspace_id: str, policy_id: str | None = None
    ) -> dict[str, Any]:
        """The vector collections the caller lists that belong to no workspace, and whether
        the workspace uses each. On a workspace's own page ("<W> access"): those its offer
        gives (``GivenVectors``), less what it or "<O> access" above it closes, and what
        the caller may give (who holds it, the platform admin) or take back
        (``given_vector_rows``). On an organization's page (``workspace_id`` its container)
        or another policy of the workspace (``policy_id``), what it closes. A workspace's
        own collections are not rows: always its own."""
        container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)
        edited_id = await self._edited_id(container, record, policy_id)
        ceiling_id = await self._ceiling_id(container, workspace_id)
        session = self._gateway.bind(user)
        collections: list[str] = []
        error: str | None = None
        if self._vector_catalog is None:
            error = "This deployment lists no vector collection."
        else:
            try:
                collections = list(await self._vector_catalog())
            except Exception:  # noqa: BLE001 - said on the page, the closures still read
                _log.warning(f"Vector collections of {workspace_id} not listed", exc_info=True)
                error = "The vector collections could not be listed."

        gives = self._edits_own_access(workspace_id, edited_id, access_id)

        def snapshot() -> dict[str, Any]:
            access = self._gateway.policy(access_id) if access_id else None
            org_above = self._gateway.policy(ceiling_id) if ceiling_id else None
            if not edited_id:
                edited = None
            elif edited_id == access_id:
                edited = access
            else:
                edited = self._gateway.policy(edited_id)
            offer = offer_of(edited.document) if edited is not None else Offer()
            # Another policy works within "<W> access": what the workspace closes is closed above.
            above = org_above
            nearest: list[Policy] = []
            if edited is not None and access is not None and edited.id != access.id:
                nearest, above = [access], access
            above_closed, closed_by = self._closed_above(nearest, org_above, "vectors_closed")
            editable = (
                edited is not None
                and session.authorize(
                    "iam:UpdatePolicy", policy_resource(edited.id, _owner(edited, container))
                ).allowed
            )
            above_name = above.name if above is not None else None
            if gives:
                grantable = session.grantable(PLATFORM) if editable else []
                rows = given_vector_rows(
                    collections,
                    offer.vectors,
                    offer.vectors_closed,
                    above_closed,
                    editable=editable,
                    givable=lambda name: holds_statements(
                        grantable, given_vectors.statements(given=[name])
                    ),
                    above=above_name,
                    closed_by=closed_by,
                )
            else:
                rows = vector_rows(
                    collections,
                    offer.vectors_closed,
                    above_closed,
                    editable=editable,
                    above=above_name,
                    closed_by=closed_by,
                )
            return {
                "workspace_id": workspace_id,
                "scope": container,
                "access_policy": _ref(access) if access is not None else None,
                "policy": _ref(edited) if edited is not None else None,
                "ceiling": _ref(above) if above is not None else None,
                "editable": editable,
                "gives": gives,
                # False for an access policy in an older form (``is_allow_list``): what it
                # closes is not changed here (409).
                "allow_list": _allow_list(edited, access_id),
                "rows": rows,
                "error": error,
            }

        return await run_in_threadpool(snapshot)

    async def set_vectors(
        self,
        user: Any,
        workspace_id: str,
        changes: Mapping[str, bool],
        policy_id: str | None = None,
    ) -> dict[str, Any]:
        """Use (or stop using) vector collections (``{collection: offered}``), in one write
        of "<W> access" (or "<O> access") as the caller. On a workspace's own page (#1935):
        using one gives it (``GivenVectors``; IAM's held check: only who holds it, the
        platform admin) and reopens it where closed; stopping takes it back (a workspace
        admin may). Elsewhere (an organization's page, another policy: ``policy_id``),
        closing writes the collection in ``OfferVectorsDeny``, reopening takes it out. A
        collection the organization closes is not reopened here (``ValueError``: 422); IAM's
        own rules apply to the write. Answers the collections after."""
        if not changes:
            raise ValueError("Name a vector collection to change")
        bad = [name for name in changes if not given_vectors.valid_name(name)]
        if bad:
            raise ValueError(f"Not a vector collection: {', '.join(sorted(bad))}")
        container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)
        edited_id = await self._edited_id(container, record, policy_id)
        ceiling_id = await self._ceiling_id(container, workspace_id)
        ceilings = await run_in_threadpool(self._ceilings, ceiling_id)
        if access_id and edited_id != access_id:
            ceilings.append(access_id)
        if ceilings and any(changes.values()):
            for above_id in ceilings:
                above = await run_in_threadpool(self._gateway.policy, above_id)
                closed_above = offer_of(above.document).vectors_closed
                blocked = sorted(
                    name for name, on in changes.items() if on and name in closed_above
                )
                if blocked:
                    raise ValueError(
                        f"{', '.join(blocked)}: not offered by {above.name}; open it there first."
                    )

        gives = self._edits_own_access(workspace_id, edited_id, access_id)

        def change(offer: Offer) -> Offer:
            given, closed = set(offer.vectors), set(offer.vectors_closed)
            for name, on in changes.items():
                if on:
                    closed.discard(name)
                    if gives:
                        given.add(name)
                elif not gives:
                    closed.add(name)
                elif name in given:
                    # Taken back: a narrowing. Its closure stays (lifting a Deny is the
                    # platform admin's).
                    given.discard(name)
            return replace(offer, vectors=frozenset(given), vectors_closed=frozenset(closed))

        await self._set_offer(
            user,
            workspace_id,
            edited_id,
            "workspace-offer.vectors",
            workspace_id,
            change,
            access_id=access_id,
            detail=",".join(f"{'+' if on else '-'}{n}" for n, on in sorted(changes.items())),
        )
        _log.info(f"Vector collections of {workspace_id}: {dict(changes)}")
        return await self.read_vectors(user, workspace_id, policy_id)

    async def _ontology_listing(self, user: Any, workspace_id: str) -> OntologyListing | str | None:
        """The deployment's ontology files and those the caller may assign; None where
        it lists none, the failure's words where the listing failed (the rest of the
        offer is still read)."""
        if self._ontology_catalog is None:
            return None
        try:
            listing = await self._ontology_catalog(user, workspace_id)
        except Exception:  # noqa: BLE001 - said in the section, the offer still read
            _log.warning(f"Ontology files of {workspace_id} not listed", exc_info=True)
            return "The ontology files could not be listed."
        if listing is not None and is_org_level(workspace_id):
            # An organization's access (or the platform's): no file is assigned there
            # (``AssignOntology`` is a workspace's); IAM decides the write, within the
            # policies above and what the caller holds (#1913).
            entries, _assignable = listing
            return entries, {entry["id"] for entry in entries}
        return listing

    @staticmethod
    def _ontologies_json(
        offer: Offer,
        listing: OntologyListing | str | None,
        access: Policy | None,
        widen: bool,
        *,
        bounds: Sequence[above_bounds.Bound] = (),
        every: bool = False,
    ) -> dict[str, Any] | None:
        """The Ontologies part: the offer's refs, whether it allows every file (an
        organization's ``EVERY_FILE``, a workspace's ``EVERY_ONTOLOGY``), the nearest policy
        above naming some files only (``every_closed_by``: no every file below it), and a
        row per file (``ontology_rows``)."""
        if listing is None:
            return None
        every_closed_by = above_bounds.every_ontology_closed_by(bounds)
        if isinstance(listing, str):
            return {
                "offered": sorted(offer.ontologies),
                "every": every,
                "every_closed_by": every_closed_by,
                "rows": [],
                "error": listing,
            }
        entries, assignable = listing
        rows = ontology_rows(
            offer.ontologies,
            entries,
            assignable,
            access=access,
            widen=widen,
            bounds=bounds,
            every=every,
        )
        return {
            "offered": sorted(offer.ontologies),
            "every": every,
            "every_closed_by": every_closed_by,
            "rows": rows,
            "error": None,
        }

    async def save_ontologies(
        self, user: Any, workspace_id: str, changes: Mapping[str, bool]
    ) -> dict[str, Any]:
        """Offer (or stop offering) ontology files (``{catalog id: offered}``, as the
        Configuration's switches name them), through ``set_ontologies`` as the caller.
        Adding a file needs the right to assign it there (``AssignOntology``,
        ``PermissionDeniedError``: 403); a ref of no file of the deployment is refused
        (``ValueError``: 422); taking one back removes every ref naming its file. IAM's
        own rules apply to the write. Answers the offer after.

        ``*`` (``EVERY_ONTOLOGY``) switches every file, the ones added later too, as one ref
        (#2016): on, for whoever may assign each file; off, or one file taken back from every
        file, names the files the workspace reads (the others, then). IAM refuses every file
        below an organization naming some only (422)."""
        if not changes:
            raise ValueError("Name an ontology to change")
        if is_org_level(workspace_id):
            return await self._save_org_ontologies(user, workspace_id, changes)
        container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)
        policy = await run_in_threadpool(self._gateway.policy, access_id) if access_id else None
        if policy is None:
            raise IAMNotFoundError("This workspace has no access policy yet")
        # Who may not change "<W> access" reads nothing of it here (a save that changes
        # nothing still answers the offer).
        await self._may_change(user, container, policy)
        listing = (
            await self._ontology_catalog(user, workspace_id) if self._ontology_catalog else None
        )
        if listing is None:
            raise ValueError("This deployment lists no ontology file")
        entries, assignable = listing
        offered = set(offer_of(policy.document).ontologies)
        every = EVERY_ONTOLOGY in offered
        by_id = {entry["id"]: entry for entry in entries}
        catalog = [entry for entry in entries if not is_created_ontology(entry)]
        # What every file does not cover, kept beside it: a created ontology's IRI (#1718),
        # a ref no file answers to.
        beside = {
            ref
            for ref in offered - {EVERY_ONTOLOGY}
            if not any(_refs_naming(entry, entry["id"], {ref}) for entry in catalog)
        }
        files = dict(changes)
        switch = files.pop(EVERY_ONTOLOGY, None)
        wanted_every = switch
        if wanted_every is None:
            # Every file stays unless a file of the catalog is taken back from it.
            wanted_every = every and not any(
                not on and ref in by_id and not is_created_ontology(by_id[ref])
                for ref, on in files.items()
            )
        if wanted_every and not every:
            beyond = sorted(e["id"] for e in catalog if e["id"] not in assignable)
            if beyond:
                raise PermissionDeniedError(
                    message="You may not offer every ontology file to this workspace: "
                    f"{ASSIGNS_ONTOLOGY}."
                )
        if wanted_every or (every and switch is False):
            # Every file switched off names no file of the catalog: naming each may not fit
            # the policy (IAM's 32 KB). The workspace switches on the ones it uses.
            refs = beside
        elif every:
            # A file taken back from every file names the others (``set_ontologies`` says
            # when they do not fit).
            refs = {entry["id"] for entry in catalog} | beside
        else:
            refs = offered
        wanted = set(refs)
        refused: list[str] = []
        for ref, on in sorted(files.items()):
            entry = by_id.get(ref)
            naming = _refs_naming(entry, ref, refs)
            if not on:
                wanted -= naming
            elif naming or (wanted_every and entry is not None and not is_created_ontology(entry)):
                continue
            elif entry is None:
                raise ValueError(
                    f"{ref} is not an ontology file of this deployment: select one from the catalog."
                )
            elif ref not in assignable:
                refused.append(ref)
            else:
                # A created ontology by its IRI, as its workspace gave it (#1718).
                wanted.add(entry["path"] if is_created_ontology(entry) else ref)
        if refused:
            raise PermissionDeniedError(
                message=f"You may not assign {', '.join(refused)} to this workspace: "
                f"{ASSIGNS_ONTOLOGY}."
            )
        if wanted_every:
            wanted.add(EVERY_ONTOLOGY)
        if wanted != offered:
            await self.set_ontologies(user, workspace_id, sorted(wanted))
        return await self.read_offer(user, workspace_id)

    async def _save_org_ontologies(
        self, user: Any, workspace_id: str, changes: Mapping[str, bool]
    ) -> dict[str, Any]:
        """``save_ontologies`` on an organization's access or the one a new organization
        copies (#1913): the files its workspaces may offer, every one
        (``EVERY_FILE``, the ones added later too) or those named (``OfferOntologies``).
        Taking one back from every file names the others; giving back the last one is every
        file again. As the caller: IAM refuses a file the policies above close (422) or one
        the caller does not hold (403)."""
        container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)
        policy = await run_in_threadpool(self._gateway.policy, access_id) if access_id else None
        if policy is None:
            raise IAMNotFoundError("This organization has no access policy yet")
        # Who may not change the policy changes nothing, nor reads it here (a save that
        # changes nothing still answers the offer), nor learns which files it lists.
        await self._may_change(user, container, policy)
        listing = await self._ontology_listing(user, workspace_id)
        if listing is None:
            raise ValueError("This deployment lists no ontology file")
        if isinstance(listing, str):
            raise ValueError(listing)
        entries, _assignable = listing
        by_id = {entry["id"]: entry for entry in entries}
        # ``*``, as a workspace's page names every file (#2016): every file, or each named.
        changes = dict(changes)
        every_change = changes.pop(EVERY_ONTOLOGY, None)
        unknown = sorted(ref for ref, on in changes.items() if on and ref not in by_id)
        if unknown:
            raise ValueError(
                f"{', '.join(unknown)} is not an ontology file of this deployment: "
                "select one from the catalog."
            )
        every = ontologies_offer.has_every_file(policy.document)
        refs = set(offer_of(policy.document).ontologies)
        named = {e["id"] for e in entries if every or _refs_naming(e, e["id"], refs)}
        # A ref no file answers to stays until taken back.
        stale = {r for r in refs if not any(_refs_naming(e, e["id"], {r}) for e in entries)}
        if every_change is not None:
            named |= set(by_id)
            stale = set() if every_change else stale
        for ref, on in changes.items():
            if on:
                named.add(ref)
            else:
                named.discard(ref)
                stale.discard(ref)
        wanted_every = (
            every_change is not False and bool(entries) and named >= set(by_id) and not stale
        )
        wanted = frozenset() if wanted_every else frozenset(named | stale)
        if wanted_every != every or wanted != refs:

            def change(document: Any) -> Any:
                rest = ontologies_offer.with_every_file(document, wanted_every)
                return with_offer(rest, replace(offer_of(rest), ontologies=wanted))

            await self._set_document(
                user,
                access_id,
                "workspace-offer.ontologies",
                workspace_id,
                change,
                access_id=access_id,
                detail="every" if wanted_every else f"{len(wanted)} named",
            )
            _log.info(
                f"Ontologies of {workspace_id}: "
                f"{'every file' if wanted_every else f'{len(wanted)} named'}"
            )
        return await self.read_offer(user, workspace_id)

    async def set_graphs(
        self,
        user: Any,
        workspace_id: str,
        config: Any,
        *,
        owned: Iterable[str] = (),
        name_of: given_graphs.NameOf = given_graphs.anywhere_names,
    ) -> Offer:
        """What the workspace is given of the graphs outside it, and what it closes of its
        own (Settings › Graphs: a ``WorkspaceGraphPolicyConfig``), in one write of "<W>
        access" as the caller. The graphs that stay keep their names; ``name_of`` names a
        new one (as IAM placed it), ``owned`` are the graphs the workspace owns. IAM
        refuses a graph the caller does not hold for what it is given
        (``PermissionDeniedError``, 403) and nothing changes; taking one away needs only
        the right to change the policy. Answers the offer after."""
        container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)
        owned = frozenset(owned)

        def apply(offer: Offer) -> Offer:
            current = {f: getattr(offer, f) for f in GRAPH_FIELDS}
            fields = given_graphs.fields_of(
                config, container=container, owned=owned, name_of=name_of, current=current
            )
            return replace(offer, **fields)

        summary = given_graphs.summary(
            given_graphs.fields_of(config, container=container, owned=owned)
        )
        detail = ",".join(f"{k}={v}" for k, v in summary.items())
        await self._set_offer(
            user,
            workspace_id,
            access_id,
            "workspace-offer.graphs",
            workspace_id,
            apply,
            access_id=access_id,
            detail=detail,
        )
        _log.info(f"Graphs of {workspace_id}: {detail}")
        policy = await run_in_threadpool(self._gateway.policy, access_id)
        return offer_of(policy.document)

    async def give_graph(
        self, user: Any, workspace_id: str, name: str, *, write: bool = False
    ) -> Offer:
        """Give one graph (``name``: as IAM placed it, ``given_graphs.name_in``) to the
        workspace to read, and to write with ``write``, in one write of "<W> access" as
        the caller (``GivenGraphs``, ``GivenGraphsWrite``). IAM refuses a graph the
        caller does not hold so (``PermissionDeniedError``, 403) and nothing changes.
        Answers the offer after."""
        _container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)

        def apply(offer: Offer) -> Offer:
            return replace(
                offer,
                graphs_read=offer.graphs_read | {name},
                graphs_write=offer.graphs_write | {name} if write else offer.graphs_write,
            )

        mode = "write" if write else "read"
        await self._set_offer(
            user,
            workspace_id,
            access_id,
            "workspace-offer.graphs",
            workspace_id,
            apply,
            access_id=access_id,
            detail=f"give={name},{mode}",
        )
        policy = await run_in_threadpool(self._gateway.policy, access_id)
        return offer_of(policy.document)

    async def take_graph(self, user: Any, workspace_id: str, name: str) -> None:
        """Take back what ``give_graph`` gave: taking away needs no hold."""
        _container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)

        def apply(offer: Offer) -> Offer:
            return replace(
                offer,
                graphs_read=offer.graphs_read - {name},
                graphs_write=offer.graphs_write - {name},
            )

        await self._set_offer(
            user,
            workspace_id,
            access_id,
            "workspace-offer.graphs",
            workspace_id,
            apply,
            access_id=access_id,
            detail=f"take={name}",
        )

    async def share_graph_with_organization(
        self, user: Any, org_id: str, name: str, *, shared: bool = True
    ) -> list[str]:
        """Share one graph (``name``, as IAM placed it) with every workspace of the
        organization, to read, or stop sharing it (``shared=False``): ``GivenGraphsOrg``
        of the access policy of each (the sub-policies of "<O> access" a workspace owns),
        written as the caller (ADR ``20261202_graph_shared_with_organization``). IAM
        refuses a graph the caller does not hold (``PermissionDeniedError``): an
        organization admin holds its workspaces' graphs. A workspace made later starts
        with it (``container_defaults.organization_graphs``). Answers the containers of
        the workspaces written."""
        record = await self._defaults_of(org_container(org_id))
        parent = getattr(record, "access_policy_id", None)
        if not parent:
            raise IAMNotFoundError("This organization has no access policy yet")

        def workspaces() -> list[str]:
            # Which workspaces the organization has is Nexus's to read ("<O> access" is
            # the platform's); each write is the caller's.
            with as_service_account("api"):
                return [
                    str(p.id)
                    for p in iam_runtime.iam().list_sub_policies(parent)
                    if is_workspace_container(str(getattr(p, "owner_scope", "")))
                ]

        policy_ids = await run_in_threadpool(workspaces)

        def write(session: IIAMService) -> list[str]:
            written: list[str] = []
            for policy_id in policy_ids:
                policy = session.get_policy(policy_id)
                owner = str(policy.owner_scope)
                offer = offer_of(policy.document)
                names = offer.graphs_org | {name} if shared else offer.graphs_org - {name}
                if names == offer.graphs_org:
                    continue
                session.update_policy(
                    policy.id,
                    expected_revision=policy.revision,
                    document=with_offer(policy.document, replace(offer, graphs_org=names)),
                )
                written.append(owner)
            return written

        verb = "share" if shared else "unshare"
        written = await self._change(
            user, "organization-offer.graphs", org_id, write, detail=f"{verb}={name}"
        )
        AUTHZ.forget_offers()
        _log.info(f"Graph {name} {verb}d with organization {org_id}: {written}")
        return list(written or [])

    # -- a created ontology, given at creation ----------------------------------------
    #
    # A created ontology's ref (its IRI) is held by nobody until an offer names it, so
    # IAM's "grant only what you hold" cannot decide it: an admin of a workspace does not
    # hold its own ontology files either (``AssignOntology`` is the organization's).
    # Nexus decides each target first (the create route: ``CreateOntologyEntity`` in the
    # creating workspace, ``workspaces/access_targets`` for the others), then writes the
    # offers as ``api``, audited as the caller's (ADR
    # ``20261202_ontology_created_as_named_graph``).

    async def _change_as_nexus(
        self,
        user: Any,
        operation: str,
        resource_id: str,
        call: Callable[[Any], Any],
        *,
        detail: str = "",
    ) -> Any:
        """An offer change Nexus decided, written as ``api``, audited as the caller's."""

        def run() -> Any:
            with as_service_account("api"):
                return call(iam_runtime.iam())

        action = AdminAction(_actor_id(user), AUDIT_SERVICE, operation, resource_id, detail)
        result = await run_audited(self._audit, action, lambda: run_in_threadpool(run))
        AUTHZ.forget_offers()
        return result

    async def _access_policy_id(self, workspace_id: str) -> str:
        _container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)
        if not access_id:
            raise IAMNotFoundError("This workspace has no access policy yet")
        return str(access_id)

    async def give_ontology(self, user: Any, workspace_id: str, ref: str) -> None:
        """Offer the created ontology ``ref`` in the workspace (``OfferOntologies``), to
        read within each person's level. Nexus decided it already (see above). Opened in
        the workspace's organization first: its "<O> access" bounds the offer (#2295)."""
        from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
            open_ontologies,
        )

        access_id = await self._access_policy_id(workspace_id)

        def write(iam: Any) -> None:
            policy = iam.get_policy(access_id)
            open_ontologies(iam, policy.parent_id, {ref})
            offer = offer_of(policy.document)
            if ref in offer.ontologies:
                return
            iam.update_policy(
                policy.id,
                expected_revision=policy.revision,
                document=with_offer(
                    policy.document, replace(offer, ontologies=offer.ontologies | {ref})
                ),
            )

        await self._change_as_nexus(
            user, "workspace-offer.ontologies", workspace_id, write, detail=f"give={ref}"
        )

    async def take_ontology(self, user: Any, workspace_id: str, ref: str) -> None:
        """Take back what ``give_ontology`` gave."""
        access_id = await self._access_policy_id(workspace_id)

        def write(iam: Any) -> None:
            policy = iam.get_policy(access_id)
            offer = offer_of(policy.document)
            if ref not in offer.ontologies:
                return
            iam.update_policy(
                policy.id,
                expected_revision=policy.revision,
                document=with_offer(
                    policy.document, replace(offer, ontologies=offer.ontologies - {ref})
                ),
            )

        await self._change_as_nexus(
            user, "workspace-offer.ontologies", workspace_id, write, detail=f"take={ref}"
        )

    async def share_ontology_with_organization(
        self, user: Any, org_id: str, ref: str, *, shared: bool = True
    ) -> list[str]:
        """Share the created ontology ``ref`` with every workspace of the organization, to
        read, or stop sharing it (``shared=False``): ``OfferOntologiesOrg`` of each of
        their access policies. A workspace made later starts with it
        (``container_defaults.organization_ontologies``). Sharing opens it in the
        organization's own access first, which bounds them (#2295); stopping leaves that
        alone. Answers the containers of the workspaces written."""
        from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
            open_ontologies,
        )

        record = await self._defaults_of(org_container(org_id))
        parent = getattr(record, "access_policy_id", None)
        if not parent:
            raise IAMNotFoundError("This organization has no access policy yet")

        def write(iam: Any) -> list[str]:
            written: list[str] = []
            if shared:
                open_ontologies(iam, parent, {ref})
            for sub in iam.list_sub_policies(parent):
                owner = str(getattr(sub, "owner_scope", ""))
                if not is_workspace_container(owner):
                    continue
                policy = iam.get_policy(str(sub.id))
                offer = offer_of(policy.document)
                refs = offer.ontologies_org | {ref} if shared else offer.ontologies_org - {ref}
                if refs == offer.ontologies_org:
                    continue
                iam.update_policy(
                    policy.id,
                    expected_revision=policy.revision,
                    document=with_offer(policy.document, replace(offer, ontologies_org=refs)),
                )
                written.append(owner)
            return written

        verb = "share" if shared else "unshare"
        written = await self._change_as_nexus(
            user, "organization-offer.ontologies", org_id, write, detail=f"{verb}={ref}"
        )
        _log.info(f"Ontology {ref} {verb}d with organization {org_id}: {written}")
        return list(written or [])

    async def withdraw_ontology(self, user: Any, ref: str) -> list[str]:
        """Take the created ontology ``ref`` out of every workspace's offer, given to it
        (``OfferOntologies``) or shared by its organization (``OfferOntologiesOrg``): the
        ontology is deleted (#2199). Nexus decided it already (``DeleteOntology`` in the
        workspace that made it). Answers the containers of the workspaces written."""

        def write(iam: Any) -> list[str]:
            written: list[str] = []
            for owner, policy, offer in _workspace_offers(iam):
                if ref not in offer.ontologies and ref not in offer.ontologies_org:
                    continue
                iam.update_policy(
                    policy.id,
                    expected_revision=policy.revision,
                    document=with_offer(
                        policy.document,
                        replace(
                            offer,
                            ontologies=offer.ontologies - {ref},
                            ontologies_org=offer.ontologies_org - {ref},
                        ),
                    ),
                )
                written.append(owner)
            return written

        written = await self._change_as_nexus(
            user, "workspace-offer.ontologies", ref, write, detail=f"withdraw={ref}"
        )
        _log.info(f"Ontology {ref} withdrawn from {written}")
        return list(written or [])

    async def ontology_holders(self, ref: str) -> list[str]:
        """The workspaces whose offer gives the created ontology ``ref``
        (``OfferOntologies``: the one that made it, those given it; not the ones its
        organization shares it with). Read as ``api``."""

        def read() -> list[str]:
            with as_service_account("api"):
                iam = iam_runtime.iam()
                return sorted(
                    workspace
                    for owner, _policy, offer in _workspace_offers(iam)
                    if ref in offer.ontologies and (workspace := workspace_of(owner))
                )

        return await run_in_threadpool(read)

    async def set_maps(
        self,
        user: Any,
        workspace_id: str,
        change: Callable[[Offer], Offer],
        *,
        detail: str = "",
    ) -> Offer:
        """Change the Maps part of the workspace's offer (``iam/given_maps``: Settings ›
        Maps › Access, one item at a time), in one write of "<W> access" as the caller.
        IAM refuses an item given that the caller does not hold
        (``PermissionDeniedError``, 403) and nothing changes; taking one away needs only
        the right to change the policy. Answers the offer after."""
        _container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)
        await self._set_offer(
            user,
            workspace_id,
            access_id,
            "workspace-offer.maps",
            workspace_id,
            change,
            access_id=access_id,
            detail=detail,
        )
        _log.info(f"Maps of {workspace_id}: {detail}")
        policy = await run_in_threadpool(self._gateway.policy, access_id)
        return offer_of(policy.document)

    async def _change(
        self,
        user: Any,
        operation: str,
        resource_id: str,
        call: Callable[[IIAMService], Any],
        *,
        detail: str = "",
    ) -> Any:
        """An IAM change as the caller, audited first: no record, no change."""
        session = self._gateway.bind(user)
        action = AdminAction(_actor_id(user), AUDIT_SERVICE, operation, resource_id, detail)
        return await run_audited(self._audit, action, lambda: run_in_threadpool(call, session))

    # -- access levels: how far people go with a feature or a core service -------------

    async def read_levels(
        self,
        user: Any,
        workspace_id: str,
        kind: access_levels.Kind,
        policy_id: str | None = None,
    ) -> dict[str, Any]:
        """Each Nexus feature's or core service's access level in the policy edited
        (``policy_id``): in "<W> access" a cap for everyone in the workspace (admins
        included), in another policy what it grants its holders."""
        container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)
        session = self._gateway.bind(user)
        features = set(self._features())

        def snapshot() -> dict[str, Any]:
            access = self._gateway.policy(access_id) if access_id else None
            target = self._target(container, access_id, policy_id)
            mode: access_levels.Mode = (
                "cap" if target is None or target.id == access_id else "grant"
            )
            allow_list = _allow_list(target, access_id)
            editable = (
                target is not None
                and allow_list
                and session.authorize(
                    "iam:UpdatePolicy", policy_resource(target.id, _owner(target, container))
                ).allowed
            )
            reason = (
                None
                if editable
                else "This workspace has no access policy yet."
                if target is None
                else older_form(target.name)
                if not allow_list
                else f"IAM does not let you change {target.name}."
            )
            document = target.document if target is not None else {"statements": []}
            # A feature not enabled on the deployment has no row.
            keys = features if kind == "feature" else None
            return {
                "workspace_id": workspace_id,
                "kind": kind,
                "mode": mode,
                "access_policy": _ref(access) if access is not None else None,
                "policy": _ref(target) if target is not None else None,
                "policies": self._choices(session, container, access),
                "editable": editable,
                "reason": reason,
                # False for an access policy in an older form: it narrows nothing, its levels
                # are not set here (``is_allow_list``).
                "allow_list": allow_list,
                "rows": _with_ceilings(
                    access_levels.rows(document, mode, kind, keys),
                    access_levels.ceiling_levels(
                        p.document
                        for p in self._bounding(
                            session,
                            workspace_id,
                            access_id,
                            target,
                            self._above(access_id, target),
                        )
                    ),
                ),
            }

        return await run_in_threadpool(snapshot)

    async def save_levels(
        self,
        user: Any,
        workspace_id: str,
        kind: access_levels.Kind,
        changes: Mapping[str, str],
        policy_id: str | None = None,
    ) -> dict[str, Any]:
        """Set access levels (group key -> level) in one write of the policy edited, as
        the caller: a cap in "<W> access", a grant in another policy. IAM decides (a grant
        holds only what the caller holds: 403). Answers the levels after."""
        container, record = await self._where(workspace_id)
        access_id = getattr(record, "access_policy_id", None)
        target = await run_in_threadpool(self._target, container, access_id, policy_id)
        if target is None:
            raise IAMNotFoundError("This workspace has no access policy yet")
        mode: access_levels.Mode = "cap" if target.id == access_id else "grant"
        access_levels.check_changes(changes, mode)

        above = await self._organization_above(workspace_id, target.id, access_id)

        def write(session: IIAMService) -> None:
            policy = session.get_policy(target.id)
            if policy.id == access_id and not is_allow_list(policy.document):
                raise NotAnAllowListError(older_form(policy.name))
            document = _healed(policy, above) if above is not None else policy.document
            levels = {**access_levels.levels_of(document, mode), **changes}
            final = access_levels.with_levels(document, mode, levels)
            if above is not None:
                _require_named(document, final, above, policy.name)
            session.update_policy(
                policy.id,
                expected_revision=policy.revision,
                document=final,
            )

        detail = ",".join(f"{key}={level}" for key, level in sorted(changes.items()))
        if above is not None:
            detail = above.detail(detail)
        await self._change(user, f"access-levels.{mode}", target.id, write, detail=detail)
        AUTHZ.forget_offers()
        return await self.read_levels(user, workspace_id, kind, policy_id)

    # -- for Access › Policies --------------------------------------------------------

    async def managed_among(self, policy_ids: Sequence[str]) -> dict[str, str]:
        """``{policy id: feature}``: those an older version of General wrote
        ("Feature · X"), marked on Access › Policies until the access migration
        retires them."""
        return await self._store.managed_among(policy_ids)


__all__ = [
    "DEFAULT_ORGANIZATION",
    "FeatureAccessService",
    "NotAnAllowListError",
    "OfferChange",
    "check_changes",
    "check_file_changes",
    "check_offer_changes",
    "file_rows",
    "is_allow_list",
    "ontology_rows",
    "vector_rows",
]
