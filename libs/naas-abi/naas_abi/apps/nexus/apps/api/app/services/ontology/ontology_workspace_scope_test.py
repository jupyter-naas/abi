"""Workspace catalog boundaries, exercised without a live server or database."""

import asyncio
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import get_current_user_required
from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import PLATFORM_ONTOLOGY_REF
from naas_abi.apps.nexus.apps.api.app.services.graph.testing import (
    acting_as_header,
    client,
    knowledge_team,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology import ontology_imports
from naas_abi.apps.nexus.apps.api.app.services.ontology import service as ontology
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary import (
    ontology__primary_adapter__FastAPI as http,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary.ontology__primary_adapter__dependencies import (
    get_ontology_service,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_imports import (
    clear_catalog_import_caches,
    load_catalog_import_graph,
)
from rdflib import Graph, URIRef
from rdflib.namespace import RDFS

PREFIXES = """@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix abi: <http://ontology.naas.ai/abi/> .
"""


@pytest.fixture
def team():
    with knowledge_team() as nexus:
        yield nexus


@pytest.fixture
def ontology_app():
    service = AsyncMock()
    service.list_ontology_files.return_value = []
    service.workspace_dictionary.return_value = {}
    app = FastAPI()
    app.include_router(http.router, prefix="/api/ontology")
    app.dependency_overrides[get_ontology_service] = lambda: service
    icons = SimpleNamespace(
        list_icons=AsyncMock(return_value=[]), save_icon=AsyncMock(return_value=None)
    )
    app.dependency_overrides[http.get_ontology_icons_service] = lambda: icons
    acting_as_header(app)
    with patch.object(
        http, "_catalog_refs_for_workspace", new=AsyncMock(return_value=["fixture:Public.ttl"])
    ):
        yield app, service


READS = [
    "",
    "/dictionary",
    "/classes",
    "/relationships",
    "/ontologies",
    "/overview/stats?ontology_path=x",
    "/overview/stats/all",
    "/counts/types",
    "/overview/graph",
    "/overview/parents?ontology_path=x&class_iris=urn:c",
    "/overview/hierarchy?ontology_path=x&class_iris=urn:c",
    "/process-slices?path=x",
    "/export?ontology_path=x",
    "/icons",
]
# (method, route, body): state changes of the workspace's ontology.
WRITES = [
    ("POST", "/entity", {"name": "E"}),
    ("POST", "/relationship", {"name": "R"}),
    ("PATCH", "/terms", {"ontology": "x", "iri": "urn:c", "label": "L"}),
    ("DELETE", "/terms?ontology=x&iri=urn:c", None),
    ("PATCH", "/ontologies?ontology=x", {"label": "L"}),
    ("DELETE", "/ontologies?ontology=x", None),
    ("POST", "/import", None),
    (
        "PUT",
        "/icons",
        {"kind": "entity", "resource_id": "urn:term", "icon": "material-symbols-light:public"},
    ),
]
# Refreshing the caches of the ontology section is for administrators.
ADMIN = [("POST", "/cache/clear"), ("POST", "/bfo-bucket/refresh")]


def _url(route: str, workspace: str) -> str:
    return "/api/ontology" + route + ("&" if "?" in route else "?") + f"workspace_id={workspace}"


def _body(route: str) -> dict | None:
    return {"iri": "urn:c"} if route == "/bfo-bucket/refresh" else None


@pytest.mark.asyncio
@pytest.mark.parametrize("user", ["viewer", "member", "admin", "owner"])
async def test_every_role_reads_the_catalog_of_its_workspace(team, ontology_app, user) -> None:
    app, service = ontology_app
    async with client(app, user) as http_client:
        for route in READS:
            response = await http_client.get(_url(route, "ws-1"))
            assert response.status_code not in (401, 403), (user, route, response.text)
        # Which workspace is named matters: ws-2 is not theirs.
        for route in READS:
            response = await http_client.get(_url(route, "ws-2"))
            assert response.status_code == 403, (user, route)


@pytest.mark.asyncio
async def test_a_stranger_reads_nothing_and_no_workspace_means_no_answer(
    team, ontology_app
) -> None:
    app, service = ontology_app
    async with client(app, "stranger") as http_client:
        for route in READS:
            assert (await http_client.get(_url(route, "ws-1"))).status_code == 403, route
        assert (await http_client.get("/api/ontology/ontologies")).status_code == 422
    service.list_ontology_files.assert_not_awaited()


@pytest.mark.asyncio
async def test_only_members_change_the_ontology_and_only_admins_refresh_it(
    team, ontology_app
) -> None:
    app, _ = ontology_app
    async with client(app, "viewer") as viewer:
        for method, route, body in WRITES:
            response = await viewer.request(method, _url(route, "ws-1"), json=body)
            assert response.status_code == 403, route
        for method, route in ADMIN:
            response = await viewer.request(method, _url(route, "ws-1"), json=_body(route))
            assert response.status_code == 403, route
    async with client(app, "member") as member:
        for method, route, body in WRITES:
            response = await member.request(method, _url(route, "ws-1"), json=body)
            assert response.status_code not in (401, 403), (route, response.text)
        for method, route in ADMIN:
            response = await member.request(method, _url(route, "ws-1"), json=_body(route))
            assert response.status_code == 403, route
    async with client(app, "admin") as admin:
        for method, route in ADMIN:
            response = await admin.request(method, _url(route, "ws-1"), json=_body(route))
            assert response.status_code not in (401, 403), (route, response.text)


@pytest.mark.asyncio
async def test_icons_say_whether_the_caller_may_edit_them(team, ontology_app) -> None:
    app, _ = ontology_app
    for user, can_edit in {"viewer": False, "member": True, "admin": True}.items():
        async with client(app, user) as http_client:
            response = await http_client.get(_url("/icons", "ws-1"))
            assert response.json()["can_edit"] is can_edit, user


@pytest.mark.asyncio
async def test_a_workspace_without_the_ontology_feature_is_closed(ontology_app) -> None:
    # The deployment's default: members and viewers do not use the ontology section.
    from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam

    app, _ = ontology_app
    nexus = NexusIam()
    scope = nexus.workspace("org-1", "ws-1")
    nexus.grant("member", "member", scope)
    nexus.grant("admin", "admin", scope)
    with nexus.installed():
        async with client(app, "member") as member:
            response = await member.get(_url("/ontologies", "ws-1"))
            assert response.status_code == 403
            assert "feature" in response.json()["detail"]
        async with client(app, "admin") as admin:
            assert (await admin.get(_url("/ontologies", "ws-1"))).status_code == 200


@pytest.mark.asyncio
async def test_a_deny_on_one_ontology_takes_it_out_of_every_read(team) -> None:
    """Bob may not get the Agent ontology (a Deny at his workspace): it is not
    listed, its path is not found, and the routes that read every enabled
    ontology read the others only. The simulator's answer is what every route
    applies."""
    from naas_abi_core.engine.call_context import as_service_account
    from naas_abi_core.services.iam.policy import POLICY_VERSION

    bfo, agent = "/o/ontologies/modules/BFO.ttl", "/o/ontologies/modules/AgentOntology.ttl"

    def file(path: str, name: str) -> SimpleNamespace:
        return SimpleNamespace(
            path=path,
            name=name,
            module_name="core",
            submodule_name=None,
            description=None,
            license=None,
            contributors=[],
            date=None,
            imports=[],
        )

    files = {bfo: file(bfo, "BFO core"), agent: file(agent, "Agent")}

    async def list_ontology_files(catalog_refs=None):
        refs = catalog_refs if catalog_refs is not None else list(files)
        # A ref is a path, or ``<module>:<file>`` (``ontology_matches_seed``).
        named = {r.rsplit(":", 1)[-1].lower() for r in refs}
        return [
            item for path, item in files.items() if path in refs or Path(path).name.lower() in named
        ]

    async def list_classes(ontology_path, catalog_refs=None):
        known = [f.path for f in await list_ontology_files(catalog_refs)]
        if ontology_path is not None and ontology_path not in known:
            raise ontology.OntologyPathNotFoundError(ontology_path)
        return []

    service = SimpleNamespace(
        list_ontology_files=AsyncMock(side_effect=list_ontology_files),
        ontology_stats=AsyncMock(return_value={}),
        list_classes=AsyncMock(side_effect=list_classes),
        workspace_dictionary=AsyncMock(return_value={}),
        list_items=AsyncMock(return_value=[]),
    )
    app = FastAPI()
    app.include_router(http.router, prefix="/api/ontology")
    app.dependency_overrides[get_ontology_service] = lambda: service
    acting_as_header(app)
    with as_service_account("engine"):
        deny = team.iam.create_policy(
            "Bob: BFO only",
            {
                "version": POLICY_VERSION,
                "statements": [
                    {
                        "effect": "Deny",
                        "actions": ["nexus:GetOntology", "nexus:ExportOntology"],
                        "resources": ["${scope}/nexus:ontology/*AgentOntology.ttl"],
                    }
                ],
            },
        )
        team.iam.attach_policy(deny.id, team.principal("member"), team.workspace("org-1", "ws-1"))
    enabled = ["core:bfo.ttl", "core:agentontology.ttl"]
    with patch.object(http, "_catalog_refs_for_workspace", new=AsyncMock(return_value=enabled)):
        async with client(app, "member") as bob:
            listed = await bob.get(_url("/ontologies", "ws-1"))
            assert [i["path"] for i in listed.json()["items"]] == [bfo]
            denied = await bob.get(_url(f"/classes?ontology_path={agent}", "ws-1"))
            assert denied.status_code == 404, denied.text
            assert (
                await bob.get(_url(f"/overview/stats?ontology_path={agent}", "ws-1"))
            ).status_code == 403
            assert (await bob.get(_url(f"/classes?ontology_path={bfo}", "ws-1"))).status_code == 200
            for route in ("", "/dictionary", "/classes"):
                assert (await bob.get(_url(route, "ws-1"))).status_code == 200, route
        # Every read went through the readable files only.
        for method in (service.list_classes, service.workspace_dictionary, service.list_items):
            assert all(call.kwargs["catalog_refs"] == [bfo] for call in method.await_args_list), (
                method
            )
        # Another member, not denied, reads both.
        async with client(app, "member2") as other:
            listed = await other.get(_url("/ontologies", "ws-2"))
            assert [i["path"] for i in listed.json()["items"]] == [bfo, agent]


class HttpScopeTests(unittest.IsolatedAsyncioTestCase):
    async def test_saved_empty_assignments_deny(self) -> None:
        from unittest.mock import MagicMock

        from naas_abi.apps.nexus.apps.api.app.core import database
        from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.secondary import (
            resource_access_postgres as policies,
        )

        session = MagicMock()
        session.return_value.__aenter__ = AsyncMock(return_value=SimpleNamespace())
        session.return_value.__aexit__ = AsyncMock(return_value=False)
        with (
            patch.object(database, "AsyncSessionLocal", session),
            patch.object(
                policies,
                "load_resource_policy",
                AsyncMock(return_value=SimpleNamespace(data={"enabled": []})),
            ) as load,
        ):
            self.assertEqual(await http._catalog_refs_for_workspace("allowed"), [])
            self.assertEqual(load.call_args.args[1:], ("allowed", "ontologies"))

    async def test_the_offer_names_the_ontologies_iam_lets_the_caller_use(self) -> None:
        """Where the workspace's access policy is an allow-list, its ``OfferOntologies``
        is what is read, each ref decided by IAM (``UseOntology``); the stored list is
        not read."""
        from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
        from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer

        offered = Offer.of(ontologies=["bfo:bfo-core.ttl", "acme:Sales.ttl"])
        allowed = AsyncMock(return_value={"bfo:bfo-core.ttl"})
        with (
            patch.object(AUTHZ, "container_of", AsyncMock(return_value="ws-container")),
            patch.object(AUTHZ, "offer_of", AsyncMock(return_value=offered)),
            patch.object(AUTHZ, "allowed_ids", allowed),
            patch.object(http, "_stored_refs", AsyncMock(side_effect=AssertionError)),
        ):
            refs = await http._catalog_refs_for_workspace("ws-1", SimpleNamespace(id="bob"))
        self.assertEqual(refs, ["bfo:bfo-core.ttl"])
        self.assertEqual(allowed.call_args.args, ("UseOntology",))

    async def test_every_ontology_file_offered_is_each_file_decided_by_iam(self) -> None:
        """A workspace offering every file (``*``, #2016) reads each file of the
        deployment IAM lets the caller use, as if each were named."""
        from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
        from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer

        allowed = AsyncMock(return_value={"bfo:bfo-core.ttl"})
        every = ["acme:sales.ttl", "bfo:bfo-core.ttl"]
        with (
            patch.object(AUTHZ, "container_of", AsyncMock(return_value="ws-container")),
            patch.object(AUTHZ, "offer_of", AsyncMock(return_value=Offer.of(ontologies=["*"]))),
            patch.object(AUTHZ, "allowed_ids", allowed),
            patch.object(http, "_every_ref", AsyncMock(return_value=every)),
        ):
            refs = await http._catalog_refs_for_workspace("ws-1", SimpleNamespace(id="bob"))
        self.assertEqual(refs, ["bfo:bfo-core.ttl"])
        self.assertEqual(allowed.call_args.kwargs["ids"], every)

    async def test_every_ontology_file_keeps_the_created_ontologies_beside_it(self) -> None:
        """Every file of the catalog, and what the offer names by IRI beside it: its own
        created ontologies and its organization's shared ones (#1718)."""
        from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
        from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer

        offer = Offer.of(ontologies=["*", "http://o/Deals"], ontologies_org=["http://o/OrgWide"])
        allowed = AsyncMock(side_effect=lambda _action, **kw: set(kw["ids"]))
        with (
            patch.object(AUTHZ, "container_of", AsyncMock(return_value="ws-container")),
            patch.object(AUTHZ, "offer_of", AsyncMock(return_value=offer)),
            patch.object(AUTHZ, "allowed_ids", allowed),
            patch.object(http, "_every_ref", AsyncMock(return_value=["bfo:bfo-core.ttl"])),
        ):
            refs = await http._catalog_refs_for_workspace("ws-1", SimpleNamespace(id="bob"))
        self.assertEqual(refs, ["bfo:bfo-core.ttl", "http://o/Deals", "http://o/OrgWide"])

    async def test_every_ref_is_each_file_of_the_catalog_not_a_created_ontology(self) -> None:
        from naas_abi.apps.nexus.apps.api.app.services.registry import ServiceRegistry
        from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary import (
            resource_access,
        )

        entries = [
            {"id": "bfo:bfo-core.ttl", "source": "module"},
            {"id": "workspace:deals", "source": "workspace"},
        ]
        with (
            patch.object(resource_access, "ontology_entries", AsyncMock(return_value=entries)),
            patch.object(ServiceRegistry, "instance", lambda: SimpleNamespace(ontology=None)),
        ):
            self.assertEqual(await http._every_ref(), ["bfo:bfo-core.ttl"])

    async def asyncSetUp(self) -> None:
        self.nexus = knowledge_team()
        self.nexus.__enter__()
        self.addCleanup(self.nexus.__exit__, None, None, None)
        self.app = FastAPI()
        self.app.include_router(http.router, prefix="/api/ontology")
        self.service = SimpleNamespace(list_ontology_files=AsyncMock(return_value=[]))
        self.app.dependency_overrides[get_ontology_service] = lambda: self.service
        acting_as_header(self.app)
        self.client = client(self.app, "viewer")

    async def asyncTearDown(self) -> None:
        await self.client.aclose()

    async def test_anonymous_cannot_read_catalog(self) -> None:
        def anonymous() -> None:
            raise HTTPException(401)

        self.app.dependency_overrides[get_current_user_required] = anonymous
        response = await self.client.get("/api/ontology/ontologies?workspace_id=ws-1")
        self.assertEqual(response.status_code, 401)
        self.service.list_ontology_files.assert_not_awaited()

    async def test_private_paths_are_rejected_before_reads_and_export(self) -> None:
        with patch.object(
            http,
            "_catalog_refs_for_workspace",
            new=AsyncMock(return_value=["fixture:Public.ttl"]),
        ):
            for route in ["/overview/stats", "/export", "/overview/parents", "/overview/hierarchy"]:
                with self.subTest(route=route):
                    response = await self.client.get(
                        "/api/ontology" + route,
                        params={
                            "workspace_id": "ws-1",
                            "ontology_path": "/private.ttl",
                            "class_iris": "urn:class",
                        },
                    )
                    self.assertEqual(response.status_code, 404, response.text)

    async def test_expansion_forwards_workspace_catalog_to_service(self) -> None:
        self.service.list_ontology_files.return_value = [SimpleNamespace(path="/allowed.ttl")]
        for route, method in [
            ("parents", "get_class_parents"),
            ("hierarchy", "get_subclassof_hierarchy"),
        ]:
            handler = AsyncMock(return_value=SimpleNamespace(nodes=[], edges=[]))
            setattr(self.service, method, handler)
            with patch.object(
                http,
                "_catalog_refs_for_workspace",
                new=AsyncMock(return_value=["fixture:Public.ttl"]),
            ):
                response = await self.client.get(
                    "/api/ontology/overview/" + route,
                    params={
                        "workspace_id": "ws-1",
                        "ontology_path": "/allowed.ttl",
                        "class_iris": "urn:child",
                    },
                )
                self.assertEqual(response.status_code, 200, response.text)
                # The workspace's enabled files the caller may get, by path.
                handler.assert_awaited_once_with(
                    class_iris=["urn:child"],
                    ontology_path="/allowed.ttl",
                    catalog_refs=["/allowed.ttl"],
                )


class ImportBoundaryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name) / "fixture" / "ontologies" / "modules"
        self.root.mkdir(parents=True)
        self.public = self.write(
            "Public",
            '<urn:public> a owl:Ontology; rdfs:label "Public"; owl:imports <urn:private>, <urn:shared>, <https://not-fetched.invalid/ontology> . <urn:child> a owl:Class; rdfs:subClassOf <urn:private-type>, <urn:shared-type> .',
        )
        self.private = self.write(
            "Private",
            '<urn:private> a owl:Ontology; rdfs:label "Private" . <urn:private-type> a owl:Class; rdfs:label "Private label"; skos:definition "Private definition" .',
        )
        self.shared = self.write(
            "Shared",
            '<urn:shared> a owl:Ontology; rdfs:label "Shared"; owl:imports <urn:public> . <urn:shared-type> a owl:Class; rdfs:label "Shared label" .',
        )
        module = SimpleNamespace(
            ontologies=list(map(str, [self.public, self.private, self.shared])),
            engine=SimpleNamespace(modules={}),
        )
        self.service = ontology.OntologyService(abi_module_getter=lambda: module)

    def tearDown(self) -> None:
        clear_catalog_import_caches()
        self.temp.cleanup()

    async def test_a_path_names_exactly_its_file_as_a_catalog_ref(self) -> None:
        """``ontology_catalog_scope`` narrows a workspace's refs to the paths the
        caller may read: a path selects its file alone."""
        every = await self.service.list_ontology_files(
            catalog_refs=["fixture:Public.ttl", "fixture:Private.ttl", "fixture:Shared.ttl"]
        )
        self.assertEqual(len(every), 3)
        only = await self.service.list_ontology_files(catalog_refs=[str(self.public)])
        self.assertEqual([item.path for item in only], [str(self.public)])
        self.assertEqual(await self.service.list_ontology_files(catalog_refs=[]), [])

    def write(self, name: str, content: str) -> Path:
        path = self.root / f"{name}.ttl"
        path.write_text(PREFIXES + content)
        return path

    def test_imports_cycles_and_cache_follow_permission_snapshot(self) -> None:
        original_parse = Graph.parse
        reads = []

        def local_parse(graph: Graph, source: str, *args: Any, **kwargs: Any) -> Graph:
            reads.append(str(source))
            self.assertIn(str(source), list(map(str, [self.public, self.private, self.shared])))
            return original_parse(graph, source, *args, **kwargs)

        with patch.object(Graph, "parse", local_parse):
            wide = load_catalog_import_graph(
                str(self.public), list(map(str, [self.public, self.private, self.shared])), {}
            )
            self.assertEqual(
                str(wide.value(URIRef("urn:private-type"), RDFS.label)), "Private label"
            )
            narrow = load_catalog_import_graph(
                str(self.public), list(map(str, [self.public, self.shared])), {}
            )
            self.assertIsNone(narrow.value(URIRef("urn:private-type"), RDFS.label))
            self.assertEqual(
                str(narrow.value(URIRef("urn:shared-type"), RDFS.label)), "Shared label"
            )
            self.shared.write_text(
                self.shared.read_text().replace("Shared label", "Updated shared label")
            )
            updated = load_catalog_import_graph(
                str(self.public), list(map(str, [self.public, self.shared])), {}
            )
            self.assertEqual(
                str(updated.value(URIRef("urn:shared-type"), RDFS.label)), "Updated shared label"
            )
        self.assertTrue(reads)
        with self.assertRaises(ValueError):
            load_catalog_import_graph(str(self.private), [str(self.public)], {})

    async def test_graph_parents_and_hierarchy_do_not_use_prior_global_imports(self) -> None:
        ontology._populate_dynamic_uri_map([str(self.private)])
        for method in [self.service.get_class_parents, self.service.get_subclassof_hierarchy]:
            with self.subTest(method=method.__name__):
                result = await method(
                    ["urn:child"],
                    str(self.public),
                    catalog_refs=["fixture:Public.ttl", "fixture:Shared.ttl"],
                )
                labels = {node.label for node in result.nodes}
                self.assertIn("Shared label", labels)
                self.assertNotIn("Private label", labels)

    async def test_excluded_malformed_file_is_not_parsed(self) -> None:
        self.private.write_text("malformed Turtle")
        files = await self.service.list_ontology_files(["fixture:Public.ttl"])
        self.assertEqual([file.path for file in files], [str(self.public)])
        self.assertEqual(await self.service.list_ontology_files([]), [])

    async def test_overview_does_not_enrich_from_global_triple_store(self) -> None:
        with patch.object(
            self.service,
            "_get_triple_store",
            side_effect=AssertionError("Global store must not be consulted"),
        ):
            result = await self.service.get_overview_graph(
                ontology_path=None, catalog_refs=["fixture:Public.ttl"]
            )
            self.assertTrue(result.nodes)
            self.assertNotIn("Private label", {node.label for node in result.nodes})

    def test_explicit_shared_aliases_and_relocated_package_imports(self) -> None:
        self.public.write_text(
            PREFIXES
            + "<urn:public> a owl:Ontology; owl:imports <https://example.org/shared>, <file:///old/host/pkg/ontologies/Dependency.ttl> ."
        )
        dependency = self.write(
            "Dependency",
            '<urn:dependency> a owl:Ontology; abi:pythonPackage "pkg"; abi:ontologyResource "ontologies/Dependency.ttl" . <urn:dependency-type> a owl:Class; rdfs:label "Dependency label" .',
        )
        graph = load_catalog_import_graph(
            str(self.public),
            list(map(str, [self.public, self.shared, dependency])),
            {"https://example.org/shared": "mid-level/Shared.ttl"},
        )
        self.assertEqual(str(graph.value(URIRef("urn:shared-type"), RDFS.label)), "Shared label")
        self.assertEqual(
            str(graph.value(URIRef("urn:dependency-type"), RDFS.label)), "Dependency label"
        )

    def test_aliased_imports_resolve_from_bundled_dir_only(self) -> None:
        # Standard upper ontologies (BFO, CCO) ship with the package, outside any
        # workspace catalog. An aliased import reaches them, transitively; an
        # IRI that is not aliased never does.
        bundled = Path(self.temp.name) / "bundled"
        (bundled / "mid-level").mkdir(parents=True)
        (bundled / "top-level").mkdir(parents=True)
        (bundled / "mid-level" / "Upper.ttl").write_text(
            PREFIXES
            + "<https://example.org/upper> a owl:Ontology; owl:imports <https://example.org/root> . "
            + '<urn:upper-type> a owl:Class; rdfs:label "Upper label"; rdfs:subClassOf <urn:root-type> .'
        )
        (bundled / "top-level" / "Root.ttl").write_text(
            PREFIXES
            + "<https://example.org/root> a owl:Ontology . "
            + '<urn:root-type> a owl:Class; rdfs:label "Root label" .'
        )
        (bundled / "mid-level" / "Unaliased.ttl").write_text(
            PREFIXES + '<urn:unaliased-type> a owl:Class; rdfs:label "Unaliased label" .'
        )
        self.public.write_text(
            PREFIXES
            + "<urn:public> a owl:Ontology; owl:imports <https://example.org/upper>, <https://example.org/unaliased> ."
        )
        graph = load_catalog_import_graph(
            str(self.public),
            [str(self.public)],
            {
                "https://example.org/upper": "mid-level/Upper.ttl",
                "https://example.org/root": "top-level/Root.ttl",
            },
            bundled_dir=str(bundled),
        )
        self.assertEqual(str(graph.value(URIRef("urn:upper-type"), RDFS.label)), "Upper label")
        self.assertEqual(str(graph.value(URIRef("urn:root-type"), RDFS.label)), "Root label")
        self.assertIsNone(graph.value(URIRef("urn:unaliased-type"), RDFS.label))
        # Without a bundled dir, the alias stays an unresolved reference.
        clear_catalog_import_caches()
        bare = load_catalog_import_graph(
            str(self.public),
            [str(self.public)],
            {"https://example.org/upper": "mid-level/Upper.ttl"},
        )
        self.assertIsNone(bare.value(URIRef("urn:upper-type"), RDFS.label))


@pytest.mark.asyncio
async def test_a_request_lists_each_catalog_once() -> None:
    """``remember_listings``: within one request (its context) a listing of the same
    refs is parsed once; another request lists again."""
    import contextvars

    service = ontology.OntologyService(abi_module_getter=lambda: None)
    parsed: list[object] = []

    async def listing(catalog_refs):
        parsed.append(catalog_refs)
        return [SimpleNamespace(path="/a.ttl")]

    service._list_ontology_files = listing  # type: ignore[method-assign]

    async def one_request() -> None:
        ontology.remember_listings()
        await service.list_ontology_files(catalog_refs=["x"])
        await service.list_ontology_files(catalog_refs=["x"])
        ontology.remember_listing(["/a.ttl"], [SimpleNamespace(path="/a.ttl")])
        await service.list_ontology_files(catalog_refs=["/a.ttl"])

    await contextvars.copy_context().run(lambda: asyncio.ensure_future(one_request()))
    # Each listed with the platform ontology, every workspace's (#2234).
    x = ["x", PLATFORM_ONTOLOGY_REF]
    assert parsed == [x]
    await service.list_ontology_files(catalog_refs=["x"])
    assert parsed == [x, x]


@pytest.mark.asyncio
async def test_an_icon_is_set_only_on_what_the_caller_reads(team) -> None:
    """Bob may not get the Agent ontology: its file is not among what he may set an
    icon on (the icons service then answers 404, as for any file outside the
    workspace), BFO's is."""
    from naas_abi_core.engine.call_context import as_service_account
    from naas_abi_core.services.iam.policy import POLICY_VERSION

    bfo, agent = "/o/ontologies/modules/BFO.ttl", "/o/ontologies/modules/AgentOntology.ttl"
    files = [SimpleNamespace(path=bfo), SimpleNamespace(path=agent)]

    async def list_ontology_files(catalog_refs=None):
        return [
            f
            for f in files
            if catalog_refs is None or f.path in catalog_refs or catalog_refs == ["*"]
        ]

    service = SimpleNamespace(
        list_ontology_files=AsyncMock(side_effect=list_ontology_files),
        workspace_dictionary=AsyncMock(return_value={"items": []}),
    )
    saved: list[tuple] = []
    icons = SimpleNamespace(
        list_icons=AsyncMock(return_value=[]),
        save_icon=AsyncMock(side_effect=lambda *args: saved.append(args)),
    )
    app = FastAPI()
    app.include_router(http.router, prefix="/api/ontology")
    app.dependency_overrides[get_ontology_service] = lambda: service
    app.dependency_overrides[http.get_ontology_icons_service] = lambda: icons
    acting_as_header(app)
    with as_service_account("engine"):
        deny = team.iam.create_policy(
            "Bob: BFO only",
            {
                "version": POLICY_VERSION,
                "statements": [
                    {
                        "effect": "Deny",
                        "actions": ["nexus:GetOntology"],
                        "resources": ["${scope}/nexus:ontology/*AgentOntology.ttl"],
                    }
                ],
            },
        )
        team.iam.attach_policy(deny.id, team.principal("member"), team.workspace("org-1", "ws-1"))
    with patch.object(http, "_catalog_refs_for_workspace", new=AsyncMock(return_value=["*"])):
        async with client(app, "member") as bob:
            for path in (bfo, agent):
                await bob.put(
                    _url("/icons", "ws-1"),
                    json={
                        "kind": "file",
                        "resource_id": path,
                        "icon": "material-symbols-light:public",
                    },
                )
    allowed_sets = [call.args[2] for call in icons.save_icon.await_args_list]
    assert allowed_sets and all(("file", agent) not in allowed for allowed in allowed_sets)
    assert all(("file", bfo) in allowed for allowed in allowed_sets)


def test_ontology_writes_are_the_workspaces_activity(workspace_activity):
    from datetime import datetime

    from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary.ontology__primary_adapter__schemas import (  # noqa: E501
        EntityCreate,
    )

    item = SimpleNamespace(
        id="abi:Invoice",
        name="Invoice",
        type="entity",
        description=None,
        example=None,
        parent_id=None,
        parent_name=None,
        created_at=datetime(2026, 12, 2),
        updated_at=datetime(2026, 12, 2),
    )
    # A class goes to an ontology the workspace made (#1718): the service resolves it.
    service = SimpleNamespace(
        editable_ontology=AsyncMock(return_value=SimpleNamespace(iri="https://example.org/Sales")),
        add_class=AsyncMock(return_value=item),
        delete_term=AsyncMock(return_value=[]),
        list_ontology_files=AsyncMock(
            return_value=[SimpleNamespace(path="https://example.org/Sales")]
        ),
    )

    async def run() -> None:
        await http.create_entity(
            EntityCreate(name="Invoice"),
            workspace_id="ws-1",
            ontology_service=service,
            catalog_refs=[],
        )
        await http.delete_term(
            ontology="https://example.org/Sales",
            iri="abi:Invoice",
            workspace_id="ws-1",
            ontology_service=service,
            catalog_refs=[],
        )

    asyncio.run(run())
    assert [
        (e.workspace_id, e.action, e.resource_type, e.resource_id, e.summary)
        for e in workspace_activity.entries
    ] == [
        ("ws-1", "created", "ontology", "abi:Invoice", "Invoice"),
        ("ws-1", "deleted", "ontology", "abi:Invoice", ""),
    ]


def test_the_platform_ontology_reads_its_imports_without_listing_them() -> None:
    """A workspace lists the platform ontology alone (#2234); its imports (the event
    types, the action types, the Nexus platform model) resolve from the platform's files,
    none of which the workspace's catalog lists."""
    from naas_abi import PLATFORM_ONTOLOGY_FILE

    clear_catalog_import_caches()
    root = str(PLATFORM_ONTOLOGY_FILE)
    graph = ontology._import_graph(root, [root])
    abi = "http://ontology.naas.ai/abi/"
    for term, label in (
        (f"{abi}LogProcess", "log process"),
        (f"{abi}keyvalue/KeyValueSet", "KeyValueSet"),
        (f"{abi}action/keyvalue/Set", "keyvalue:Set"),
        ("http://ontology.naas.ai/nexus/Workspace", "Workspace"),
        (f"{abi}service/keyvalue", "keyvalue"),
    ):
        assert str(graph.value(URIRef(term), RDFS.label)) == label, term
    # One graph for every workspace, whatever else its catalog holds.
    assert ontology._import_graph(root, [root, "/elsewhere/Other.ttl"]) is graph
    clear_catalog_import_caches()


def test_only_what_the_platform_ontology_imports_resolves_outside_the_catalog(
    tmp_path: Path,
) -> None:
    """A workspace's own file resolves an import of what the platform ontology imports
    (EventOntology), never another file of the platform it does not import."""
    mine = tmp_path / "Mine.ttl"
    mine.write_text(
        PREFIXES
        + "<urn:mine> a owl:Ontology ;\n"
        + "  owl:imports <http://ontology.naas.ai/abi/EventService> ,\n"
        + "    <http://ontology.naas.ai/abi/NaasAbiOntology> .\n"
    )
    clear_catalog_import_caches()
    graph = ontology._import_graph(str(mine), [str(mine)])
    abi = "http://ontology.naas.ai/abi/"
    assert str(graph.value(URIRef(f"{abi}LogProcess"), RDFS.label)) == "log process"
    assert (URIRef(f"{abi}NaasAbiOntology"), None, None) not in graph
    clear_catalog_import_caches()


def test_the_platform_ontology_holds_all_of_abi_in_its_one_card() -> None:
    """Opened, counted or read into the dictionary, the platform ontology is the whole
    ontology of ABI (#2234): every file of the platform it imports, not BFO nor CCO, as a
    fresh graph each time (a caller that changes it changes no other read)."""
    from naas_abi import PLATFORM_ONTOLOGY_FILE
    from rdflib import OWL, RDF

    clear_catalog_import_caches()
    graph = ontology._load_ontology_graph(str(PLATFORM_ONTOLOGY_FILE))
    abi = "http://ontology.naas.ai/abi/"
    for term in (
        f"{abi}LogProcess",
        f"{abi}keyvalue/KeyValueSet",
        f"{abi}action/nexus/CreateWorkspace",
        f"{abi}BuiltInViewerRole",
        "http://ontology.naas.ai/nexus/Workspace",
    ):
        assert (URIRef(term), RDF.type, OWL.Class) in graph, term
    assert (URIRef(f"{abi}service/keyvalue"), RDF.type, URIRef(f"{abi}Service")) in graph
    bfo = URIRef("http://purl.obolibrary.org/obo/bfo/2020/bfo-core.ttl")
    assert (bfo, RDF.type, OWL.Ontology) not in graph
    again = ontology._load_ontology_graph(str(PLATFORM_ONTOLOGY_FILE))
    graph.remove((URIRef(f"{abi}LogProcess"), None, None))
    assert (URIRef(f"{abi}LogProcess"), RDF.type, OWL.Class) in again
    clear_catalog_import_caches()


@pytest.mark.asyncio
async def test_the_iam_ontology_is_read_through_the_platform_ontology_never_listed() -> None:
    """The IAM ontology (services, features, built-in roles) is a part of the platform
    ontology (#2234): its terms are in that card, and no listing shows it on its own."""
    from naas_abi import IAM_ONTOLOGY_FILE, PLATFORM_ONTOLOGY_FILE

    module = SimpleNamespace(
        ontologies=[str(PLATFORM_ONTOLOGY_FILE), str(IAM_ONTOLOGY_FILE)],
        engine=SimpleNamespace(modules={}),
    )
    service = ontology.OntologyService(abi_module_getter=lambda: module)
    service._list_remote_ontology_files = lambda _refs: []  # type: ignore[method-assign]
    service._list_created_ontology_files = lambda _refs: []  # type: ignore[method-assign]
    listed = await service.list_ontology_files_live(None)
    assert [item.path for item in listed] == [str(PLATFORM_ONTOLOGY_FILE)]
    graph = ontology._load_ontology_graph(str(PLATFORM_ONTOLOGY_FILE))
    abi = "http://ontology.naas.ai/abi/"
    assert (URIRef(f"{abi}service/keyvalue"), None, None) in graph


@pytest.mark.asyncio
async def test_the_platform_ontology_downloads_as_its_card_shows_it(tmp_path: Path) -> None:
    """Exported, the platform ontology is all of ABI (#2234), as its card shows it; and its
    shared graph is read again when one of its files changes."""
    from naas_abi import PLATFORM_ONTOLOGY_FILE

    clear_catalog_import_caches()
    service = ontology.OntologyService(abi_module_getter=lambda: None)
    export = await service.export_ontology(str(PLATFORM_ONTOLOGY_FILE))
    assert export.filename == "PlatformOntology.ttl"
    graph = Graph().parse(data=export.content.decode("utf-8"), format="turtle")
    abi = "http://ontology.naas.ai/abi/"
    assert (URIRef(f"{abi}service/keyvalue"), None, None) in graph
    assert (URIRef(f"{abi}keyvalue/KeyValueSet"), None, None) in graph
    root = str(PLATFORM_ONTOLOGY_FILE)
    extra = ontology._platform_imports()
    first = load_catalog_import_graph(root, [root], {}, extra=extra)
    with patch.object(
        ontology_imports, "_version", lambda path: (0, 0) if path != root else (1, 1)
    ):
        assert load_catalog_import_graph(root, [root], {}, extra=extra) is not first
    clear_catalog_import_caches()
