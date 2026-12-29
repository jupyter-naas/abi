"""Persistent config seeds and admin overrides using an isolated SQLite database."""

import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from naas_abi.apps.nexus.apps.api.app.models import (
    OrganizationModel,
    UserModel,
    WorkspaceModel,
    WorkspaceResourcePolicyModel,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.secondary import (
    resource_access_postgres as repo,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.resource_access import (
    PolicyConflictError,
    ResourceAccessService,
)
from naas_abi.apps.nexus.graph_policy_config import (
    NEXUS_GRAPH,
    SCHEMA_GRAPH,
    WorkspaceGraphPolicyConfig,
)
from naas_abi_core.services.triple_store.iam_catalog import user_graph
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


class ResourceAccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite://")
        tables = [
            UserModel.__table__,
            OrganizationModel.__table__,
            WorkspaceModel.__table__,
            WorkspaceResourcePolicyModel.__table__,
        ]
        async with self.engine.begin() as connection:
            for table in tables:
                await connection.run_sync(table.create)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.sessions() as db:
            db.add(
                UserModel(
                    id="admin",
                    name="Admin",
                    email="a@example.org",
                )
            )
            # What the configuration's seeding made (``seeded``).
            db.add(
                OrganizationModel(
                    id="org", name="Organization", slug="org", owner_id="admin", seeded=True
                )
            )
            for workspace_id in ("a", "b"):
                db.add(
                    WorkspaceModel(
                        id=workspace_id,
                        name=workspace_id.upper(),
                        slug=workspace_id,
                        owner_id="admin",
                        organization_id="org",
                        seeded=True,
                    )
                )
            await db.commit()
        self.seed = SimpleNamespace(
            slug="a",
            ontologies=["fixture:Public.ttl"],
            graphs=WorkspaceGraphPolicyConfig(read=["urn:public"], include_owned=False),
        )
        self.settings = SimpleNamespace(
            organizations=[SimpleNamespace(slug="org", workspaces=[self.seed])]
        )
        self.config = patch.object(repo, "live_settings", return_value=self.settings)
        self.config.start()
        self.addCleanup(self.config.stop)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_the_configured_assignments_keep_to_the_workspace_seeding_made(self):
        # A person's organization and workspace holding the configured slugs (seeding
        # refuses them) are given none of the configuration's graphs.
        async with self.sessions() as db:
            await db.execute(text("UPDATE workspaces SET slug = 'a-old' WHERE id = 'a'"))
            await db.execute(text("UPDATE organizations SET slug = 'org-old' WHERE id = 'org'"))
            db.add(OrganizationModel(id="mine", name="Mine", slug="org", owner_id="admin"))
            db.add(
                WorkspaceModel(
                    id="ws-mine", name="Mine", slug="a", owner_id="admin", organization_id="mine"
                )
            )
            await db.commit()
            graphs = await repo.load_resource_policy(db, "ws-mine", "graphs")
            ontologies = await repo.load_resource_policy(db, "ws-mine", "ontologies")
        self.assertEqual(graphs.data["read"], [])
        self.assertEqual(ontologies.data["enabled"], [])

    async def test_seed_once_and_admin_changes_survive_config_changes_and_new_sessions(
        self,
    ):
        async with self.sessions() as db:
            first = await repo.load_resource_policy(db, "a", "ontologies")
            self.assertEqual(first.data["enabled"], ["fixture:Public.ttl"])
            await ResourceAccessService(repo.ResourcePolicyPostgres(db)).save(
                "a", "ontologies", {"enabled": []}, first.revision, "admin"
            )
        self.seed.ontologies = ["fixture:Private.ttl"]
        async with self.sessions() as db:
            saved = await repo.load_resource_policy(db, "a", "ontologies")
            self.assertEqual(saved.data, {"enabled": []})
            self.assertEqual(saved.revision, 2)
            self.assertEqual(saved.updated_by, "admin")
            self.assertEqual(
                (await repo.load_resource_policy(db, "b", "ontologies")).data,
                {"enabled": []},
            )

    async def test_initial_seed_is_not_reapplied_even_before_first_admin_edit(self):
        async with self.sessions() as db:
            first = await repo.load_resource_policy(db, "a", "graphs")
        self.seed.graphs = WorkspaceGraphPolicyConfig(read_all=True)
        async with self.sessions() as db:
            second = await repo.load_resource_policy(db, "a", "graphs")
            self.assertEqual(first.data, second.data)

    async def test_wrong_organization_does_not_supply_seed(self):
        self.settings.organizations[0].slug = "other"
        async with self.sessions() as db:
            self.assertEqual(
                (await repo.load_resource_policy(db, "a", "ontologies")).data,
                {"enabled": []},
            )
            self.assertFalse((await repo.load_resource_policy(db, "a", "graphs")).data["read_all"])

    async def test_stale_admin_save_cannot_overwrite_newer_assignments(self):
        async with self.sessions() as db:
            saved = await repo.load_resource_policy(db, "a", "graphs")
            service = ResourceAccessService(repo.ResourcePolicyPostgres(db))
            await service.save(
                "a",
                "graphs",
                {"read": ["urn:changed"]},
                saved.revision,
                "admin",
            )
            with self.assertRaises(PolicyConflictError):
                await service.save("a", "graphs", {"read_all": True}, saved.revision, "admin")
            self.assertEqual(
                (await repo.load_resource_policy(db, "a", "graphs")).data["read"],
                ["urn:changed"],
            )

    async def test_protected_graphs_cannot_be_granted(self):
        async with self.sessions() as db:
            saved = await repo.load_resource_policy(db, "a", "graphs")
            service = ResourceAccessService(repo.ResourcePolicyPostgres(db))
            for data in [
                {"write": [SCHEMA_GRAPH]},
                {"read": [NEXUS_GRAPH]},
                {"read": ["*"]},
            ]:
                with self.assertRaises(ValueError):
                    await service.save("a", "graphs", data, saved.revision, "admin")

    async def test_graph_scope_and_cache_key_follow_saved_revocation(self):
        from naas_abi.apps.nexus.apps.api.app.services.graph.access_test import ALPHA
        from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.graph_iam import (
            graph_name,
        )
        from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.workspace_policy import (
            load_workspace_scope,
        )
        from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
        from naas_abi_core.engine.call_context import as_service_account

        self.seed.graphs = WorkspaceGraphPolicyConfig(read=[ALPHA], include_owned=False)
        nexus = NexusIam()
        scope = nexus.workspace("org", "a")
        nexus.grant("admin", "member", scope)
        with nexus.installed():
            # The workspace's access policy is no allow-list here: its view goes by the
            # saved assignments. IAM lets the admin read ALPHA (a platform policy).
            with as_service_account("engine"):
                policy = nexus.iam.create_policy(
                    "reads-alpha",
                    {
                        "version": "2026-10-13",
                        "statements": [
                            {
                                "effect": "Allow",
                                "actions": ["triple_store:Query"],
                                "resources": [graph_name(ALPHA)],
                            }
                        ],
                    },
                )
                nexus.iam.attach_policy(policy.id, nexus.principal("admin"))
            async with self.sessions() as db:
                before = await load_workspace_scope(db, SimpleNamespace(), "a", "admin")
                self.assertIn(ALPHA, before.readable)
                saved = await repo.load_resource_policy(db, "a", "graphs")
                await ResourceAccessService(repo.ResourcePolicyPostgres(db)).save(
                    "a", "graphs", {"include_owned": False}, saved.revision, "admin"
                )
                after = await load_workspace_scope(db, SimpleNamespace(), "a", "admin")
                # The graph about them stays (#2236): the workspace does not offer it.
                self.assertEqual(after.readable, {user_graph("admin")})
                self.assertNotEqual(before.cache_key, after.cache_key)
                self.assertEqual((await repo.effective_graph_policies(db))["org/a"].read, [])

    async def test_migration_is_idempotent(self):
        from pathlib import Path

        # Resolve from this module in the real checkout or staging overlay.
        migration = (
            Path(__file__).parents[3] / "migrations" / "0044_add_workspace_resource_policies.sql"
        )
        async with self.sessions() as db:
            for _ in range(2):
                await db.execute(text(migration.read_text()))
            await db.commit()

    async def test_ontology_editor_uses_portable_ids_and_retains_unavailable_assignments(
        self,
    ):
        from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary import (
            resource_access as http,
        )
        from naas_abi.apps.nexus.apps.api.app.services.workspaces.resource_access import (
            ResourcePolicy,
        )

        ontologies = SimpleNamespace(
            list_ontology_files=AsyncMock(
                return_value=[
                    SimpleNamespace(
                        path="/deployment/ontologies/modules/Public.ttl",
                        name="Public",
                        module_name="fixture",
                    ),
                ]
            )
        )

        # The caller may assign every file: this is about the ids.
        async def every(user, workspace, paths):
            return set(paths)

        patcher = patch.object(http, "assignable_paths", new=every)
        patcher.start()
        self.addCleanup(patcher.stop)
        catalog = await http.assignment_catalog(
            "ontologies", "a", ontologies, None, user_id="admin", held=set()
        )
        self.assertEqual(catalog[0]["id"], "fixture:public.ttl")
        payload = http.editor_payload(
            "ontologies",
            ResourcePolicy(
                {
                    "enabled": [
                        "/deployment/ontologies/modules/Public.ttl",
                        "missing.ttl",
                    ]
                },
                1,
            ),
            catalog,
        )
        self.assertEqual(payload["data"]["enabled"], ["fixture:public.ttl", "missing.ttl"])
        self.assertFalse(payload["catalog"][-1]["available"])
        # A relocated deployment still recognizes the saved qualified assignment.
        ontologies.list_ontology_files.return_value[0].path = "/other/ontologies/modules/Public.ttl"
        moved_catalog = await http.assignment_catalog(
            "ontologies", "a", ontologies, None, user_id="admin", held=set()
        )
        self.assertEqual(moved_catalog[0]["id"], "fixture:public.ttl")

    async def test_http_permissions_validation_persistence_and_conflicts(self):
        from naas_abi.apps.nexus.apps.api.app.services.graph.access_test import (
            ServiceIsolationTest,
        )

        ServiceIsolationTest.setUpClass()
        from naas_abi.apps.nexus.apps.api.app.services.graph.testing import (
            acting_as_header,
            knowledge_team,
        )
        from naas_abi.apps.nexus.apps.api.app.services.graph.testing import (
            client as client_of,
        )
        from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary import (
            resource_access as http,
        )

        app = FastAPI()
        app.include_router(http.router, prefix="/api/workspaces")

        async def get_db():
            async with self.sessions() as db:
                yield db

        class Store:
            def query(self, _query):
                return []

            def list_graphs(self):
                return []

        app.dependency_overrides[http.get_db] = get_db
        app.dependency_overrides[http.get_graph_service] = lambda: SimpleNamespace(
            _get_catalog_store=Store
        )
        app.dependency_overrides[http.get_ontology_service] = lambda: SimpleNamespace()
        acting_as_header(app)
        async with self.sessions() as db:
            db.add(
                WorkspaceModel(
                    id="ws-1", name="W", slug="ws-1", owner_id="admin", organization_id="org"
                )
            )
            await db.commit()
        rows = [
            {
                "id": "urn:public",
                "name": "Public",
                "available": True,
                "description": "Public",
            }
        ]
        with (
            knowledge_team(),
            patch.object(http, "assignment_catalog", AsyncMock(return_value=rows)) as catalog,
        ):
            uri = "/api/workspaces/ws-1/resource-access/graphs"
            async with client_of(app, "admin") as admin:
                first = await admin.get(uri)
                self.assertEqual(first.status_code, 200, first.text)
                body = {
                    "revision": first.json()["revision"],
                    "policy": {"read": [], "include_owned": False},
                }
                # A workspace's graphs are given by its offer: one whose access policy is
                # no allow-list yet is refused, and nothing is stored.
                response = await admin.put(uri, json=body)
                self.assertEqual(response.status_code, 409, response.text)
                self.assertIn("allow-list", response.json()["detail"])
                self.assertEqual((await admin.get(uri)).json(), first.json())
                body["policy"] = {"read": ["urn:not-in-catalog"]}
                self.assertEqual((await admin.put(uri, json=body)).status_code, 422)
            calls = catalog.await_count
            # Reading the assignments is as much the administrators' as saving them.
            for user in ("member", "viewer", "stranger", "admin2"):
                async with client_of(app, user) as other:
                    self.assertEqual((await other.get(uri)).status_code, 403, user)
                    self.assertEqual((await other.put(uri, json=body)).status_code, 403, user)
            self.assertEqual(catalog.await_count, calls)

    async def test_an_ontology_is_assigned_only_by_whoever_may_assign_it_there(self):
        """A workspace's admin is offered the ontologies they may assign
        (``AssignOntology`` in its organization) plus those it holds, and saving
        another is refused; an organization's admins and the platform admin assign
        any."""
        from naas_abi.apps.nexus.apps.api.app.services.graph.testing import (
            acting_as_header,
            knowledge_team,
        )
        from naas_abi.apps.nexus.apps.api.app.services.graph.testing import (
            client as client_of,
        )
        from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary import (
            resource_access as http,
        )
        from naas_abi_core.services.iam.names import encode_segment

        bfo, agent = "/o/ontologies/modules/BFO.ttl", "/o/ontologies/modules/Agent.ttl"
        files = [
            SimpleNamespace(path=bfo, name="BFO core", module_name="core"),
            SimpleNamespace(path=agent, name="Agent", module_name="core"),
        ]
        app = FastAPI()
        app.include_router(http.router, prefix="/api/workspaces")

        async def get_db():
            async with self.sessions() as db:
                yield db

        app.dependency_overrides[http.get_db] = get_db
        app.dependency_overrides[http.get_ontology_service] = lambda: SimpleNamespace(
            list_ontology_files=AsyncMock(return_value=files)
        )
        app.dependency_overrides[http.get_graph_service] = lambda: SimpleNamespace()
        acting_as_header(app)
        async with self.sessions() as db:
            db.add(
                WorkspaceModel(
                    id="ws-1", name="W", slug="ws-1", owner_id="admin", organization_id="org"
                )
            )
            await db.commit()
        uri = "/api/workspaces/ws-1/resource-access/ontologies"

        async def offered(user: str) -> list[str]:
            async with client_of(app, user) as http_client:
                response = await http_client.get(uri)
            self.assertEqual(response.status_code, 200, response.text)
            return [item["name"] for item in response.json()["catalog"]]

        async def save(user: str, enabled: list[str]) -> Any:
            async with client_of(app, user) as http_client:
                current = (await http_client.get(uri)).json()
                return await http_client.put(
                    uri, json={"revision": current["revision"], "policy": {"enabled": enabled}}
                )

        with knowledge_team() as nexus:
            org = nexus.org("org-1")
            nexus.grant("orgadmin", "admin", org)
            # The workspace's admin assigns nothing by their role there.
            self.assertEqual(await offered("admin"), [])
            refused = await save("admin", ["core:bfo.ttl"])
            self.assertEqual(refused.status_code, 403, refused.text)
            self.assertIn("core:bfo.ttl", refused.json()["detail"])
            self.assertIn("AssignOntology", refused.json()["detail"])
            # A policy at the workspace cannot grant it: it names the workspace's level.
            nexus.allow(
                "admin",
                ["nexus:AssignOntology"],
                ["${scope}/nexus:ontology/*"],
                nexus.workspace("org-1", "ws-1"),
            )
            self.assertEqual(await offered("admin"), [])
            # One at the organization does, for what it names.
            nexus.allow(
                "admin",
                ["nexus:AssignOntology"],
                [f"${{scope}}/nexus:ontology/{encode_segment(bfo)}"],
                org,
            )
            self.assertEqual(await offered("admin"), ["BFO core"])
            saved = await save("admin", ["core:bfo.ttl"])
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(
                (await save("admin", ["core:bfo.ttl", "core:agent.ttl"])).status_code, 403
            )
            # An organization's admins and the platform admin assign any.
            self.assertEqual(await offered("orgadmin"), ["BFO core", "Agent"])
            self.assertEqual(await offered("root"), ["BFO core", "Agent"])
            agent_saved = await save("orgadmin", ["core:bfo.ttl", "core:agent.ttl"])
            self.assertEqual(agent_saved.status_code, 200, agent_saved.text)
            # What the workspace holds stays offered to its admin, to keep or remove.
            self.assertEqual(await offered("admin"), ["BFO core", "Agent"])
            self.assertEqual((await save("admin", ["core:bfo.ttl"])).status_code, 200)

            # Every file, the ones added later too (#2016): for whoever may assign each.
            async def save_every(user: str, every: bool, enabled: list[str]) -> Any:
                async with client_of(app, user) as http_client:
                    current = (await http_client.get(uri)).json()
                    return await http_client.put(
                        uri,
                        json={
                            "revision": current["revision"],
                            "policy": {"enabled": enabled, "every": every},
                        },
                    )

            refused = await save_every("admin", True, ["core:bfo.ttl"])
            self.assertEqual(refused.status_code, 403, refused.text)
            self.assertIn("every ontology file", refused.json()["detail"])
            every = await save_every("orgadmin", True, ["core:bfo.ttl"])
            self.assertEqual(every.status_code, 200, every.text)
            self.assertTrue(every.json()["data"]["every"])
            self.assertEqual(
                sorted(every.json()["data"]["enabled"]), ["core:agent.ttl", "core:bfo.ttl"]
            )
            named = await save_every("orgadmin", False, ["core:bfo.ttl"])
            self.assertEqual(named.status_code, 200, named.text)
            self.assertEqual(named.json()["data"], {"enabled": ["core:bfo.ttl"], "every": False})
            # Every file off, nothing taken back: no file named (naming each may not fit).
            await save_every("orgadmin", True, ["core:bfo.ttl"])
            off = await save_every("orgadmin", False, ["core:agent.ttl", "core:bfo.ttl"])
            self.assertEqual(off.status_code, 200, off.text)
            self.assertEqual(off.json()["data"], {"enabled": [], "every": False})

            # An ontology created in a workspace (#1718) is written by its IRI, beside every
            # file too, not by the id the editor lists it under.
            deals = "http://ontology.naas.ai/Deals"
            files.append(
                SimpleNamespace(
                    path=deals, name="Deals", module_name="Workspace", source="workspace"
                )
            )
            given = await save_every("orgadmin", False, ["core:bfo.ttl", "workspace:deals"])
            self.assertEqual(given.status_code, 200, given.text)
            self.assertIn("workspace:deals", given.json()["data"]["enabled"])

            async def refs() -> list[str]:
                current = await http._offered("ws-1", "ontologies")
                if current is None:
                    async with self.sessions() as db:
                        current = await repo.load_resource_policy(db, "ws-1", "ontologies")
                return sorted(current.data["enabled"])

            self.assertEqual(await refs(), ["core:bfo.ttl", deals])
            every_on = await save_every("orgadmin", True, ["core:bfo.ttl", "workspace:deals"])
            self.assertEqual(every_on.status_code, 200, every_on.text)
            self.assertEqual(await refs(), ["*", deals])

    async def test_the_offer_editor_lists_every_file_and_those_the_caller_may_assign(self):
        """The policy page's Configuration reads the same catalog as Settings ›
        Ontologies: every file of the deployment by its portable id, and the ones the
        caller may assign (``AssignOntology`` in the workspace's organization)."""
        from naas_abi.apps.nexus.apps.api.app.services.graph.testing import knowledge_team
        from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary import (
            resource_access as http,
        )

        files = [
            SimpleNamespace(
                path="/o/ontologies/modules/BFO.ttl", name="BFO core", module_name="core"
            ),
            SimpleNamespace(
                path="/o/ontologies/modules/Agent.ttl", name="Agent", module_name="core"
            ),
        ]
        listing = http.offer_ontology_catalog(
            lambda: SimpleNamespace(list_ontology_files=AsyncMock(return_value=files))
        )
        async with self.sessions() as db:
            db.add(
                WorkspaceModel(
                    id="ws-1", name="W", slug="ws-1", owner_id="admin", organization_id="org"
                )
            )
            await db.commit()
        with knowledge_team() as nexus:
            nexus.grant("orgadmin", "admin", nexus.org("org-1"))
            entries, assignable = await listing(SimpleNamespace(id="orgadmin"), "ws-1")
            self.assertEqual([e["id"] for e in entries], ["core:bfo.ttl", "core:agent.ttl"])
            self.assertEqual([e["name"] for e in entries], ["BFO core", "Agent"])
            self.assertEqual(assignable, {"core:bfo.ttl", "core:agent.ttl"})
            # The workspace's admin assigns nothing by their role there.
            self.assertEqual((await listing("admin", "ws-1"))[1], set())

    async def test_a_view_answers_what_the_first_read_would_store_and_stores_nothing(self):
        from naas_abi.apps.nexus.apps.api.app.services.view_as.active import use_view
        from naas_abi.apps.nexus.apps.api.app.services.view_as.testing import a_view

        for kind in ("graphs", "ontologies"):
            async with self.sessions() as db:
                with use_view(a_view()):
                    seen = await repo.load_resource_policy(db, "a", kind)
                rows = (
                    await db.execute(text("SELECT count(*) FROM workspace_resource_policies"))
                ).scalar()
                self.assertEqual(rows, 0)  # a page load in a view stores nothing
            async with self.sessions() as db:
                own = await repo.load_resource_policy(db, "a", kind)  # the person's: stores it
            self.assertEqual(
                (seen.data, seen.revision, seen.updated_by),
                (own.data, own.revision, own.updated_by),
            )
            async with self.sessions() as db:
                await db.execute(text("DELETE FROM workspace_resource_policies"))
                await db.commit()

    async def test_a_view_refuses_an_invalid_seed_as_the_first_read_does(self):
        from naas_abi.apps.nexus.apps.api.app.services.view_as.active import use_view
        from naas_abi.apps.nexus.apps.api.app.services.view_as.testing import a_view

        self.seed.ontologies = [1]
        async with self.sessions() as db:
            with self.assertRaises(Exception) as outside:
                await repo.load_resource_policy(db, "a", "ontologies")
        async with self.sessions() as db:
            with use_view(a_view()), self.assertRaises(type(outside.exception)):
                await repo.load_resource_policy(db, "a", "ontologies")
