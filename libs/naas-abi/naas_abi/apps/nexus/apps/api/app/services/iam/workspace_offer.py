"""What a workspace offers: "<W> access" as an allow-list (ADR
``20261120_access_levels_and_groups``, decision 3).

"<W> access" names the instances its workspace offers, one by one: its client
module's agents and apps, the shared modules it offers (every item of each, as
``<module>/*``), its workflows and pipelines, and its features. It is W's ceiling:
nothing below it, nor any grant it bounds, reaches what it does not name. A module
added to the platform is in no workspace's offer until someone adds it there; no
``module:agent/*`` and no Deny list of other modules' agents.

The document is written in sections, one statement each, by ``sid``:

| sid | Actions | Resources |
|---|---|---|
| ``OfferAgents`` | ``module:UseAgent`` | ``${scope}/module:agent/<module>/<name or *>`` |
| ``OfferApps`` | ``module:OpenApp`` | ``${scope}/module:app/...`` |
| ``OfferWorkflows`` | ``module:RunWorkflow``, ``module:ReadWorkflowRuns``, ``module:ReadAllWorkflowRuns`` | ``${scope}/module:workflow/...`` |
| ``OfferPipelines`` | ``module:RunPipeline``, ``module:ReadPipelineRuns``, ``module:ReadAllPipelineRuns`` | ``${scope}/module:pipeline/...`` |
| ``OfferJobs`` | ``module:RunJob``, ``module:ReadJobRuns`` | ``${scope}/module:job/...`` |
| ``OfferFeatures`` | ``nexus:UseFeature`` | ``${scope}/nexus:feature/<key>`` |
| ``OfferSearchSources`` | ``nexus:UseSearchSource`` | ``${scope}/nexus:search_source/<id>`` |
| ``OfferOntologies`` | ``nexus:UseOntology`` | ``${scope}/nexus:ontology_file/<ref>``, or ``*``: every ontology file |
| ``OfferOntologiesOrg`` | ``nexus:UseOntology`` | the same, for each ontology the organization shares with all its workspaces (a created ontology's IRI; ADR ``20261202_graph_shared_with_organization``) |
| ``OfferModels`` | ``nexus:UseModel`` | ``${scope}/nexus:model/<canonical id>``, or ``*``: every model |
| ``OfferDefaultModel`` | ``nexus:UseModel`` | the one model an agent whose model is not offered switches to |

A section naming more than ``policy.MAX_PATTERNS`` items (IAM's limit for one
statement) is written in parts: ``OfferAgents``, ``OfferAgents2``, ``OfferAgents3``...

The **given** sections name files outside W, absolute names only, which IAM gives to
W's people within their level (``given_files``, ADR
``20261125_offer_gives_outside_resources``): ``GivenOrgFiles``, ``GivenPlatformFiles``
and ``GivenSystemFiles``, each a mode, written as its Nexus half and its object storage
half (``<sid>2``). And the graphs W is given and what it closes of its own
(``given_graphs``): ``GivenGraphs``, ``GivenGraphsWrite``, ``GivenGraphsAll``,
``GivenGraphsOrg`` (Allows on absolute names; the last the organization's) and ``OfferGraphsDeny`` (W's only Denies, within ``${scope}``). And
the Maps items W uses without owning them (``given_maps``): ``GivenMaps`` and
``GivenBasemaps`` (the deployment's feeds and basemaps, every one or by id, and those
another workspace shares with W) and ``OfferMapsDeny``, ``OfferBasemapsDeny`` (the
deployment items W does not use, within ``${scope}``). And the dataset namespaces W is
given and those it does not use (``given_datasets``): ``GivenDatasets`` (Allows on their
platform names) and ``OfferDatasetsDeny``, within ``${scope}``, which Nexus applies with
the given ones in W alone (IAM decides datasets on their platform names). And the vector
collections W is given and does not use (``given_vectors``): ``GivenVectors`` and
``OfferVectorsDeny``, the same way.

An offer of nothing is ``container_defaults.nothing_document`` (an Allow no name
matches). ``offer_of`` reads the sections back: what the Features and Agents/Apps
settings change, and what the access migration (S4) writes from a ceiling's old
Allows and Denies. Statements in no section (a ceiling of an older version, a
statement a person wrote) are kept as they are by ``with_offer``.

Where the offer comes from (``offer_from_seed``): the workspace's configuration
seed (``nexus_config.organizations[].workspaces[]`` or its stored ``catalog_seed``):
``agents`` (``module AgentClass`` refs, resolved to their module scope), ``apps``
(app ids), ``modules`` (shared modules offered whole) and, from the deployment,
the enabled features. Pure: no IAM, no database.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import unquote

from naas_abi.apps.nexus.apps.api.app.services.iam import (
    given_datasets,
    given_files,
    given_graphs,
    given_maps,
    given_vectors,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.given_files import Mode
from naas_abi.apps.nexus.apps.api.app.services.iam.names import scoped_resource
from naas_abi_core.services.iam import module_scopes
from naas_abi_core.services.iam.IAMPorts import GrantableAction
from naas_abi_core.services.iam.names import PLATFORM, matches, substitute
from naas_abi_core.services.iam.policy import MAX_PATTERNS, POLICY_VERSION

USE_FEATURE = "nexus:UseFeature"
WHOLE_MODULE = "*"
SCOPE = "${scope}/"


def _runs_section(type_name: str) -> tuple[str, ...]:
    """A runnable type's actions: start, one's own runs (none for a job), every run."""
    return (
        module_scopes.USE_ACTION[type_name],
        *(
            (module_scopes.RUNS_ACTION[type_name],)
            if type_name in module_scopes.RUNS_ACTION
            else ()
        ),
        module_scopes.ALL_RUNS_ACTION[type_name],
    )


# Each section: its sid, the module-scope type it lists, and its actions. The offer
# names what a workspace's people may be given; their level or a grant gives it.
SECTIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "agents": ("OfferAgents", (module_scopes.USE_ACTION[module_scopes.AGENT],)),
    "apps": ("OfferApps", (module_scopes.USE_ACTION[module_scopes.APP],)),
    "workflows": ("OfferWorkflows", _runs_section(module_scopes.WORKFLOW)),
    "pipelines": ("OfferPipelines", _runs_section(module_scopes.PIPELINE)),
    "jobs": ("OfferJobs", _runs_section(module_scopes.JOB)),
}
TYPE_OF_KIND = {
    "agents": module_scopes.AGENT,
    "apps": module_scopes.APP,
    "workflows": module_scopes.WORKFLOW,
    "pipelines": module_scopes.PIPELINE,
    "jobs": module_scopes.JOB,
}
KIND_OF_TYPE = {type_name: kind for kind, type_name in TYPE_OF_KIND.items()}
FEATURES_SID = "OfferFeatures"
USE_SEARCH_SOURCE = "nexus:UseSearchSource"
SEARCH_SOURCES_SID = "OfferSearchSources"
USE_ONTOLOGY = "nexus:UseOntology"
ONTOLOGIES_SID = "OfferOntologies"
# The ontologies its organization shares with all its workspaces: the organization's,
# not the workspace's own editor's (Settings › Ontologies keeps it as it is).
ONTOLOGIES_ORG_SID = "OfferOntologiesOrg"
USE_MODEL = "nexus:UseModel"
MODELS_SID = "OfferModels"
DEFAULT_MODEL_SID = "OfferDefaultModel"
# The models section naming every model (the person's model set decides which).
EVERY_MODEL = "*"
# The ontologies section naming every ontology file, the ones added later too (#2016).
EVERY_ONTOLOGY = "*"  # as ``workspace_catalog_seed.EVERY_ONTOLOGY`` reads it
# The sections naming Nexus ids in the workspace (``${scope}/nexus:<type>/<id>``), by
# the ``Offer`` field they fill: its sid, its action, the resource type.
ID_SECTIONS: dict[str, tuple[str, str, str]] = {
    "features": (FEATURES_SID, USE_FEATURE, "feature"),
    "search_sources": (SEARCH_SOURCES_SID, USE_SEARCH_SOURCE, "search_source"),
    "ontologies": (ONTOLOGIES_SID, USE_ONTOLOGY, "ontology_file"),
    "ontologies_org": (ONTOLOGIES_ORG_SID, USE_ONTOLOGY, "ontology_file"),
    "models": (MODELS_SID, USE_MODEL, "model"),
}
# The id sections that may name every id of their type (``*``): the models, the ontology
# files (``EVERY_ONTOLOGY``, one ref instead of one per file, #2016).
_WILDCARD_TYPES = frozenset({"model", "ontology_file"})
OFFER_SIDS = frozenset(
    {
        *(sid for sid, _ in SECTIONS.values()),
        *(sid for sid, _a, _t in ID_SECTIONS.values()),
        *given_files.SIDS.values(),
        *given_graphs.SIDS,
        DEFAULT_MODEL_SID,
        *given_maps.SIDS,
        *given_datasets.SIDS,
        *given_vectors.SIDS,
    }
)
# The given sections' ``Offer`` fields (``given_files``).
GIVEN_FIELDS = tuple(given_files.SIDS)
# The Graphs part's ``Offer`` fields (``given_graphs``): sets of names, and a switch.
GRAPH_NAME_FIELDS = (
    "graphs_read",
    "graphs_write",
    "graphs_all",
    "graphs_write_all",
    "graphs_org",
    "graphs_closed",
)
GRAPH_FIELDS = (*GRAPH_NAME_FIELDS, "graphs_no_create")
_GRAPH_SID_FIELD = {
    given_graphs.READ_SID: "graphs_read",
    given_graphs.WRITE_SID: "graphs_write",
    given_graphs.ALL_SID: "graphs_all",
    given_graphs.WRITE_ALL_SID: "graphs_write_all",
    given_graphs.ORG_SID: "graphs_org",
}
# The Maps part's ``Offer`` fields (``given_maps``): the given names, the closed ones.
MAP_FIELDS = given_maps.FIELDS
# The Datasets part's ``Offer`` fields (``given_datasets``): the namespaces given, closed.
DATASET_FIELDS = given_datasets.FIELDS
# The Vectors part's ``Offer`` fields (``given_vectors``): the collections given, closed.
VECTOR_FIELDS = given_vectors.FIELDS
# Sections whose statements are Denies: W's own, within ``${scope}``.
DENY_SECTIONS = frozenset(
    {
        given_graphs.DENY_SID,
        *given_maps.DENY_SIDS,
        *given_datasets.DENY_SIDS,
        *given_vectors.DENY_SIDS,
    }
)

Item = tuple[str, str]  # (module, name); name ``*`` is the whole module


def offer_section(sid: Any) -> str | None:
    """The section's sid ``sid`` is written under: the section's own, or one of its
    parts (``OfferAgents2``...); None for a statement in no section."""
    if not isinstance(sid, str):
        return None
    base = sid.rstrip("0123456789")
    if base not in OFFER_SIDS:
        return None
    part = sid[len(base) :]
    if part and (part.startswith("0") or int(part) < 2):
        return None
    return base


def _parts(sid: str, actions: list[str], resources: list[str]) -> list[dict[str, Any]]:
    return [
        {
            "sid": f"{sid}{start // MAX_PATTERNS + 1}" if start else sid,
            "effect": "Allow",
            "actions": actions,
            "resources": resources[start : start + MAX_PATTERNS],
        }
        for start in range(0, len(resources), MAX_PATTERNS)
    ]


@dataclass(frozen=True)
class OrgFiles:
    """Organization Files given in the workspace: its organization's, in ``mode``
    (``read`` or ``write``)."""

    organization: str
    mode: Mode


def _wider_org(a: OrgFiles | None, b: OrgFiles | None) -> OrgFiles | None:
    if a is None or b is None or a.organization != b.organization:
        return a or b
    mode = given_files.wider(a.mode, b.mode)
    return OrgFiles(a.organization, mode) if mode else None


def _org_without(a: OrgFiles | None, b: OrgFiles | None) -> OrgFiles | None:
    if a is None or b is None or a.organization != b.organization:
        return a
    return None if given_files.narrower_or_equal(a.mode, b.mode) else a


def _mode_without(a: Mode | None, b: Mode | None) -> Mode | None:
    return None if a is None or (b and given_files.narrower_or_equal(a, b)) else a


@dataclass(frozen=True)
class Offer:
    """The instances and features a workspace offers."""

    agents: frozenset[Item] = field(default_factory=frozenset)
    apps: frozenset[Item] = field(default_factory=frozenset)
    workflows: frozenset[Item] = field(default_factory=frozenset)
    pipelines: frozenset[Item] = field(default_factory=frozenset)
    # Plain jobs (scheduled, on events, by hand): Orchestrations.
    jobs: frozenset[Item] = field(default_factory=frozenset)
    features: frozenset[str] = field(default_factory=frozenset)
    # The sources a search reads: a feature (``chat``...) or ``web.<engine>``.
    search_sources: frozenset[str] = field(default_factory=frozenset)
    # The ontology files it offers, by ref (``module:file.ttl``, as its seed names them).
    ontologies: frozenset[str] = field(default_factory=frozenset)
    # The ontologies its organization shares with every one of its workspaces, by ref (a
    # created ontology's IRI): written by Nexus when one is shared at creation.
    ontologies_org: frozenset[str] = field(default_factory=frozenset)
    # The chat models it uses, by canonical id (``EVERY_MODEL``: every one), and the one
    # an agent whose model it does not offer switches to (``workspace_models``).
    models: frozenset[str] = field(default_factory=frozenset)
    default_model: str | None = None
    # The files it gives outside it (``given_files``): a mode each, None when off.
    org_files: OrgFiles | None = None
    platform_files: Mode | None = None
    system_files: Mode | None = None
    # The graphs it is given (``given_graphs``), by absolute name: read (list and read),
    # written, and every graph of its organization (``read_all``), written too (``write_all``).
    graphs_read: frozenset[str] = field(default_factory=frozenset)
    graphs_write: frozenset[str] = field(default_factory=frozenset)
    graphs_all: frozenset[str] = field(default_factory=frozenset)
    graphs_write_all: frozenset[str] = field(default_factory=frozenset)
    # The graphs its organization shares with every one of its workspaces (read only).
    graphs_org: frozenset[str] = field(default_factory=frozenset)
    # What it closes of its own, as Denies within ``${scope}``: creating graphs, and its
    # own graphs (by name, with ``given_graphs.NEW_GRAPH``'s) when it excludes them.
    graphs_no_create: bool = False
    graphs_closed: frozenset[str] = field(default_factory=frozenset)
    # The Maps items it uses without owning them (``given_maps``), by absolute name, and
    # the deployment items it closes, within ``${scope}``.
    maps: frozenset[str] = field(default_factory=frozenset)
    maps_closed: frozenset[str] = field(default_factory=frozenset)
    # The dataset namespaces (``hr``) and single datasets (``hr/pay``) it is given
    # (``given_datasets``), by platform name, and those it does not use, within ``${scope}``.
    datasets: frozenset[str] = field(default_factory=frozenset)
    datasets_closed: frozenset[str] = field(default_factory=frozenset)
    # The vector collections it is given (``given_vectors``), by platform name, and those
    # it does not use, within ``${scope}``.
    vectors: frozenset[str] = field(default_factory=frozenset)
    vectors_closed: frozenset[str] = field(default_factory=frozenset)

    @classmethod
    def of(
        cls,
        *,
        agents: Iterable[Item] = (),
        apps: Iterable[Item] = (),
        workflows: Iterable[Item] = (),
        pipelines: Iterable[Item] = (),
        jobs: Iterable[Item] = (),
        modules: Iterable[str] = (),
        features: Iterable[str] = (),
        search_sources: Iterable[str] = (),
        ontologies: Iterable[str] = (),
        ontologies_org: Iterable[str] = (),
        models: Iterable[str] = (),
        default_model: str | None = None,
        org_files: OrgFiles | None = None,
        platform_files: Mode | None = None,
        system_files: Mode | None = None,
        graphs_read: Iterable[str] = (),
        graphs_write: Iterable[str] = (),
        graphs_all: Iterable[str] = (),
        graphs_write_all: Iterable[str] = (),
        graphs_org: Iterable[str] = (),
        graphs_no_create: bool = False,
        graphs_closed: Iterable[str] = (),
        maps: Iterable[str] = (),
        maps_closed: Iterable[str] = (),
        datasets: Iterable[str] = (),
        datasets_closed: Iterable[str] = (),
        vectors: Iterable[str] = (),
        vectors_closed: Iterable[str] = (),
    ) -> Offer:
        """An offer; each of ``modules`` adds every agent, app, workflow,
        pipeline and job of that module (a shared module offered whole)."""
        whole = [(str(m), WHOLE_MODULE) for m in modules if str(m).strip()]
        return cls(
            agents=frozenset([*agents, *whole]),
            apps=frozenset([*apps, *whole]),
            workflows=frozenset([*workflows, *whole]),
            pipelines=frozenset([*pipelines, *whole]),
            jobs=frozenset([*jobs, *whole]),
            features=frozenset(features),
            search_sources=frozenset(search_sources),
            ontologies=frozenset(ontologies),
            ontologies_org=frozenset(ontologies_org),
            models=frozenset(models),
            default_model=default_model,
            org_files=org_files,
            platform_files=platform_files,
            system_files=system_files,
            graphs_read=frozenset(graphs_read),
            graphs_write=frozenset(graphs_write),
            graphs_all=frozenset(graphs_all),
            graphs_write_all=frozenset(graphs_write_all),
            graphs_org=frozenset(graphs_org),
            graphs_no_create=graphs_no_create,
            graphs_closed=frozenset(graphs_closed),
            maps=frozenset(maps),
            maps_closed=frozenset(maps_closed),
            datasets=frozenset(datasets),
            datasets_closed=frozenset(datasets_closed),
            vectors=frozenset(vectors),
            vectors_closed=frozenset(vectors_closed),
        )

    def items(self, kind: str) -> frozenset[Item]:
        return getattr(self, kind)

    def ids(self, field_name: str) -> frozenset[str]:
        """The ids of an id section (``ID_SECTIONS``: features, search sources, ontologies,
        models)."""
        return getattr(self, field_name)

    def ontology_refs(self) -> frozenset[str]:
        """Every ontology ref it offers: its own, and its organization's shared ones."""
        return self.ontologies | self.ontologies_org

    def is_empty(self) -> bool:
        return not (
            any(self.items(kind) for kind in SECTIONS)
            or any(self.ids(f) for f in ID_SECTIONS)
            or any(getattr(self, f) for f in GIVEN_FIELDS)
            or any(getattr(self, f) for f in GRAPH_FIELDS)
            or self.default_model is not None
            or any(getattr(self, f) for f in MAP_FIELDS)
            or any(getattr(self, f) for f in DATASET_FIELDS)
            or any(getattr(self, f) for f in VECTOR_FIELDS)
        )

    def merged(self, other: Offer) -> Offer:
        """Both offers; a given section in the wider of its two modes; the graphs both
        name, and what either closes (merging never opens what one closes); this
        offer's default model, else the other's."""
        return Offer(
            **{kind: self.items(kind) | other.items(kind) for kind in SECTIONS},
            **{f: self.ids(f) | other.ids(f) for f in ID_SECTIONS},
            default_model=self.default_model or other.default_model,
            org_files=_wider_org(self.org_files, other.org_files),
            platform_files=given_files.wider(self.platform_files, other.platform_files),
            system_files=given_files.wider(self.system_files, other.system_files),
            **{f: getattr(self, f) | getattr(other, f) for f in GRAPH_NAME_FIELDS},
            graphs_no_create=self.graphs_no_create or other.graphs_no_create,
            **{f: getattr(self, f) | getattr(other, f) for f in MAP_FIELDS},
            **{f: getattr(self, f) | getattr(other, f) for f in DATASET_FIELDS},
            **{f: getattr(self, f) | getattr(other, f) for f in VECTOR_FIELDS},
        )

    def without(self, other: Offer) -> Offer:
        """This offer less ``other``'s; a given section goes when ``other`` gives it as
        wide; the default model goes when ``other`` names the same."""
        return Offer(
            **{kind: self.items(kind) - other.items(kind) for kind in SECTIONS},
            **{f: self.ids(f) - other.ids(f) for f in ID_SECTIONS},
            default_model=(
                None if self.default_model == other.default_model else self.default_model
            ),
            org_files=_org_without(self.org_files, other.org_files),
            platform_files=_mode_without(self.platform_files, other.platform_files),
            system_files=_mode_without(self.system_files, other.system_files),
            **{f: getattr(self, f) - getattr(other, f) for f in GRAPH_NAME_FIELDS},
            graphs_no_create=self.graphs_no_create and not other.graphs_no_create,
            **{f: getattr(self, f) - getattr(other, f) for f in MAP_FIELDS},
            **{f: getattr(self, f) - getattr(other, f) for f in DATASET_FIELDS},
            **{f: getattr(self, f) - getattr(other, f) for f in VECTOR_FIELDS},
        )

    def offers(self, kind: str, module: str, name: str) -> bool:
        """Whether the item is offered, by name or with its whole module."""
        items = self.items(kind)
        return (module, name) in items or (module, WHOLE_MODULE) in items


