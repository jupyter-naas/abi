"""Workflow recipes on agent profiles, through the routes: the work service checks
each recipe on the ``agent_session`` profiles as the caller reads them, with Nexus's
own offer check (``WorkspaceOfferCheck``).

``ws-1`` is made as Nexus makes it (``grouped_iam``): "<W> access" offers every
feature and every model. The engine maps the agent provider ``claude`` to the
built-in profile ``fake`` (``services.work.profiles``); a second built-in profile,
``other``, runs the same program. ``ada`` (an admin) and ``mia`` (a member) may use
agent sessions.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.offer_check import (
    FEATURE,
    WorkspaceOfferCheck,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    FAKE_MODEL,
    FAKE_PROGRAM,
    FAKE_SPEC,
    OTHER_MODEL,
    Served,
    build_service,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer, with_offer
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__FastAPI as routes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__FastAPI_runs_test import (  # noqa: E501
    build_app,
)
from naas_abi.apps.nexus.apps.api.app.services.work.testing import (
    PREFIX,
    TEST_LEASE_SECONDS,
    Grouped,
    activity,
    document_root,
    grouped_iam,
    wait_for,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.engine_configuration.EngineConfiguration_WorkService import (
    WorkServiceConfiguration,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.agent_session.adapters.secondary.ProfileStoreDocumentAdapter import (
    ProfileStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog, ProfileService
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.store.change_events import OutboxChangeEvents
from naas_abi_core.services.work.store.documents import NAMESPACE, WorkStore
from naas_abi_core.services.work.WorkService import WorkService

PROFILES = {"claude": "fake"}
OTHER = "other"


@dataclass
class World:
    grouped: Grouped
    work: WorkService
    served: Served

    def client(self, name: str) -> Any:
        return self.served.client(name)

    def change_access(self, change: Any) -> None:
        """Writes "<W> access" as ``change`` gives it from the stored document."""
        iam = self.grouped.nexus.iam
        with as_service_account("api"):
            access = iam.get_policy(self.grouped.access_policy_id)
            iam.update_policy(
                access.id, expected_revision=access.revision, document=change(access.document)
            )
        authz.AUTHZ.forget_offers()

    def offer_models(self, *models: str) -> None:
        everything = list(KNOWN_FEATURE_KEYS)
        self.change_access(
            lambda document: with_offer(
                document,
                Offer.of(features=everything, models=list(models), default_model=models[0]),
            )
        )

    def standard(self, who: str = "ada") -> dict[str, Any]:
        found = self.client(who).get(f"{PREFIX}/workspaces/ws-1/workflows")
        assert found.status_code == 200, found.text
        return next(w for w in found.json()["items"] if w["default"])

    def copy_of_standard(self) -> dict[str, Any]:
        standard = self.standard()
        copied = self.client("ada").post(
            f"{PREFIX}/workspaces/ws-1/workflows", json={"copy_of": standard["id"]}
        )
        assert copied.status_code == 201, copied.text
        return copied.json()

    def save(self, workflow: dict[str, Any], definition: dict[str, Any], who: str = "ada") -> Any:
        return self.client(who).put(
            f"{PREFIX}/workspaces/ws-1/workflows/{workflow['id']}",
            json={"definition": definition, "version": workflow["version"]},
        )


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    """Nexus's loop, in a thread of its own: the offer check reads the offers there."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(5)
    loop.close()


def _profiles(builtin: str = "fake") -> ProfileCatalog:
    return ProfileCatalog(
        programs=[FAKE_PROGRAM],
        builtins=[(builtin, FAKE_SPEC), (OTHER, replace(FAKE_SPEC, name="Other"))],
        store=ProfileStoreDocumentAdapter(),
    )


def _served_work(
    grouped: Grouped, root: Any, tmp_path: Any, agent: Any, profiles: dict[str, str]
) -> WorkService:
    """The core work service, serving, its recipes checked on ``agent``'s profiles."""
    store = WorkStore(root.for_namespace(NAMESPACE), OutboxChangeEvents())
    objects = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path / "objects")))
    service = WorkService(None, InMemoryHistory(), profiles=profiles)
    host = WorkHost(
        store,
        objects,
        sessions=service.agent_sessions(agent),
        recipes=service.recipe_binding(agent),
        lease_seconds=TEST_LEASE_SECONDS,
    )
    service._host = host
    service.set_services(IEngine.Services(iam=grouped.nexus.iam))
    host.start()
    wait_for(lambda: host.serving, what="the work lease")
    return service


