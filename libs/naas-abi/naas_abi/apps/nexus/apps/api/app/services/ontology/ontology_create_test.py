"""Creating an ontology (#1718): a named graph at ``<namespace><Name>`` headed by an
``owl:Ontology``, given at creation to its workspace and to the form's Access targets
(read only), listed with ``source: workspace``; classes and properties saved into it,
never into a module's; Turtle to download or to save into the workspace drive.

A real IAM (``NexusIam``) with an organization (``org-1``: ``ws-1``, ``ws-2``) and
another (``org-2``: ``ws-9``), the ontology feature on, the real kernel triple store
(embedded Oxigraph), the real ontology service and offers. ``oadmin`` is an admin of
``org-1``; ``admin`` of ``ws-1``, ``admin2`` of ``ws-2``. A module ontology,
``Reports``, is a file offered to ``ws-1``. Nothing is mocked but the database session
and the drive's storage; the version history is in a SQLite Nexus database."""

from __future__ import annotations

import shutil
from dataclasses import replace
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import FastAPI
from naas_abi import PLATFORM_ONTOLOGY_FILE
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import PLATFORM_ONTOLOGY_REF
from naas_abi.apps.nexus.apps.api.app.services.exceptions import register_service_exception_handlers
from naas_abi.apps.nexus.apps.api.app.services.feature_access import runtime as offers_runtime
from naas_abi.apps.nexus.apps.api.app.services.feature_access.service import (
    FeatureAccessService,
)
from naas_abi.apps.nexus.apps.api.app.services.files.drives.utils.drive_roots import (
    workspace_drive_root,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.testing import acting_as_header, client
from naas_abi.apps.nexus.apps.api.app.services.iam import ontologies_offer
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ, AuthzDenied
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import CONTAINER_DEFAULTS
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    offer_of,
    with_offer,
)
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.adapters.secondary.engine import (
    EngineIamGateway,
)
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.testing import MemoryAudit
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary import (
    ontology__primary_adapter__FastAPI as http,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary.ontology__primary_adapter__dependencies import (  # noqa: E501
    get_ontology_service,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_drive import (
    save_to_workspace_drive,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_registry_memory import (  # noqa: E501
    InMemoryOntologyRegistry,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_versions_sql import (  # noqa: E501
    SqlOntologyVersions,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    OntologyNameInvalidError,
    OntologyNameTakenError,
    OntologyReadOnlyError,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_imports import (
    clear_catalog_import_caches,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.service import OntologyService
from naas_abi.apps.nexus.apps.api.app.services.ontology.sharing import share_new_ontology
from naas_abi.apps.nexus.apps.api.app.services.workspaces.access_targets import (
    AccessTarget,
    AccessTargetRefusedError,
    authorize_targets,
)
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.triple_store.adaptors.secondary.TripleStoreService__SecondaryAdaptor__OxigraphEmbedded import (  # noqa: E501
    TripleStoreService__SecondaryAdaptor__OxigraphEmbedded as OxigraphEmbedded,
)
from naas_abi_core.services.triple_store.TripleStoreService import TripleStoreService
from rdflib import Graph, Literal, URIRef
from rdflib.compare import isomorphic
from rdflib.namespace import DCTERMS, OWL, RDF, RDFS, SKOS

NS = "http://ontology.naas.ai/"
MODULE_REF = "modules/ReportsOntology.ttl"
MODULE = """@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<http://ontology.naas.ai/Reports> a owl:Ontology ; rdfs:label "Reports" .
<http://ontology.naas.ai/Reports/Report> a owl:Class ; rdfs:label "Report" .
"""
PEOPLE = ("viewer", "member", "admin", "viewer2", "member2", "admin2", "oadmin", "other")


class _Bus:
    def publish_many(self, *_args, **_kwargs) -> None:
        return None


class _NoStore:
    async def managed_among(self, policy_ids):  # noqa: ANN001 - unused here
        return {}


class _Session:
    def __call__(self):
        return self

    async def __aenter__(self):
        return None

    async def __aexit__(self, *_args):
        return False


class _Drive:
    """The file service's ``upload_file``, remembered."""

    def __init__(self) -> None:
        self.files: dict[tuple[str, str], bytes] = {}

    def upload_file(self, *, filename: str, path: str, content: bytes, content_type: str):
        self.files[(path, filename)] = content
        return SimpleNamespace(name=filename, path=f"{path}/{filename}", size=len(content))


def _user(user: str) -> SimpleNamespace:
    return SimpleNamespace(id=user, is_superadmin=False)


class World:
    def __init__(self, nexus: NexusIam, store, offers, service: OntologyService, module: str):
        self.nexus = nexus
        self.store = store
        self.offers = offers
        self.service = service
        self.module = module

    def acting(self, user: str):
        return use_call_context(self.nexus.context(user))

    def offer(self, workspace: str) -> Offer:
        record = CONTAINER_DEFAULTS._known[self.nexus.containers[workspace]]
        with as_service_account("api"):
            return offer_of(self.nexus.iam.get_policy(record.access_policy_id).document)

    async def refs(self, user: str, workspace: str) -> list[str]:
        """What the routes read from: the workspace's offer, as ``user`` may use it."""
        AUTHZ.forget_offers()
        with self.acting(user):
            return await http._catalog_refs_for_workspace(workspace, _user(user))

    async def create(self, user: str, workspace: str, name: str, *targets: AccessTarget, **kw):
        """What the create route does: decide the targets, create, give."""
        decided = await authorize_targets(_user(user), workspace, "ontologies", list(targets))
        created = await self.service.create_ontology(
            namespace=NS,
            workspace_id=workspace,
            user_id=user,
            name=name,
            label=kw.get("label", name),
            description=kw.get("description"),
        )
        await share_new_ontology(_user(user), workspace, created.iri, decided)
        return created

    def graph(self, iri: str) -> Graph:
        with as_service_account("api"):
            return self.service._graphs.graph(iri)


@pytest.fixture
def team():
    nexus = NexusIam(
        FeatureFlagsConfig(enabled_features=list(KNOWN_FEATURE_KEYS)), features_with_roles=False
    )
    with nexus.installed():
        for org, label in (("org-1", "Acme"), ("org-2", "Other")):
            record = nexus.grouped_org(org, label)
            with as_service_account("api"):
                policy = nexus.iam.get_policy(record.access_policy_id)
                nexus.iam.update_policy(
                    policy.id,
                    expected_revision=policy.revision,
                    document=ontologies_offer.with_ontologies(
                        policy.document, org_container(org), []
                    ),
                )
        nexus.containers = {  # type: ignore[attr-defined]
            ws: nexus.grouped_workspace(
                org,
                ws,
                ws.title(),
                offer=Offer.of(
                    features=["graph", "ontology"],
                    ontologies=[MODULE_REF] if ws == "ws-1" else [],
                ),
            ).container
            for org, ws in (("org-1", "ws-1"), ("org-1", "ws-2"), ("org-2", "ws-9"))
        }
        for person in (*PEOPLE, "late"):
            nexus.user(person)
        yield nexus
    CONTAINER_DEFAULTS.forget_grouped()


@pytest_asyncio.fixture
async def world(team, tmp_path, nexus_db):
    for suffix, workspace in (("", "ws-1"), ("2", "ws-2")):
        for level in ("viewer", "member", "admin"):
            await MEMBERSHIPS.grant(f"{level}{suffix}", level, team.containers[workspace])
    await MEMBERSHIPS.grant("other", "admin", team.containers["ws-9"])
    await MEMBERSHIPS.grant("oadmin", "admin", org_container("org-1"))
    for person in PEOPLE:
        for container in team.containers.values():
            team.give_features(team.principal(person), list(KNOWN_FEATURE_KEYS), container)
    store = TripleStoreService(OxigraphEmbedded(str(tmp_path / "oxigraph")))
    store.set_services(IEngine.Services(iam=team.iam, bus=_Bus()))
    offers = FeatureAccessService(
        EngineIamGateway(),
        _NoStore(),  # type: ignore[arg-type]
        MemoryAudit(),
        container_of=AUTHZ.container_of,
        defaults_of=CONTAINER_DEFAULTS.record_of,
        features=lambda: ["graph", "ontology"],
    )
    module_file = tmp_path / "acme" / "ontologies" / "modules" / "ReportsOntology.ttl"
    module_file.parent.mkdir(parents=True)
    module_file.write_text(MODULE, encoding="utf-8")
    abi = SimpleNamespace(ontologies=[str(module_file)], engine=SimpleNamespace(modules={}))
    # The version history (#2200) in a SQLite Nexus database, as ``abi dev`` keeps it.
    versions = SqlOntologyVersions(lambda: nexus_db.kw["bind"])
    service = OntologyService(
        triple_store_getter=lambda: store, abi_module_getter=lambda: abi, versions=versions
    )
    previous = offers_runtime.configure(lambda: offers)
    clear_catalog_import_caches()
    AUTHZ.forget_offers()
    yield World(team, store, offers, service, str(module_file))
    offers_runtime.configure(previous)
    clear_catalog_import_caches()
    OxigraphEmbedded._stores.pop(str(tmp_path / "oxigraph"), None)


# -- the IRI and the header --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_ontology_is_a_named_graph_at_its_pascal_name_headed_by_owl_ontology(world):
    made = await world.create(
        "member", "ws-1", "sales pipeline", label="Sales pipeline", description="Deals, stages"
    )
    assert made.iri == f"{NS}SalesPipeline"
    assert made.name == "SalesPipeline"
    graph = world.graph(made.iri)
    subject = URIRef(made.iri)
    assert (subject, RDF.type, OWL.Ontology) in graph
    assert graph.value(subject, RDFS.label) == Literal("Sales pipeline")
    assert graph.value(subject, DCTERMS.description) == Literal("Deals, stages")
    assert graph.value(subject, DCTERMS.creator) == Literal("member")
    assert graph.value(subject, DCTERMS.created) is not None


@pytest.mark.asyncio
async def test_graph_is_reserved_and_a_name_must_start_with_a_letter(world):
    for name in ("Graph", "graph", "42 things", "!!!"):
        with pytest.raises(OntologyNameInvalidError):
            await world.create("member", "ws-1", name)
    assert world.offer("ws-1").ontologies == {MODULE_REF}


@pytest.mark.asyncio
async def test_a_taken_name_is_refused_another_tenants_and_a_modules_too(world):
    await world.create("member", "ws-1", "Sales")
    for user, workspace, name in (
        ("member", "ws-1", "sales"),  # the same PascalCase
        ("other", "ws-9", "Sales"),  # another tenant's: still taken
        ("member", "ws-1", "Reports"),  # a module ontology's IRI
    ):
        with pytest.raises(OntologyNameTakenError):
            await world.create(user, workspace, name)
    assert world.offer("ws-9").ontologies == frozenset()


# -- given to its workspace, listed -------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_creating_workspace_reads_it_with_source_workspace(world):
    made = await world.create("member", "ws-1", "Sales")
    assert world.offer("ws-1").ontologies == {MODULE_REF, made.iri}
    for user in ("viewer", "member", "admin"):
        refs = await world.refs(user, "ws-1")
        if user == "viewer":
            continue  # a viewer's level has no UseOntology (level_features)
        assert made.iri in refs, user
    refs = await world.refs("member", "ws-1")
    items = {i.path: i for i in await world.service.list_ontology_files(catalog_refs=refs)}
    assert items[made.iri].source == "workspace"
    assert items[made.iri].workspace_id == "ws-1"
    assert items[made.iri].iri == made.iri
    assert items[world.module].source == "module"
    # Another workspace neither has it nor lists it.
    assert made.iri not in await world.refs("member2", "ws-2")
    items = await world.service.list_ontology_files(catalog_refs=[MODULE_REF])
    assert made.iri not in {i.path for i in items}


# -- given to other workspaces and to the organization ------------------------------------------


@pytest.mark.asyncio
async def test_a_creator_gives_a_workspace_they_administer_to_read(world):
    await MEMBERSHIPS.grant("admin", "admin", world.nexus.containers["ws-2"])
    made = await world.create("admin", "ws-1", "Shared", AccessTarget("workspace", "ws-2"))
    assert made.iri in world.offer("ws-2").ontologies
    assert made.iri in await world.refs("member2", "ws-2")
    # Read there, never changed there: its own workspace edits it.
    with pytest.raises(OntologyReadOnlyError):
        await world.service.editable_ontology(made.iri, "ws-2")
    assert (await world.service.editable_ontology(made.iri, "ws-1")).iri == made.iri


@pytest.mark.asyncio
async def test_a_refused_target_leaves_nothing(world):
    await MEMBERSHIPS.grant("admin", "member", world.nexus.containers["ws-2"])
    for user, target in (
        ("admin", AccessTarget("workspace", "ws-2")),  # a member of ws-2 only
        ("admin", AccessTarget("workspace", "ws-9")),
        ("member", AccessTarget("organization", "org-1")),  # no org admin
    ):
        with pytest.raises(AccessTargetRefusedError):
            await world.create(user, "ws-1", "Refused", target)
    assert world.service._registry.list() == []
    assert world.offer("ws-2").ontologies == frozenset()


@pytest.mark.asyncio
async def test_an_org_admin_shares_with_every_workspace_and_the_ones_made_later(world):
    made = await world.create("oadmin", "ws-1", "OrgWide", AccessTarget("organization", "org-1"))
    for workspace in ("ws-1", "ws-2"):
        assert world.offer(workspace).ontologies_org == {made.iri}, workspace
    assert made.iri in await world.refs("member2", "ws-2")
    assert made.iri not in await world.refs("other", "ws-9")
    # A workspace made later in the organization inherits it.
    world.nexus.workspace("org-1", "ws-3")
    record = await CONTAINER_DEFAULTS.workspace_created(_Store(), "org-1", "ws-3", "Ws-3")
    assert record is not None
    world.nexus.containers["ws-3"] = record.container
    assert world.offer("ws-3").ontologies_org == {made.iri}


@pytest.mark.asyncio
async def test_every_ontology_file_keeps_the_created_and_the_shared_ontologies(world, monkeypatch):
    """Every ontology file (#2016) is every file of the catalog: the workspace keeps its
    created ontology and the one its organization shares (#1718), on and off."""
    from naas_abi.apps.nexus.apps.api.app.services.registry import ServiceRegistry
    from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary.resource_access import (  # noqa: E501
        ontology_entries,
    )

    own = await world.create("member", "ws-1", "Sales")
    shared = await world.create("oadmin", "ws-2", "OrgWide", AccessTarget("organization", "org-1"))
    monkeypatch.setattr(
        ServiceRegistry, "instance", lambda: SimpleNamespace(ontology=world.service)
    )

    async def catalog(user, workspace_id):
        entries = await ontology_entries(world.service)
        return entries, {entry["id"] for entry in entries}

    world.offers._ontology_catalog = catalog

    async def paths() -> set[str]:
        refs = await world.refs("member", "ws-1")
        return {item.path for item in await world.service.list_ontology_files(catalog_refs=refs)}

    await world.offers.save_ontologies(_user("oadmin"), "ws-1", {"*": True})
    assert world.offer("ws-1").ontologies == {"*", own.iri}
    assert {own.iri, shared.iri, world.module} <= await paths()
    await world.offers.save_ontologies(_user("oadmin"), "ws-1", {"*": False})
    assert world.offer("ws-1").ontologies == {own.iri}
    assert await paths() == {own.iri, shared.iri}


# -- an organization whose access names no ontology (#2295) -------------------------------------


def org_access(world: World, org: str) -> str:
    return CONTAINER_DEFAULTS._known[org_container(org)].access_policy_id


def close_ontologies(world: World, *orgs: str) -> None:
    """Each organization's access as one made since ``ontologies_offer`` has it: no file
    allowed, not every one, none by name."""
    with as_service_account("api"):
        for org in orgs:
            policy = world.nexus.iam.get_policy(org_access(world, org))
            document = ontologies_offer.with_every_file(policy.document, False)
            world.nexus.iam.update_policy(
                policy.id,
                expected_revision=policy.revision,
                document=with_offer(document, replace(offer_of(document), ontologies=frozenset())),
            )
    AUTHZ.forget_offers()


def org_offer(world: World, org: str) -> Offer:
    with as_service_account("api"):
        return offer_of(world.nexus.iam.get_policy(org_access(world, org)).document)


@pytest.mark.asyncio
async def test_an_ontology_given_in_a_closed_organization_is_opened_there(world):
    close_ontologies(world, "org-1", "org-2")
    await MEMBERSHIPS.grant("admin", "admin", world.nexus.containers["ws-2"])
    own = await world.create("member", "ws-1", "Sales")
    given = await world.create("admin", "ws-1", "Given", AccessTarget("workspace", "ws-2"))
    shared = await world.create("oadmin", "ws-1", "OrgWide", AccessTarget("organization", "org-1"))
    # Its people read it where it was made, given or shared.
    assert {own.iri, given.iri, shared.iri} <= set(await world.refs("member", "ws-1"))
    assert {given.iri, shared.iri} <= set(await world.refs("member2", "ws-2"))
    assert own.iri not in await world.refs("member2", "ws-2")
    # The organization opens those IRIs and nothing else: the module file stays closed.
    assert org_offer(world, "org-1").ontologies == {own.iri, given.iri, shared.iri}
    assert MODULE_REF not in await world.refs("member", "ws-1")
    assert org_offer(world, "org-2").ontologies == frozenset()


@pytest.mark.asyncio
async def test_the_start_opens_the_ontologies_given_before_in_their_organization(world):
    from naas_abi.apps.nexus.apps.api.app.services.iam import created_ontologies_bound

    made = await world.create("member", "ws-1", "Sales")
    shared = await world.create("oadmin", "ws-2", "OrgWide", AccessTarget("organization", "org-1"))
    close_ontologies(world, "org-1")  # as before #2295: offered, closed above
    assert made.iri not in await world.refs("member", "ws-1")
    policies = {container: r.access_policy_id for container, r in CONTAINER_DEFAULTS._known.items()}

    report = created_ontologies_bound.apply(world.nexus.iam, policies)

    assert report.opened == [org_access(world, "org-1")] and not report.failed
    assert made.iri in await world.refs("member", "ws-1")
    assert shared.iri in await world.refs("member", "ws-1")
    assert org_offer(world, "org-1").ontologies == {made.iri, shared.iri}
    # Once open, nothing more to write.
    assert created_ontologies_bound.apply(world.nexus.iam, policies).opened == []


class _Store:
    """``container_defaults``' table, as the records IAM's test world remembers."""

    async def get(self, container: str):
        return CONTAINER_DEFAULTS._known.get(container)

    async def put(self, record) -> None:  # noqa: ANN001 - remembered by the caller
        return None


@pytest.mark.asyncio
async def test_a_grant_that_fails_takes_back_the_ones_written(world, monkeypatch):
    made = await world.service.create_ontology(
        namespace=NS, workspace_id="ws-1", user_id="oadmin", name="Broken", label="Broken"
    )

    async def refuse(*_args, **kwargs):
        if kwargs.get("shared", True):
            raise RuntimeError("the organization's policy could not be written")

    monkeypatch.setattr(world.offers, "share_ontology_with_organization", refuse)
    with pytest.raises(RuntimeError):
        await share_new_ontology(
            _user("oadmin"), "ws-1", made.iri, [AccessTarget("organization", "org-1")]
        )
    assert made.iri not in world.offer("ws-1").ontologies


# -- classes and properties ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_class_and_a_property_are_saved_into_the_created_ontology(world):
    made = await world.create("member", "ws-1", "Sales")
    target = await world.service.editable_ontology(made.iri, "ws-1")
    deal = await world.service.add_class(target, "Deal", "A sale in progress", None)
    stage = await world.service.add_class(target, "deal stage", None, deal.id)
    prop = await world.service.add_object_property(
        target, "has stage", None, None, domain=deal.id, range_=stage.id
    )
    assert (deal.id, stage.id, prop.id) == (
        f"{made.iri}/Deal",
        f"{made.iri}/DealStage",
        f"{made.iri}/hasStage",
    )
    graph = world.graph(made.iri)
    assert (URIRef(deal.id), RDF.type, OWL.Class) in graph
    assert graph.value(URIRef(deal.id), SKOS.definition) == Literal("A sale in progress")
    assert (URIRef(stage.id), RDFS.subClassOf, URIRef(deal.id)) in graph
    assert (URIRef(prop.id), RDF.type, OWL.ObjectProperty) in graph
    assert (URIRef(prop.id), RDFS.domain, URIRef(deal.id)) in graph
    assert graph.value(URIRef(made.iri), DCTERMS.modified) is not None
    # The registry says when it last changed, and finds it by name.
    entry = world.service._registry.get_by_name("Sales")
    assert entry is not None and entry.iri == made.iri
    assert entry.updated is not None and entry.updated >= entry.created.replace(microsecond=0)
    with pytest.raises(OntologyNameTakenError):
        await world.service.add_class(target, "Deal", None, None)
    # The workspace's dictionary has its terms.
    refs = await world.refs("member", "ws-1")
    dictionary = await world.service.workspace_dictionary(catalog_refs=refs)
    assert dictionary["complete"]
    names = {term["name"] for term in dictionary["items"]}
    assert {"Deal", "deal stage", "has stage"} <= names
    assert f"{made.iri}" in {o["id"] for o in dictionary["ontologies"]}


@pytest.mark.asyncio
async def test_a_module_ontology_is_read_only(world):
    for path in (world.module, None):
        with pytest.raises(OntologyReadOnlyError):
            await world.service.editable_ontology(path, "ws-1")


# -- Turtle -------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_turtle_download_round_trips(world):
    made = await world.create("member", "ws-1", "Sales", description="Pipeline")
    target = await world.service.editable_ontology(made.iri, "ws-1")
    await world.service.add_class(target, "Deal", None, None)
    export = await world.service.export_ontology(made.iri)
    assert export.filename == "Sales.ttl"
    parsed = Graph().parse(data=export.content.decode("utf-8"), format="turtle")
    assert isomorphic(parsed, world.graph(made.iri))


@pytest.mark.asyncio
async def test_save_to_drive_writes_name_ttl_at_the_drive_root_by_files_rules(world, monkeypatch):
    from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary import (
        ontology_drive,
    )

    placed: list[str] = []

    async def place(workspace_id: str) -> None:
        placed.append(workspace_id)

    monkeypatch.setattr(ontology_drive, "ensure_workspace_drive_placed", place)
    made = await world.create("member", "ws-1", "Sales")
    export = await world.service.export_ontology(made.iri)
    drive = _Drive()
    with world.acting("member"):
        saved = await save_to_workspace_drive(
            _user("member"), "ws-1", export.filename, export.content, drive
        )
    assert saved.name == "Sales.ttl"
    ((path, name),) = drive.files
    assert name == "Sales.ttl"
    assert path == workspace_drive_root("ws-1")
    assert placed == ["ws-1"]
    with world.acting("member2"), pytest.raises(AuthzDenied):
        await save_to_workspace_drive(
            _user("member2"), "ws-1", export.filename, export.content, drive
        )


# -- the routes ---------------------------------------------------------------------------------


@pytest_asyncio.fixture
async def app(world, monkeypatch):
    from naas_abi.apps.nexus.apps.api.app.core import database
    from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary import (
        ontology_drive,
    )

    async def place(_workspace_id: str) -> None:
        return None

    monkeypatch.setattr(database, "AsyncSessionLocal", _Session())
    monkeypatch.setattr(ontology_drive, "ensure_workspace_drive_placed", place)
    monkeypatch.setattr(
        http, "live_settings", lambda: SimpleNamespace(ontology_namespace=lambda: NS)
    )
    drive = _Drive()
    found = FastAPI()
    register_service_exception_handlers(found)
    found.include_router(http.router, prefix="/api/ontology")
    found.dependency_overrides[get_ontology_service] = lambda: world.service
    found.dependency_overrides[http.get_files_service] = lambda: drive
    found.state.drive = drive
    return acting_as_header(found)


def _url(route: str, workspace: str = "ws-1", **params: str) -> str:
    query = "&".join(f"{k}={v}" for k, v in {"workspace_id": workspace, **params}.items())
    return f"/api/ontology{route}?{query}"


@pytest.mark.asyncio
async def test_the_create_route_answers_400_409_422_403_and_shares(world, app):
    async with client(app, "oadmin") as http_client:
        made = await http_client.post(
            _url("/ontologies"),
            json={
                "name": "Sales",
                "label": "Sales",
                "access": [{"kind": "organization", "id": "org-1"}],
            },
        )
        assert made.status_code == 200, made.text
        assert made.json()["iri"] == f"{NS}Sales"
        assert made.json()["source"] == "workspace"
        taken = await http_client.post(_url("/ontologies"), json={"name": "sales", "label": "x"})
        assert taken.status_code == 409
        reserved = await http_client.post(_url("/ontologies"), json={"name": "Graph", "label": "x"})
        assert reserved.status_code == 400
        write = await http_client.post(
            _url("/ontologies"),
            json={
                "name": "W",
                "label": "W",
                "access": [{"kind": "workspace", "id": "ws-2", "access": "write"}],
            },
        )
        assert write.status_code == 422
        other_org = await http_client.post(
            _url("/ontologies"),
            json={"name": "O", "label": "O", "access": [{"kind": "organization", "id": "org-2"}]},
        )
        assert other_org.status_code == 422
    assert world.offer("ws-2").ontologies_org == {f"{NS}Sales"}
    async with client(app, "member") as http_client:
        refused = await http_client.post(
            _url("/ontologies"),
            json={"name": "Mine", "label": "Mine", "access": [{"kind": "workspace", "id": "ws-2"}]},
        )
        assert refused.status_code == 403
        assert (
            await http_client.post(_url("/ontologies"), json={"name": "Mine", "label": "M"})
        ).status_code == 200
    async with client(app, "viewer") as http_client:
        assert (
            await http_client.post(_url("/ontologies"), json={"name": "V", "label": "V"})
        ).status_code == 403
    assert {r.name for r in world.service._registry.list()} == {"Sales", "Mine"}


@pytest.mark.asyncio
async def test_a_failed_share_discards_the_ontology(world, app, monkeypatch):
    async def refuse(*_args, **kwargs):
        if kwargs.get("shared", True):
            raise RuntimeError("the organization's policy could not be written")

    monkeypatch.setattr(world.offers, "share_ontology_with_organization", refuse)
    async with client(app, "oadmin") as http_client:
        failed = await http_client.post(
            _url("/ontologies"),
            json={
                "name": "Lost",
                "label": "Lost",
                "access": [{"kind": "organization", "id": "org-1"}],
            },
        )
        assert failed.status_code == 500
    assert world.service._registry.list() == []
    assert not await world.service._iri_taken(f"{NS}Lost")
    assert f"{NS}Lost" not in world.offer("ws-1").ontologies


@pytest.mark.asyncio
async def test_the_list_says_the_source_and_what_the_caller_may_edit(world, app):
    await MEMBERSHIPS.grant("admin", "admin", world.nexus.containers["ws-2"])
    made = await world.create("admin", "ws-1", "Sales", AccessTarget("workspace", "ws-2"))
    AUTHZ.forget_offers()
    for user, workspace, editable in (("member", "ws-1", True), ("member2", "ws-2", False)):
        async with client(app, user) as http_client:
            found = (await http_client.get(_url("/ontologies", workspace))).json()["items"]
        by_path = {item["path"]: item for item in found}
        assert by_path[made.iri]["source"] == "workspace", user
        assert by_path[made.iri]["editable"] is editable, user
        if workspace == "ws-1":
            assert by_path[world.module]["source"] == "module"
            assert by_path[world.module]["editable"] is False


@pytest.mark.asyncio
async def test_every_workspace_reads_the_platform_ontology_read_only(world, app, tmp_path):
    """The platform ontology (#2234) is read in every workspace, whatever its offer
    (ws-2 and ws-9 offer no ontology): the service lists it beside any scope, as a
    module's file, never editable, and
    ``/entity`` and ``/relationship`` answer 409 on it, as for any module ontology."""
    platform = tmp_path / "naas_abi" / "ontologies" / "modules" / PLATFORM_ONTOLOGY_FILE.name
    platform.parent.mkdir(parents=True)
    shutil.copy(PLATFORM_ONTOLOGY_FILE, platform)
    world.service._get_abi_module().ontologies.append(str(platform))
    assert world.offer("ws-2").ontologies == frozenset()
    for user, workspace in (("member", "ws-1"), ("member2", "ws-2"), ("other", "ws-9")):
        refs = await world.refs(user, workspace)
        assert PLATFORM_ONTOLOGY_REF not in refs, user  # no offer names it
        listed = await world.service.list_ontology_files(catalog_refs=refs)
        assert str(platform) in {item.path for item in listed}, user
    async with client(app, "member2") as http_client:
        found = (await http_client.get(_url("/ontologies", "ws-2"))).json()["items"]
        (item,) = [i for i in found if i["path"] == str(platform)]
        assert (item["source"], item["editable"]) == ("module", False)
        entity = await http_client.post(
            _url("/entity", "ws-2"), json={"name": "Deal", "ontology": str(platform)}
        )
        relation = await http_client.post(
            _url("/relationship", "ws-2"), json={"name": "has deal", "ontology": str(platform)}
        )
    assert (entity.status_code, relation.status_code) == (409, 409)
    assert "read-only" in entity.json()["detail"]
    # Nor any other change: its terms, its header, the ontology itself (#2199's routes).
    term = "http://ontology.naas.ai/abi/Service"
    on = {"ontology": str(platform)}
    async with client(app, "admin2") as http_client:
        changes = [
            await http_client.patch(
                _url("/terms", "ws-2"), json={**on, "iri": term, "label": "Changed"}
            ),
            await http_client.delete(_url("/terms", "ws-2", **on, iri=term)),
            await http_client.patch(_url("/ontologies", "ws-2", **on), json={"label": "Mine"}),
            await http_client.delete(_url("/ontologies", "ws-2", **on)),
        ]
    assert [r.status_code for r in changes] == [409, 409, 409, 409], [r.text for r in changes]


@pytest.mark.asyncio
async def test_the_entity_routes_save_into_a_created_ontology_and_refuse_a_module(world, app):
    made = await world.create("member", "ws-1", "Sales")
    AUTHZ.forget_offers()
    async with client(app, "member") as http_client:
        entity = await http_client.post(
            _url("/entity"), json={"name": "Deal", "ontology": made.iri}
        )
        assert entity.status_code == 200, entity.text
        assert entity.json()["id"] == f"{made.iri}/Deal"
        relation = await http_client.post(
            _url("/relationship"),
            json={"name": "has deal", "ontology": made.iri, "range": f"{made.iri}/Deal"},
        )
        assert relation.status_code == 200, relation.text
        again = await http_client.post(_url("/entity"), json={"name": "Deal", "ontology": made.iri})
        assert again.status_code == 409
        module = await http_client.post(
            _url("/entity"), json={"name": "Deal", "ontology": world.module}
        )
        assert module.status_code == 409
        assert "read-only" in module.json()["detail"]
        unnamed = await http_client.post(_url("/entity"), json={"name": "Deal"})
        assert unnamed.status_code == 409
        unknown = await http_client.post(
            _url("/entity"), json={"name": "Deal", "ontology": f"{NS}Nope"}
        )
        assert unknown.status_code == 404
    graph = world.graph(made.iri)
    assert (URIRef(f"{made.iri}/hasDeal"), RDFS.range, URIRef(f"{made.iri}/Deal")) in graph


@pytest.mark.asyncio
async def test_the_drive_and_download_routes(world, app):
    made = await world.create("member", "ws-1", "Sales")
    AUTHZ.forget_offers()
    async with client(app, "member") as http_client:
        download = await http_client.get(_url("/export", ontology_path=made.iri))
        assert download.status_code == 200, download.text
        assert 'filename="Sales.ttl"' in download.headers["content-disposition"]
        saved = await http_client.post(_url("/ontologies/drive", ontology_path=made.iri))
        assert saved.status_code == 200, saved.text
        assert saved.json()["name"] == "Sales.ttl"
    (((_, name), content),) = app.state.drive.files.items()
    assert name == "Sales.ttl"
    assert content == download.content
    async with client(app, "member2") as http_client:
        refused = await http_client.post(_url("/ontologies/drive", "ws-2", ontology_path=made.iri))
        assert refused.status_code == 404  # not one ws-2 reads


# -- the registry is a port ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_registry_is_an_adapter_the_service_is_given(world, app):
    registry = InMemoryOntologyRegistry()
    abi = world.service._abi_module_getter
    world.service = OntologyService(
        triple_store_getter=lambda: world.store, abi_module_getter=abi, registry=registry
    )
    app.dependency_overrides[get_ontology_service] = lambda: world.service
    async with client(app, "member") as http_client:
        made = await http_client.post(_url("/ontologies"), json={"name": "Sales", "label": "S"})
        assert made.status_code == 200, made.text
        taken = await http_client.post(_url("/ontologies"), json={"name": "Sales", "label": "S"})
        assert taken.status_code == 409
        AUTHZ.forget_offers()
        listed = (await http_client.get(_url("/ontologies"))).json()["items"]
        assert f"{NS}Sales" in {item["path"] for item in listed}
        added = await http_client.post(
            _url("/entity"), json={"name": "Deal", "ontology": f"{NS}Sales"}
        )
        assert added.status_code == 200, added.text
    assert registry.get_by_name("Sales").updated is not None
    # Nothing went to the Nexus graph: the content alone is in the store.
    with as_service_account("api"):
        rows = world.store.query(
            "ASK { GRAPH <http://ontology.naas.ai/graph/nexus> "
            "{ ?o a <http://ontology.naas.ai/nexus/Ontology> } }"
        )
    assert not rows.askAnswer
    assert (URIRef(f"{NS}Sales/Deal"), RDF.type, OWL.Class) in world.graph(f"{NS}Sales")