def item_pattern(kind: str, module: str, name: str) -> str:
    """``${scope}/module:<type>/<module>/<name>`` (``<module>/*`` for the whole
    module), as a policy attached at a workspace names it."""
    type_name = TYPE_OF_KIND[kind]
    if name == WHOLE_MODULE:
        named = module_scopes.scope_resource(type_name, module, "-", container=PLATFORM)
        return SCOPE + named.removeprefix(PLATFORM).rsplit("/", 1)[0] + "/*"
    named = module_scopes.scope_resource(type_name, module, name, container=PLATFORM)
    return SCOPE + named.removeprefix(PLATFORM)


def _item_of(kind: str, pattern: str) -> Item | None:
    prefix = f"{SCOPE}{module_scopes.SERVICE}:{TYPE_OF_KIND[kind]}/"
    if not pattern.startswith(prefix):
        return None
    module, _, name = pattern[len(prefix) :].partition("/")
    if not module or not name or "/" in name:
        return None
    return unquote(module), (WHOLE_MODULE if name == "*" else unquote(name))


def _id_prefix(type_name: str) -> str:
    return scoped_resource(type_name, "-").rsplit("/", 1)[0] + "/"


def id_resource(type_name: str, id: str) -> str:
    """``${scope}/nexus:<type>/<id>``; ``<type>/*`` for every id of a type that may name
    them all (the models)."""
    if id == "*" and type_name in _WILDCARD_TYPES:
        return _id_prefix(type_name) + "*"
    return scoped_resource(type_name, id)