@contextmanager
def _world(tmp_path: Any, loop: Any, profiles: dict[str, str], builtin: str) -> Iterator[World]:
    """ws-1 served, the engine's map ``profiles``, Claude Code's built-in profile ``builtin``."""
    with grouped_iam() as grouped, document_root(tmp_path) as root, activity():
        nexus = grouped.nexus
        ws = workspace_container("org-1", "ws-1")
        for person in ("ada", "mia"):
            nexus.give_features(nexus.principal(person), [FEATURE], ws)
        # ada may not start the profile ``other``.
        name = ProfileService.name(ws, OTHER).replace(ws, "${scope}", 1)
        nexus.deny("ada", ["agent_session:UseProfile"], [name], ws)
        agent = build_service(
            tmp_path, nexus, root, offers=WorkspaceOfferCheck(loop), profiles=_profiles(builtin)
        )
        work = _served_work(grouped, root, tmp_path, agent, profiles)
        app = build_app(nexus, work, agent)
        app.dependency_overrides[routes.get_profile_names] = lambda: work.recipe_binding(None).names
        try:
            with Served(app) as served:
                yield World(grouped, work, served)
        finally:
            work.host.stop()
            authz.AUTHZ.forget_offers()


@pytest.fixture
def world(tmp_path, loop) -> Iterator[World]:
    with _world(tmp_path, loop, PROFILES, "fake") as world:
        yield world


@pytest.fixture
def default_world(tmp_path, loop) -> Iterator[World]:
    """No ``services.work.profiles`` configured: Claude Code's built-in profile ``claude-code``."""
    with _world(tmp_path, loop, WorkServiceConfiguration().profiles, "claude-code") as world:
        yield world


def _agent(definition: dict[str, Any], agent_id: str) -> dict[str, Any]:
    return next(a for c in definition["columns"] for a in c["agents"] if a["id"] == agent_id)


def _with_lint(definition: dict[str, Any], recipe: dict[str, Any]) -> dict[str, Any]:
    """A Lint column after Review, its agent on ``recipe``, joined by edges both ways."""
    columns = list(definition["columns"])
    at = next(i for i, c in enumerate(columns) if c["id"] == "review") + 1
    lint = {
        "id": "lint",
        "label": "Lint",
        "agents": [
            {
                "id": "lint",
                "label": "Lint",
                "role": "reviews",
                "start": "on_entry",
                "recipe": recipe,
            }
        ],
    }
    columns.insert(at, lint)
    edges = [
        *definition["edges"],
        {"from": "review", "to": "lint"},
        {"from": "lint", "to": "security"},
    ]
    edges.append({"from": "lint", "to": "in_progress", "note": True})
    return {**definition, "columns": columns, "edges": edges}


def test_standard_s_seeded_recipes_name_the_engine_s_profile_for_claude_code(world):
    definition = world.standard()["definition"]
    providers = {a["recipe"]["provider"] for c in definition["columns"] for a in c["agents"]}
    assert providers == {"fake"}
    assert _agent(definition, "review")["recipe"]["effort"] == "high"


def test_with_no_map_standard_starts_the_built_in_profile_and_an_admin_saves_a_copy(
    default_world,
):
    definition = default_world.standard()["definition"]
    providers = {a["recipe"]["provider"] for c in definition["columns"] for a in c["agents"]}
    assert providers == {"claude-code"}
    copy = default_world.copy_of_standard()
    saved = default_world.save(copy, {**copy["definition"], "send_back_limit": 4})
    assert saved.status_code == 200, saved.text
    # A recipe on the provider ``claude``, as Standard was seeded before: the same profile.
    legacy = _with_lint(saved.json()["definition"], {"provider": "claude", "effort": "high"})
    kept = default_world.save(saved.json(), legacy)
    assert kept.status_code == 200, kept.text
    options = default_world.client("ada").get(f"{PREFIX}/workspaces/ws-1/workflow-options")
    assert [p["id"] for p in options.json()["profiles"]] == ["claude-code"]
    assert options.json()["providers"] == {"claude": "claude-code"}