def _id_of(type_name: str, pattern: str) -> str | None:
    prefix = _id_prefix(type_name)
    if type_name in _WILDCARD_TYPES and pattern == prefix + "*":
        return "*"
    if not pattern.startswith(prefix) or "*" in pattern:
        return None
    return unquote(pattern[len(prefix) :])


def _feature_of(pattern: str) -> str | None:
    return _id_of("feature", pattern)


def offer_statements(offer: Offer) -> list[dict[str, Any]]:
    statements: list[dict[str, Any]] = []
    for kind, (sid, actions) in SECTIONS.items():
        statements += _parts(
            sid,
            [f"{module_scopes.SERVICE}:{a}" for a in actions],
            [item_pattern(kind, m, n) for m, n in sorted(offer.items(kind))],
        )
    for field_name, (sid, use, type_name) in ID_SECTIONS.items():
        statements += _parts(
            sid, [use], [id_resource(type_name, k) for k in sorted(offer.ids(field_name))]
        )
    if offer.default_model is not None:
        statements.append(
            {
                "sid": DEFAULT_MODEL_SID,
                "effect": "Allow",
                "actions": [USE_MODEL],
                "resources": [scoped_resource("model", offer.default_model)],
            }
        )
    if offer.org_files is not None:
        statements += given_files.statements(
            given_files.ORG_FILES, offer.org_files.mode, offer.org_files.organization
        )
    statements += given_files.statements(given_files.PLATFORM_FILES, offer.platform_files)
    statements += given_files.statements(given_files.SYSTEM_FILES, offer.system_files)
    statements += given_graphs.statements(
        offer.graphs_read,
        offer.graphs_write,
        offer.graphs_all,
        offer.graphs_no_create,
        offer.graphs_closed,
        offer.graphs_org,
        offer.graphs_write_all,
    )
    statements += given_maps.statements(offer.maps, offer.maps_closed)
    statements += given_datasets.statements(offer.datasets, offer.datasets_closed)
    statements += given_vectors.statements(offer.vectors, offer.vectors_closed)
    return statements


def offer_document(offer: Offer) -> dict[str, Any]:
    """ "<W> access" for ``offer``: its sections, or an Allow no name matches when
    it offers nothing. A section past ``policy.MAX_PATTERNS`` items is written in
    parts; IAM refuses a document of more than ``policy.MAX_STATEMENTS`` statements."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
        nothing_document,
    )

    if offer.is_empty():
        return nothing_document()
    return {"version": POLICY_VERSION, "statements": offer_statements(offer)}


def _statement_parts(statement: Any) -> tuple[str | None, str, list[str], list[str]]:
    if isinstance(statement, Mapping):
        return (
            statement.get("sid"),
            str(statement.get("effect")),
            list(statement.get("actions") or []),
            list(statement.get("resources") or []),
        )
    return (
        statement.sid,
        str(statement.effect),
        list(statement.actions),
        list(statement.resources),
    )


def _statements_of(document: Any) -> list[Any]:
    if isinstance(document, Mapping):
        return list(document.get("statements") or [])
    return list(getattr(document, "statements", ()) or ())


def offer_of(document: Any) -> Offer:
    """The offer a document's sections hold (a dict or a ``PolicyDocument``);
    statements in no section are not read."""
    found: dict[str, set[Any]] = {kind: set() for kind in SECTIONS}
    ids: dict[str, set[str]] = {f: set() for f in ID_SECTIONS}
    sid_kind = {sid: kind for kind, (sid, _a) in SECTIONS.items()}
    sid_field = {sid: (f, type_name) for f, (sid, _u, type_name) in ID_SECTIONS.items()}
    # A given section's mode is read off its first statement, the Nexus half.
    given: dict[str, tuple[list[str], list[str]]] = {}
    graphs: dict[str, set[str]] = {f: set() for f in GRAPH_NAME_FIELDS}
    no_create = False
    default_model: str | None = None
    maps: dict[str, set[str]] = {f: set() for f in MAP_FIELDS}
    datasets: set[str] = set()
    datasets_closed: set[str] = set()
    vectors: set[str] = set()
    vectors_closed: set[str] = set()
    for statement in _statements_of(document):
        sid, effect, actions, resources = _statement_parts(statement)
        section = offer_section(sid)
        if section in (given_datasets.DATA_SID, given_vectors.DATA_SID):
            continue  # the kernel's half of a given section: read off Nexus's half
        if section in given_datasets.GIVEN_SIDS:
            if effect == "Allow":
                datasets.update(given_datasets.given_of(resources))
            continue
        if section in given_vectors.GIVEN_SIDS:
            if effect == "Allow":
                vectors.update(given_vectors.given_of(resources))
            continue
        if section in given_datasets.DENY_SIDS:
            if effect == "Deny":
                datasets_closed.update(given_datasets.closed_of(resources))
            continue
        if section in given_vectors.DENY_SIDS:
            if effect == "Deny":
                vectors_closed.update(given_vectors.closed_of(resources))
            continue
        if section in given_maps.DENY_SIDS:
            if effect == "Deny":
                maps["maps_closed"].update(resources)
            continue
        if section in given_maps.GIVEN_SIDS:
            if effect == "Allow":
                maps["maps"].update(resources)
            continue
        if section == given_graphs.DENY_SID and effect == "Deny":
            if sid == section:
                no_create = True
            else:
                graphs["graphs_closed"].update(resources)
            continue
        if effect != "Allow" or section is None or section == given_graphs.DENY_SID:
            continue
        if section in _GRAPH_SID_FIELD:
            graphs[_GRAPH_SID_FIELD[section]].update(resources)
            continue
        if section == DEFAULT_MODEL_SID:
            named = [i for r in resources if (i := _id_of("model", r)) not in (None, "*")]
            default_model = named[0] if named else None
            continue
        if section in given_files.FIELD_OF_SID:
            if sid == section:
                given[given_files.FIELD_OF_SID[section]] = (actions, resources)
            continue
        if section in sid_field:
            f, type_name = sid_field[section]
            ids[f].update(i for r in resources if (i := _id_of(type_name, r)) is not None)
            continue
        kind = sid_kind[section]
        found[kind].update(i for r in resources if (i := _item_of(kind, r)) is not None)
    modes = {f: given_files.mode_of(f, actions) for f, (actions, _r) in given.items()}
    org_mode = modes.get(given_files.ORG_FILES)
    organization = given_files.organization_of(given.get(given_files.ORG_FILES, ((), ()))[1])
    return Offer(
        **{kind: frozenset(items) for kind, items in found.items()},
        **{f: frozenset(v) for f, v in ids.items()},
        org_files=OrgFiles(organization, org_mode) if org_mode and organization else None,
        platform_files=modes.get(given_files.PLATFORM_FILES),
        system_files=modes.get(given_files.SYSTEM_FILES),
        **{f: frozenset(v) for f, v in graphs.items()},
        graphs_no_create=no_create,
        default_model=default_model,
        **{f: frozenset(v) for f, v in maps.items()},
        datasets=frozenset(datasets),
        datasets_closed=frozenset(datasets_closed),
        vectors=frozenset(vectors),
        vectors_closed=frozenset(vectors_closed),
    )


def with_offer(document: Any, offer: Offer) -> dict[str, Any]:
    """``document`` with its sections replaced by ``offer``'s; every other
    statement kept as it is (the ``Nothing`` placeholder dropped once something is
    offered)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
        NOTHING_SID,
        nothing_document,
    )

    kept: list[dict[str, Any]] = []
    for statement in _statements_of(document):
        sid, effect, actions, resources = _statement_parts(statement)
        if offer_section(sid) is not None or sid == NOTHING_SID:
            continue
        kept.append(
            {
                **({"sid": sid} if sid else {}),
                "effect": effect,
                "actions": actions,
                "resources": resources,
            }
        )
    statements = [*kept, *offer_statements(offer)]
    if not statements:
        return nothing_document()
    return {"version": POLICY_VERSION, "statements": statements}