def test_the_options_give_the_limits_and_the_profiles_the_caller_may_use(world):
    options = world.client("ada").get(f"{PREFIX}/workspaces/ws-1/workflow-options")
    assert options.status_code == 200, options.text
    body = options.json()
    assert body["limits"] == {"columns": 15, "agents_per_column": 4}
    assert body["providers"] == PROFILES
    # ``other`` is refused to ada; the engine maps claude to ``fake``: Claude's efforts.
    assert [p["id"] for p in body["profiles"]] == ["fake"]
    assert body["profiles"][0]["models"] == [FAKE_MODEL]
    assert "high" in body["profiles"][0]["efforts"]
    mia = world.client("mia").get(f"{PREFIX}/workspaces/ws-1/workflow-options").json()
    assert [p["id"] for p in mia["profiles"]] == ["fake", OTHER]
    # A caller who may not use agent sessions there gets the limits, and no profile.
    vera = world.client("vera").get(f"{PREFIX}/workspaces/ws-1/workflow-options")
    assert vera.status_code == 200, vera.text
    assert vera.json()["profiles"] == []
    # Another workspace's options are not the caller's to read.
    assert world.client("ada").get(f"{PREFIX}/workspaces/ws-2/workflow-options").status_code == 404


def test_an_admin_copies_standard_adds_an_agent_on_a_profile_and_an_offered_model(world):
    copy = world.copy_of_standard()
    definition = _with_lint(
        copy["definition"], {"provider": "fake", "model": FAKE_MODEL, "effort": "high"}
    )
    saved = world.save(copy, definition)
    assert saved.status_code == 200, saved.text
    lint = _agent(saved.json()["definition"], "lint")
    assert lint["recipe"] == {
        "provider": "fake",
        "model": FAKE_MODEL,
        "effort": "high",
        "prompt": "",
    }


def test_a_model_the_workspace_does_not_offer_is_refused_and_names_the_agent(world):
    world.offer_models(OTHER_MODEL)
    options = world.client("ada").get(f"{PREFIX}/workspaces/ws-1/workflow-options").json()
    assert options["profiles"][0]["models"] == []
    copy = world.copy_of_standard()
    refused = world.save(
        copy, _with_lint(copy["definition"], {"provider": "fake", "model": FAKE_MODEL})
    )
    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "INVALID" and detail["element"] == "agent:lint"
    assert FAKE_MODEL in detail["message"]
    assert "ask the workspace's administrators" in detail["message"]
    # The profile's own model, not chosen: the save goes; a run's start checks the offer.
    kept = world.save(copy, _with_lint(copy["definition"], {"provider": "fake"}))
    assert kept.status_code == 200, kept.text


def test_a_profile_the_caller_may_not_use_is_refused_and_names_the_agent(world):
    copy = world.copy_of_standard()
    refused = world.save(copy, _with_lint(copy["definition"], {"provider": OTHER}))
    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert detail["element"] == "agent:lint"
    assert "may not use the agent profile Other" in detail["message"]
    missing = world.save(copy, _with_lint(copy["definition"], {"provider": "gone"}))
    assert missing.status_code == 422 and missing.json()["detail"]["element"] == "agent:lint"


def test_a_sixteenth_column_is_refused_and_names_it(world):
    copy = world.copy_of_standard()
    definition = copy["definition"]
    extra = [{"id": f"extra_{i}", "label": f"Extra {i}", "agents": []} for i in range(8)]
    columns = [*definition["columns"][:-1], *extra, definition["columns"][-1]]
    refused = world.save(copy, {**definition, "columns": columns})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["element"] == f"column:{columns[15]['id']}"


def test_a_save_over_a_newer_save_is_a_conflict_with_the_stored_version(world):
    copy = world.copy_of_standard()
    first = world.save(copy, {**copy["definition"], "send_back_limit": 4})
    assert first.status_code == 200, first.text
    late = world.save(copy, {**copy["definition"], "send_back_limit": 6})
    assert late.status_code == 409, late.text
    assert late.json()["detail"]["version"] == first.json()["version"]


def test_a_member_reads_workflows_and_may_not_change_them(world):
    standard = world.standard("mia")
    assert "UpdateWorkflow" not in standard["allowed"]
    refused = world.save(standard, {**standard["definition"], "send_back_limit": 4}, who="mia")
    assert refused.status_code == 403, refused.text