def changed(document: Any, offer: Offer) -> bool:
    """Whether writing ``offer`` into ``document`` changes what it offers."""
    return offer_of(document) != offer or (
        not offer.is_empty()
        and any(_statement_parts(s)[0] == "Nothing" for s in _statements_of(document))
    )


# -- from the configuration -------------------------------------------------------

AgentResolver = Callable[[str], Item | None]


def offer_from_seed(
    *,
    agents: Iterable[str] | None = (),
    apps: Iterable[str] | None = (),
    modules: Iterable[str] | None = (),
    features: Iterable[str] = (),
    resolve_agent: AgentResolver,
    resolve_app: Callable[[str], Item | None] | None = None,
) -> tuple[Offer, list[str]]:
    """The offer of a workspace's seed: ``agents`` (``module AgentClass`` refs,
    each resolved to its ``(module, name)`` scope by ``resolve_agent``), ``apps``
    (app ids, ``resolve_app``: ``apps.scopes.app_scope`` by default), ``modules``
    offered whole, and ``features``. Also the refs that resolved to nothing (an
    agent whose module the engine did not load): left out, named."""
    if resolve_app is None:
        from naas_abi.apps.nexus.apps.api.app.services.apps.scopes import app_scope

        def resolve_app(app_id: str) -> Item | None:
            scope = app_scope(app_id)
            return (scope.module, scope.name) if scope is not None else None

    unresolved: list[str] = []
    agent_items: list[Item] = []
    for ref in agents or ():
        item = resolve_agent(str(ref))
        if item is None:
            unresolved.append(str(ref))
        else:
            agent_items.append(item)
    app_items: list[Item] = []
    for app_id in apps or ():
        item = resolve_app(str(app_id))
        if item is None:
            unresolved.append(str(app_id))
        else:
            app_items.append(item)
    offer = Offer.of(
        agents=agent_items,
        apps=app_items,
        modules=[m for m in modules or () if str(m).strip()],
        features=features,
    )
    return offer, unresolved


def with_features(offer: Offer, features: Iterable[str]) -> Offer:
    return replace(offer, features=frozenset(features))


__all__ = [
    "DEFAULT_MODEL_SID",
    "EVERY_MODEL",
    "EVERY_ONTOLOGY",
    "FEATURES_SID",
    "MODELS_SID",
    "USE_MODEL",
    "id_resource",
    "GIVEN_FIELDS",
    "GRAPH_FIELDS",
    "GRAPH_NAME_FIELDS",
    "DENY_SECTIONS",
    "MAP_FIELDS",
    "OFFER_SIDS",
    "VECTOR_FIELDS",
    "Offer",
    "OrgFiles",
    "SECTIONS",
    "WHOLE_MODULE",
    "changed",
    "item_pattern",
    "offer_document",
    "offer_from_seed",
    "offer_of",
    "offer_section",
    "graphs_only",
    "maps_only",
    "with_features",
    "with_offer",
    "within_ceiling",
    "within_organization",
    "without_denied",
    "Known",
    "partly_denied",
    "refused_part",
    "without_graphs_fields",
    "without_maps_fields",
]


# -- the seed of a workspace ------------------------------------------------------


def engine_agent_resolver() -> AgentResolver:
    """``module AgentClass`` to its ``(module, name)`` scope over the engine's agent
    class registry (as the roster resolves it); a ref the engine did not load
    resolves to nothing (an Allow under a guessed name would allow nothing)."""
    from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import resolve_agent_ref
    from naas_abi.apps.nexus.apps.api.app.services.agents.scopes import class_scope

    try:
        from naas_abi.apps.nexus.apps.api.app.services.agents.adapters.primary import (
            agents__primary_adapter__FastAPI as agents_api,
        )

        classes = agents_api._get_agent_class_registry()
        module_of = agents_api.agent_class_modules()
    except Exception:  # noqa: BLE001 - no engine loaded: nothing resolves
        classes, module_of = {}, {}

    def resolve(ref: str) -> Item | None:
        class_name = resolve_agent_ref(ref, classes)
        if class_name is None:
            return None
        scope = class_scope(class_name, classes.get(class_name), module_of)
        return (scope.module, scope.name) if scope is not None else None

    return resolve


def engine_default_agent() -> str | None:
    """The engine's ``default_agent`` ref (``module AgentClass``), if any."""
    try:
        from naas_abi import ABIModule

        found = ABIModule.get_instance().engine.configuration.default_agent
    except Exception:  # noqa: BLE001 - no engine: none
        return None
    return str(found).strip() or None if found else None


def seeded_offer(
    slug: str | None,
    catalog_seed: dict[str, Any] | None,
    *,
    features: Iterable[str],
    resolve_agent: AgentResolver | None = None,
) -> tuple[Offer, list[str]] | None:
    """The offer a workspace's seed makes (its stored ``catalog_seed``, else its
    configuration entry): its agents, apps and shared modules, and ``features``
    (the deployment's enabled ones); None for a workspace with no seed."""
    from naas_abi.apps.nexus.apps.api.app.core.workspace_seed_catalog import (
        effective_seed_agents,
        effective_seed_apps,
        effective_seed_default_agent,
        effective_seed_modules,
        effective_seed_ontologies,
        has_seed,
    )

    if not has_seed(slug, catalog_seed):
        return None
    # Its default agent is one of its agents: the seed's, else (a seed naming no
    # agent list) the engine's.
    agents = list(effective_seed_agents(slug, catalog_seed) or ())
    default = effective_seed_default_agent(slug, catalog_seed)
    if default is None and effective_seed_agents(slug, catalog_seed) is None:
        default = engine_default_agent()
    if default and default not in agents:
        agents.append(default)
    offer, unresolved = offer_from_seed(
        agents=agents,
        apps=sorted(effective_seed_apps(slug, catalog_seed)),
        modules=sorted(effective_seed_modules(slug, catalog_seed)),
        features=features,
        resolve_agent=resolve_agent or engine_agent_resolver(),
    )
    return (
        replace(
            offer,
            search_sources=default_search_sources(),
            ontologies=frozenset(effective_seed_ontologies(slug, catalog_seed)),
            models=frozenset({EVERY_MODEL}),
        ),
        unresolved,
    )


def default_search_sources() -> frozenset[str]:
    """Every source of the search (``search.sources``): what a new workspace offers."""
    from naas_abi.apps.nexus.apps.api.app.services.search.sources import default_sources

    return default_sources()


def _meet(lower: Iterable[Item], upper: Iterable[Item]) -> set[Item]:
    """The items of ``lower`` that ``upper`` allows too: by name or with its whole module;
    a whole module of ``lower`` keeps what ``upper`` allows of it (whole, or item by item)."""
    allowed = set(upper)
    kept: set[Item] = set()
    for module, name in lower:
        if (module, name) in allowed or (module, WHOLE_MODULE) in allowed:
            kept.add((module, name))
        elif name == WHOLE_MODULE:
            kept.update(item for item in allowed if item[0] == module)
    return kept


def _meet_ids(lower: frozenset[str], upper: frozenset[str]) -> frozenset[str]:
    """The ids ``lower`` names that ``upper`` allows too, for a section that may name every
    id of its type (``*``: ``EVERY_MODEL``, ``EVERY_ONTOLOGY``): ``*`` on either side keeps
    the other's."""
    if "*" in upper:
        return lower
    if "*" in lower:
        return upper
    return lower & upper


def within_ceiling(offer: Offer, ceiling: Offer) -> Offer:
    """What ``offer`` reaches as a sub-policy of ``ceiling``, as one offer: of its module
    items, features, search sources, ontology files and models, those ``ceiling`` allows too
    (``_meet``: by name or whole module); its default model while ``ceiling`` allows it; what
    either closes (graphs, maps, datasets, vectors). Its given sections (files, graphs and
    maps outside it) are its own, kept: no chain bounds them. Pure."""
    default = offer.default_model
    if default is not None and not (
        EVERY_MODEL in ceiling.models
        or default in ceiling.models
        or default == ceiling.default_model
    ):
        default = None
    return replace(
        offer,
        **{kind: frozenset(_meet(offer.items(kind), ceiling.items(kind))) for kind in SECTIONS},
        features=offer.features & ceiling.features,
        search_sources=offer.search_sources & ceiling.search_sources,
        ontologies=_meet_ids(offer.ontologies, ceiling.ontologies),
        models=_meet_ids(offer.models, ceiling.models),
        default_model=default,
        graphs_no_create=offer.graphs_no_create or ceiling.graphs_no_create,
        graphs_closed=offer.graphs_closed | ceiling.graphs_closed,
        maps_closed=offer.maps_closed | ceiling.maps_closed,
        datasets_closed=offer.datasets_closed | ceiling.datasets_closed,
        vectors_closed=offer.vectors_closed | ceiling.vectors_closed,
    )


# -- what someone may use of it (issue #2347) ---------------------------------------------


def usable_items(
    kind: str,
    offered: Iterable[Item],
    held: Mapping[str, GrantableAction],
    known: frozenset[Item] = frozenset(),
) -> frozenset[Item]:
    """The ``offered`` module items someone may use in the workspace, where IAM allows them
    ``held`` (``effective_actions``, by action): by name or whole module. Of a module
    offered whole they may use in part, the items they may, of those their policies name and
    those the deployment has (``known``)."""
    use = held.get(_use_action(kind))
    if use is None:
        return frozenset()

    def usable(items: Iterable[Item]) -> set[Item]:
        return {i for i in items if _holds(use, item_pattern(kind, *i))}

    items = frozenset(offered)
    kept = usable(items)
    in_part = {module for module, name in items - kept if name == WHOLE_MODULE}
    named = {i for r in use.resources if (i := _item_of(kind, r)) is not None}
    return frozenset(kept | usable(i for i in named | known if i[0] in in_part))


def usable_ids(
    field_name: str,
    offered: Iterable[str],
    held: Mapping[str, GrantableAction],
    known: frozenset[str] = frozenset(),
) -> frozenset[str]:
    """The same of an id section (``ID_SECTIONS``)."""
    _sid, action, type_name = ID_SECTIONS[field_name]
    use = held.get(action)
    if use is None:
        return frozenset()

    def usable(ids: Iterable[str]) -> set[str]:
        return {i for i in ids if _holds(use, id_resource(type_name, i))}

    ids = frozenset(offered)
    kept = usable(ids)
    if "*" in ids - kept:
        named = {i for r in use.resources if (i := _id_of(type_name, r)) is not None}
        kept |= usable(named | known)
    return frozenset(kept)


def _holds(held: GrantableAction, pattern: str) -> bool:
    """Whether all of ``pattern`` is held (a whole module of which one item is denied is
    not), written ``${scope}/...`` as what is held is."""
    return any(matches(p, pattern) for p in held.resources) and not any(
        matches(d, pattern) or matches(pattern, d) for d in held.excluded
    )


# -- what its organization refuses (issue #2052) ------------------------------------------


def _bounds_sections(statements: Sequence[tuple[Any, str, list[str], list[str]]]) -> bool:
    """Whether every Allow of a policy is a section of the offer's form (or the ``Nothing``
    placeholder, or an organization's every ontology file): then its sections bound those
    of an offer below it. A ceiling of an older version (a wildcard) bounds no section."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import NOTHING_SID
    from naas_abi.apps.nexus.apps.api.app.services.iam.ontologies_offer import EVERY_FILE_SID

    return all(
        effect != "Allow" or offer_section(sid) is not None or sid in (NOTHING_SID, EVERY_FILE_SID)
        for sid, effect, _actions, _resources in statements
    )


def _use_action(kind: str) -> str:
    """The action a section of module items is used by (``module:UseAgent``...)."""
    return f"{module_scopes.SERVICE}:{SECTIONS[kind][1][0]}"


def within_organization(
    offer: Offer,
    above: Sequence[Any],
    scope: str,
    known: Known | None = None,
    *,
    name_wildcards: bool = True,
) -> Offer:
    """``offer``, a new workspace's, less everything its organization refuses (issue #2052):
    what no allow-list among ``above`` allows and what a Deny of theirs names
    (``without_denied``). ``above``: its organization's "<O> access" and the policies above
    that, nearest first (dicts or ``PolicyDocument``); ``scope``: the workspace's container.

    Of its module items, features, search sources, ontology files and models it keeps
    those every allow-list among ``above`` allows too (by name or whole module: ``_meet``;
    an organization offering every ontology file keeps its files, ``*`` models stay ``*``,
    bounded by the chain); its default model while the organization allows it. What it
    gives outside the workspace and what it closes are its own: kept. A policy above in an
    older form (Allows in no section) bounds no section. A wildcard a Deny reaches in part
    is named item by item (``known``, ``without_denied``). Pure."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.ontologies_offer import EVERY_FILE_SID

    met = offer
    for document in above:
        statements = [_statement_parts(s) for s in _statements_of(document)]
        if not _bounds_sections(statements):
            continue
        theirs = offer_of(document)
        every_file = any(sid == EVERY_FILE_SID and e == "Allow" for sid, e, _a, _r in statements)
        default = met.default_model
        if default is not None and not (
            EVERY_MODEL in theirs.models
            or default in theirs.models
            or default == theirs.default_model
        ):
            default = None
        met = replace(
            met,
            **{kind: frozenset(_meet(met.items(kind), theirs.items(kind))) for kind in SECTIONS},
            features=met.features & theirs.features,
            search_sources=met.search_sources & theirs.search_sources,
            # Every ontology file (``*``, #2016) below one naming some is those it names.
            ontologies=(
                met.ontologies if every_file else _meet_ids(met.ontologies, theirs.ontologies)
            ),
            models=(
                met.models
                if EVERY_MODEL in met.models or EVERY_MODEL in theirs.models
                else met.models & theirs.models
            ),
            default_model=default,
        )
    return without_denied(met, above, scope, known, name_wildcards=name_wildcards)


@dataclass(frozen=True)
class Known:
    """What the deployment has, to name a wildcard of an offer item by item: its chat
    models and, by section (``SECTIONS``), its module items. None where it is not known
    (no engine, a source that did not answer in full). An empty list is not known either
    (issue #2055): a registry that answered nothing, a module whose worker is not seen yet;
    named from it, the wildcard would be taken out whole."""

    models: frozenset[str] | None = None
    items: Mapping[str, frozenset[Item]] | None = None

    def models_of(self) -> frozenset[str] | None:
        """Its chat models; None when not known or none listed."""
        return self.models or None

    def items_of(self, kind: str, module: str) -> frozenset[Item] | None:
        """The items of ``module`` in ``kind``; None when not known or none listed."""
        if self.items is None or kind not in self.items:
            return None
        return frozenset(item for item in self.items[kind] if item[0] == module) or None


def without_denied(
    offer: Offer,
    above: Sequence[Any],
    scope: str,
    known: Known | None = None,
    *,
    name_wildcards: bool = True,
) -> Offer:
    """``offer``, a workspace's, less what a Deny of its organization's access (or of a
    policy above it, ``above`` as for ``within_organization``) names for the section's
    action at ``scope``, the workspace's container: a feature whose access level is capped
    to none, a module item, a search source, an ontology file or a model denied by hand.
    The rest is kept as it is (a name beyond the organization's allow-list grants nothing
    and blocks no write: the chain bounds it). Pure.

    A wildcard a Deny reaches only in part (every model, ``*``, with one model denied; a
    whole module with one of its agents denied) is named item by item instead: what the
    deployment has of it (``known``, else the names the organization's allow-lists give),
    within those allow-lists, less what is denied. One that cannot be named so (the list
    not known, or empty) is left as it is, never taken out whole (issue #2055):
    ``partly_denied`` still finds it, and the caller refuses its write or retries later.
    A wildcard named so is a list as of now: what the deployment adds later does not
    reach it (``feature_access/AGENTS.md``). ``name_wildcards`` False keeps such a wildcard as
    it is: where "<W> access" is under its organization's, IAM takes the denied part back
    through the chain and accepts the wildcard, so naming it would only freeze the list
    (issue #2055).

    Why (issue #2052): such a name grants nothing, yet a write of "<W> access" that keeps
    it is refused by IAM's "grant only what you hold" when the caller's holdings deny it
    and the chain does not take it back (a workspace whose access is not under its
    organization's), so nobody could save the offer again, not even to take it back. IAM
    refuses a wildcard a Deny reaches even in part. Every write of "<W> access" drops it
    first (``FeatureAccessService``, a self-heal), and ``organization_refusals`` cleaned
    the offers written before."""
    denies = _denies_of(above)
    if not denies:
        return offer
    values: dict[str, str | None] = {"scope": scope}
    bounds = [offer_of(d) for d in above if _bounds_sections(_parts_of(d))]
    # The ontology files each allow-list above names; None for one offering every file.
    file_bounds = [
        None
        if _offers_every_file(d) or EVERY_ONTOLOGY in offer_of(d).ontologies
        else offer_of(d).ontologies
        for d in above
        if _bounds_sections(_parts_of(d))
    ]

    def refused(action: str, pattern: str) -> bool:
        return _denied(denies, values, action, pattern, whole=True)

    def touched(action: str, pattern: str) -> bool:
        return _denied(denies, values, action, pattern, whole=False)

    def items_of(kind: str) -> frozenset[Item]:
        action = _use_action(kind)
        kept: set[Item] = set()
        for module, name in offer.items(kind):
            pattern = item_pattern(kind, module, name)
            if refused(action, pattern):
                continue
            if name != WHOLE_MODULE or not name_wildcards or not touched(action, pattern):
                kept.add((module, name))
                continue
            named = (known or Known()).items_of(kind, module)
            if named is None:
                named = (
                    frozenset(
                        item
                        for bound in bounds
                        for item in bound.items(kind)
                        if item[0] == module and item[1] != WHOLE_MODULE
                    )
                    or None
                )
            if named is None:
                kept.add((module, name))
                continue
            kept.update(
                item
                for item in named
                if item[1] != WHOLE_MODULE
                and all(bound.offers(kind, *item) for bound in bounds)
                and not refused(action, item_pattern(kind, *item))
            )
        return frozenset(kept)

    def kept_ids(field_name: str) -> frozenset[str]:
        _sid, action, type_name = ID_SECTIONS[field_name]
        kept = {i for i in offer.ids(field_name) if not refused(action, id_resource(type_name, i))}
        if (
            name_wildcards
            and field_name == "models"
            and EVERY_MODEL in kept
            and touched(action, id_resource(type_name, EVERY_MODEL))
        ):
            kept.discard(EVERY_MODEL)
            named = (known or Known()).models_of()
            if named is None:
                named = (
                    frozenset(m for bound in bounds for m in bound.models if m != EVERY_MODEL)
                    or None
                )
            if named is None:
                kept.add(EVERY_MODEL)
            else:
                kept.update(
                    m
                    for m in named
                    if m != EVERY_MODEL
                    and all(EVERY_MODEL in b.models or m in b.models for b in bounds)
                    and not refused(action, id_resource(type_name, m))
                )
        if (
            name_wildcards
            and field_name == "ontologies"
            and EVERY_ONTOLOGY in kept
            and touched(action, id_resource(type_name, EVERY_ONTOLOGY))
        ):
            # Every ontology file (#2016) a Deny reaches in part: the files the allow-lists
            # above name, less the denied ones. The deployment's files are not known here:
            # under organizations offering every file, it cannot be named, and stays as it
            # is (never taken out whole, issue #2055).
            kept.discard(EVERY_ONTOLOGY)
            naming = [b for b in file_bounds if b is not None]
            files = frozenset.intersection(*naming) - {EVERY_ONTOLOGY} if naming else None
            if not files:
                kept.add(EVERY_ONTOLOGY)
            else:
                kept.update(f for f in files if not refused(action, id_resource(type_name, f)))
        return frozenset(kept)

    default = offer.default_model
    if default is not None and refused(USE_MODEL, scoped_resource("model", default)):
        default = None
    return replace(
        offer,
        **{kind: items_of(kind) for kind in SECTIONS},
        **{f: kept_ids(f) for f in ID_SECTIONS},
        default_model=default,
    )


def partly_denied(offer: Offer, above: Sequence[Any], scope: str) -> dict[str, list[str]]:
    """The wildcards of ``offer`` a Deny of ``above`` reaches in part (whole modules,
    every model, every ontology file), by section: what IAM would still refuse to write as
    it is, and ``without_denied`` could not name item by item. Empty when none."""
    denies = _denies_of(above)
    values: dict[str, str | None] = {"scope": scope}
    found: dict[str, list[str]] = {}
    for kind in SECTIONS:
        action = _use_action(kind)
        hit = sorted(
            f"{module}/{name}"
            for module, name in offer.items(kind)
            if name == WHOLE_MODULE
            and _denied(denies, values, action, item_pattern(kind, module, name), whole=False)
        )
        if hit:
            found[kind] = hit
    if EVERY_MODEL in offer.models and _denied(
        denies, values, USE_MODEL, id_resource("model", EVERY_MODEL), whole=False
    ):
        found["models"] = [EVERY_MODEL]
    if EVERY_ONTOLOGY in offer.ontologies and _denied(
        denies, values, USE_ONTOLOGY, id_resource("ontology_file", EVERY_ONTOLOGY), whole=False
    ):
        found["ontologies"] = [EVERY_ONTOLOGY]
    return found


def _offers_every_file(document: Any) -> bool:
    """Whether a policy allows every ontology file (an organization's ``EVERY_FILE``)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.ontologies_offer import EVERY_FILE_SID

    return any(sid == EVERY_FILE_SID and e == "Allow" for sid, e, _a, _r in _parts_of(document))


def _parts_of(document: Any) -> list[tuple[Any, str, list[str], list[str]]]:
    return [_statement_parts(s) for s in _statements_of(document)]


def _denies_of(above: Sequence[Any]) -> list[tuple[list[str], list[str]]]:
    return [
        (actions, resources)
        for document in above
        for _sid, effect, actions, resources in _parts_of(document)
        if effect == "Deny"
    ]


def _denied(
    denies: Sequence[tuple[list[str], list[str]]],
    values: dict[str, str | None],
    action: str,
    pattern: str,
    *,
    whole: bool,
) -> bool:
    """Whether a Deny of ``action`` names all of ``pattern`` (``whole``) or any of it."""
    named = substitute(pattern, values)
    if named is None:
        return False
    for actions, resources in denies:
        if not any(matches(a, action) for a in actions):
            continue
        for resource in resources:
            denied = substitute(resource, values)
            if denied is None:
                continue
            if matches(denied, named) or (not whole and matches(named, denied)):
                return True
    return False


def refused_part(offer: Offer, met: Offer) -> dict[str, list[str]]:
    """What ``within_organization`` or ``without_denied`` took out of ``offer`` (``met``),
    by section, for a log or a report: ``{"features": ["documents"], "agents":
    ["module/Name"]...}``, and what names a wildcard taken out item by item under
    ``"<section>+"`` (``{"models": ["*"], "models+": ["gpt-a"]}``); empty when nothing."""
    found: dict[str, list[str]] = {}
    for kind in SECTIONS:
        gone = offer.items(kind) - met.items(kind)
        if gone:
            found[kind] = sorted(f"{module}/{name}" for module, name in gone)
        added = met.items(kind) - offer.items(kind)
        if added:
            found[f"{kind}+"] = sorted(f"{module}/{name}" for module, name in added)
    for field_name in ID_SECTIONS:
        gone_ids = offer.ids(field_name) - met.ids(field_name)
        if gone_ids:
            found[field_name] = sorted(gone_ids)
        added_ids = met.ids(field_name) - offer.ids(field_name)
        if added_ids:
            found[f"{field_name}+"] = sorted(added_ids)
    if offer.default_model is not None and met.default_model != offer.default_model:
        found["default_model"] = [offer.default_model]
    return found


def ceiling_of(documents: Sequence[Any]) -> Offer | None:
    """What the policies above an offer allow of the modules (``documents``, nearest first):
    the agents, apps, workflows, pipelines and jobs every one of them names, by name or
    whole module. What a workspace's settings may show and offer (issue #1690). None when
    nothing bounds it: no policy above, or only ceilings of an older version (a wildcard
    the access migration converts), which name everything."""
    offers = [offer_of(document) for document in documents if in_offer_form(document)]
    if not offers:
        return None
    kept: dict[str, frozenset[Item]] = {}
    for kind in SECTIONS:
        items: set[Item] = set(offers[0].items(kind))
        for upper in offers[1:]:
            items = _meet(items, upper.items(kind))
        kept[kind] = frozenset(items)
    return Offer(**kept)


def in_offer_form(document: Any) -> bool:
    """Whether ``document`` is an allow-list this module wrote: only offer sections
    (or the ``Nothing`` placeholder), Allows but for the Denies of W's own graphs
    (``OfferGraphsDeny``) and the access levels' caps (``AccessLevelCap``, Denies kept
    beside the offer, which ``offer_of`` does not read). A ceiling of an older version (a
    wildcard and its Denies, the sets' move's) is not: the access migration (S4) converts
    it."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.access_levels import is_cap
    from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import NOTHING_SID

    def fits(sid: Any, effect: str) -> bool:
        section = offer_section(sid)
        if section in DENY_SECTIONS:
            return effect == "Deny"
        if section is None and is_cap(sid):
            return effect == "Deny"
        return (section is not None or sid == NOTHING_SID) and effect == "Allow"

    statements = _statements_of(document)
    return bool(statements) and all(
        fits(sid, effect) for sid, effect, _actions, _resources in map(_statement_parts, statements)
    )


def instances_only(offer: Offer) -> Offer:
    """``offer`` without its features, what it gives outside the workspace and what it
    closes: what a re-seed adds (the rest is the settings')."""
    return replace(
        offer,
        features=frozenset(),
        search_sources=frozenset(),
        ontologies=frozenset(),
        ontologies_org=frozenset(),
        models=frozenset(),
        default_model=None,
        org_files=None,
        platform_files=None,
        system_files=None,
        **without_graphs_fields(),
        **without_maps_fields(),
        **{f: frozenset() for f in (*DATASET_FIELDS, *VECTOR_FIELDS)},
    )


def without_graphs_fields() -> dict[str, Any]:
    """The Graphs part of an offer, empty: ``replace(offer, **without_graphs_fields())``."""
    return {**{f: frozenset() for f in GRAPH_NAME_FIELDS}, "graphs_no_create": False}


def graphs_only(offer: Offer) -> Offer:
    """The Graphs part of ``offer`` alone."""
    return Offer(**{f: getattr(offer, f) for f in GRAPH_FIELDS})


def without_maps_fields() -> dict[str, Any]:
    """The Maps part of an offer, empty: ``replace(offer, **without_maps_fields())``."""
    return {f: frozenset() for f in MAP_FIELDS}


def maps_only(offer: Offer) -> Offer:
    """The Maps part of ``offer`` alone."""
    return Offer(**{f: getattr(offer, f) for f in MAP_FIELDS})
