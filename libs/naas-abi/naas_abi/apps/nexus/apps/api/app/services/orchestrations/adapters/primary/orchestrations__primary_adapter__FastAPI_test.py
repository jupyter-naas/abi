"""Orchestrations in a workspace: each one by module scope, every run's status to its
runners, its runs whole to its readers and to whoever started them."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (  # noqa: E501
    User,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import ModuleScope
from naas_abi.apps.nexus.apps.api.app.services.orchestrations.adapters.primary import router
from naas_abi.apps.nexus.apps.api.app.services.orchestrations.factory import (
    get_orchestrations_service,
)
from naas_abi.apps.nexus.apps.api.app.services.orchestrations.service import (
    OrchestrationsService,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.in_memory_jobs import (
    InMemoryJobCatalog,
    InMemoryJobControl,
    InMemoryJobQueue,
    InMemoryJobRunStore,
    InMemoryStepStore,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.in_memory_resources import (  # noqa: E501
    InMemoryAuditLog,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import JobRun, RunTrigger
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs_service import JobsAdminService
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.tests import fixtures
from naas_abi.apps.nexus.apps.api.app.services.workflows.adapters.secondary.in_memory import (
    InMemoryRunOwners,
)
from naas_abi.apps.nexus.apps.api.app.services.workflows.port import RunOwner

NOW = datetime(2026, 10, 2, 13, 0, 0, tzinfo=UTC)
WS = "/api/workspaces/ws-1/orchestrations"
NIGHTLY = ModuleScope("job", "acme.jobs", "nightly")
INGEST = ModuleScope("workflow", "acme.flows", "ingest")
MAP_ITEM = ModuleScope("workflow", "acme.flows", "map_item")


class World:
    def __init__(self, nexus_iam) -> None:
        self.iam = nexus_iam
        self.scope = nexus_iam.workspace("org-1", "ws-1")
        nexus_iam.workspace("org-1", "ws-2")
        for user in ("admin", "member", "other"):
            nexus_iam.grant(user, "admin" if user == "admin" else "member", self.scope)
        self.control = InMemoryJobControl()
        self.runs = InMemoryJobRunStore(fixtures.job_runs() + fixtures.workflow_runs())
        self.owners = InMemoryRunOwners()
        self.service = OrchestrationsService(
            JobsAdminService(
                catalogs=[
                    InMemoryJobCatalog(fixtures.job_definitions() + fixtures.workflow_definitions())
                ],
                runs=self.runs,
                control=self.control,
                queue=InMemoryJobQueue(),
                audit=InMemoryAuditLog(),
                project="zen",
                clock=lambda: NOW,
                steps=InMemoryStepStore(fixtures.workflow_steps()),
            ),
            self.owners,
            clock=lambda: NOW,
        )

    def client(self, user_id: str) -> TestClient:
        app = FastAPI()
        app.include_router(router, prefix="/api/workspaces/{workspace_id}/orchestrations")
        app.dependency_overrides[get_orchestrations_service] = lambda: self.service
        app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
            id=user_id, email=f"{user_id}@example.com", name=user_id
        )
        return TestClient(app)

    def reads_every_run(self, user: str, scope: ModuleScope = NIGHTLY) -> None:
        action = {"job": "ReadJobRuns", "workflow": "ReadAllWorkflowRuns"}[scope.type]
        self.iam.allow(
            user,
            [f"module:{action}"],
            [f"${{scope}}/module:{scope.type}/{scope.module}/{scope.name}"],
            self.scope,
        )

    def host_records(self, run_id: str, job: str = "nightly") -> None:
        self.runs.runs.insert(
            0,
            JobRun(
                "acme.jobs",
                job,
                run_id,
                "RUNNING",
                trigger=RunTrigger("manual"),
                fired_at=NOW.isoformat(),
                started_at=NOW.isoformat(),
                payload={"mine": True},
                logs=("started",),
            ),
        )


@pytest.fixture
def world(nexus_iam) -> World:
    return World(nexus_iam)


def _listed(client: TestClient) -> dict[str, dict]:
    response = client.get(WS)
    assert response.status_code == 200, response.text
    return {j["key"]: j for j in response.json()["jobs"]}


@pytest.mark.parametrize("user", ["admin", "member"])
def test_nothing_is_there_without_a_grant(world, user) -> None:
    client = world.client(user)
    assert _listed(client) == {}
    assert client.get(f"{WS}/runs").json() == {"runs": [], "next": None}
    assert client.get(f"{WS}/runs/acme.jobs/nightly:3").status_code == 404
    assert client.post(f"{WS}/acme.jobs/nightly/trigger", json={}).status_code == 403
    assert world.control.triggered == []


def test_a_stranger_is_refused_the_workspace(world) -> None:
    world.iam.user("stranger")
    assert world.client("stranger").get(WS).status_code == 403


def test_a_runner_sees_every_run_s_status_not_what_it_carried(world) -> None:
    world.iam.allow_scope("member", NIGHTLY, world.scope)
    client = world.client("member")

    listed = _listed(client)
    assert set(listed) == {"acme.jobs/nightly"}
    nightly = listed["acme.jobs/nightly"]
    assert (nightly["type"], nightly["can_run"], nightly["can_read_runs"]) == ("job", True, False)
    # The failed run is there, as failed, without its error.
    assert [r["status"] for r in nightly["recent"]] == ["SUCCEEDED", "FAILED"]
    assert all(r["error"] == "" and r["trace_id"] == "" for r in nightly["recent"])

    feed = client.get(f"{WS}/runs").json()["runs"]
    assert [r["run_id"] for r in feed] == ["nightly:3", "nightly:2"]
    assert feed[1]["status"] == "FAILED" and feed[1]["error"] == ""

    detail = client.get(f"{WS}/runs/acme.jobs/nightly:3").json()
    assert detail["restricted"] is True
    assert detail["status"] == "SUCCEEDED"
    assert (detail["payload"], detail["result"], detail["logs"]) == (None, None, [])
    # Not in another workspace (not theirs), nor another job's run.
    assert (
        world.client("member")
        .get("/api/workspaces/ws-2/orchestrations/runs/acme.jobs/nightly:3")
        .status_code
        == 403
    )
    assert client.get(f"{WS}/runs/acme.jobs/sync:9").status_code == 404


def test_reading_every_run_shows_them_whole_and_lists_the_job_without_running_it(world) -> None:
    world.reads_every_run("member")
    client = world.client("member")

    nightly = _listed(client)["acme.jobs/nightly"]
    assert (nightly["can_run"], nightly["can_read_runs"]) == (False, True)
    assert nightly["recent"][1]["error"] == "RuntimeError: upstream 503"
    detail = client.get(f"{WS}/runs/acme.jobs/nightly:2").json()
    assert "restricted" not in detail
    assert detail["logs"] == ["starting", "upstream 503"]
    # Reading is not starting.
    assert client.post(f"{WS}/acme.jobs/nightly/trigger", json={}).status_code == 403


def test_a_start_is_the_starter_s_to_read_whole_and_to_cancel(world) -> None:
    for user in ("member", "other"):
        world.iam.allow_scope(user, NIGHTLY, world.scope)
    started = world.client("member").post(
        f"{WS}/acme.jobs/nightly/trigger", json={"payload": {"x": 1}}
    )
    assert started.status_code == 202, started.text
    run_id = started.json()["run_id"]
    assert started.json()["key"] == f"acme.jobs/{run_id}"
    assert world.control.triggered == [("acme.jobs", "nightly", {"x": 1})]
    world.host_records(run_id)

    mine = world.client("member").get(f"{WS}/runs/acme.jobs/{run_id}").json()
    assert "restricted" not in mine and mine["payload"] == {"mine": True}
    theirs = world.client("other").get(f"{WS}/runs/acme.jobs/{run_id}").json()
    assert theirs["restricted"] is True

    assert world.client("other").post(f"{WS}/runs/acme.jobs/{run_id}/cancel").status_code == 403
    assert world.client("member").post(f"{WS}/runs/acme.jobs/{run_id}/cancel").status_code == 202
    assert world.control.cancelled == [("acme.jobs", "nightly", run_id)]


def test_a_reader_of_every_run_who_may_run_it_cancels_anyone_s(world) -> None:
    world.iam.allow_scope("other", NIGHTLY, world.scope)
    world.iam.allow_scope("member", NIGHTLY, world.scope)
    world.reads_every_run("member")
    run_id = world.client("other").post(f"{WS}/acme.jobs/nightly/trigger", json={}).json()["run_id"]
    world.host_records(run_id)
    assert world.client("member").post(f"{WS}/runs/acme.jobs/{run_id}/cancel").status_code == 202


def test_a_workflow_is_listed_by_its_own_scope(world) -> None:
    world.iam.allow_scope("member", INGEST, world.scope)
    listed = _listed(world.client("member"))
    assert set(listed) == {"acme.flows/ingest"}
    assert listed["acme.flows/ingest"]["type"] == "workflow"
    assert listed["acme.flows/ingest"]["kind"] == "workflow"


def test_failures_count_the_caller_s_orchestrations_alone(world) -> None:
    world.iam.allow_scope("member", NIGHTLY, world.scope)
    found = world.client("member").get(f"{WS}/failures", params={"since": "2026-09-30T00:00:00Z"})
    body = found.json()
    assert [r["run_id"] for r in body["runs"]] == ["nightly:2"]
    assert body["count"] == 1
    # report:1 timed out too, but is not the member's.
    assert world.client("admin").get(f"{WS}/failures").json()["count"] == 0


def test_the_feed_is_narrowed_by_module_and_job(world) -> None:
    world.reads_every_run("member")
    client = world.client("member")
    assert client.get(f"{WS}/runs", params={"module": "acme.other"}).json()["runs"] == []
    runs = client.get(f"{WS}/runs", params={"module": "acme.jobs", "job": "nightly"}).json()["runs"]
    assert {r["job"] for r in runs} == {"nightly"}


def test_settings_lists_every_orchestration_to_the_admins_alone(world) -> None:
    found = world.client("admin").get(f"{WS}/settings")
    assert found.status_code == 200, found.text
    rows = {(o["module_id"], o["name"]): o for o in found.json()["orchestrations"]}
    # Offered or not, granted or not: the page says which are enabled.
    assert rows[("acme.jobs", "nightly")]["type"] == "job"
    assert rows[("acme.jobs", "nightly")]["triggers"] == ["cron"]
    assert rows[("acme.flows", "ingest")]["type"] == "workflow"
    assert world.client("member").get(f"{WS}/settings").status_code == 403


def test_a_platform_admin_alone_pauses_a_schedule_from_a_workspace(world, monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.orchestrations.adapters.primary import (
        orchestrations__primary_adapter__FastAPI as routes,
    )
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.in_memory_jobs import (  # noqa: E501
        InMemoryJobPauses,
    )

    pauses = InMemoryJobPauses()
    world.service._jobs._pauses = pauses
    world.service._jobs._overview_ttl = 0
    world.iam.allow_scope("member", NIGHTLY, world.scope)
    admins = {"root"}

    async def is_platform_admin(user_id: str) -> bool:
        return user_id in admins

    monkeypatch.setattr(routes, "is_platform_admin", is_platform_admin)
    member = world.client("member")
    assert _listed(member)["acme.jobs/nightly"]["can_pause"] is False
    assert member.post(f"{WS}/acme.jobs/nightly/pause", json={"paused": True}).status_code == 403

    admins.add("member")
    assert _listed(member)["acme.jobs/nightly"]["can_pause"] is True
    assert member.post(f"{WS}/acme.jobs/nightly/pause", json={"paused": True}).status_code == 200
    assert pauses.paused_jobs == {"acme.jobs": {"nightly"}}
    assert _listed(member)["acme.jobs/nightly"]["paused"] is True


def test_runs_and_pauses_are_the_activity_of_who_sees_the_orchestration(
    world, monkeypatch, workspace_activity
) -> None:
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.services.orchestrations.adapters.primary import (
        orchestrations__primary_adapter__FastAPI as routes,
    )
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.in_memory_jobs import (  # noqa: E501
        InMemoryJobPauses,
    )
    from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.adapters.secondary.iam_read_access import (  # noqa: E501
        IamReadAccess,
    )

    world.service._jobs._pauses = InMemoryJobPauses()
    world.iam.allow_scope("member", NIGHTLY, world.scope)

    async def is_platform_admin(user_id: str) -> bool:
        return user_id == "member"

    monkeypatch.setattr(routes, "is_platform_admin", is_platform_admin)
    monkeypatch.setattr(routes, "get_orchestrations_service", lambda: world.service)
    member = world.client("member")
    assert member.post(f"{WS}/acme.jobs/nightly/trigger", json={}).status_code == 202
    assert member.post(f"{WS}/acme.jobs/nightly/pause", json={"paused": True}).status_code == 200
    assert member.post(f"{WS}/acme.jobs/nightly/pause", json={"paused": False}).status_code == 200
    assert world.client("other").post(f"{WS}/acme.jobs/nightly/trigger").status_code == 403

    assert [
        (e.workspace_id, e.action, e.resource_type, e.resource_id, e.summary)
        for e in workspace_activity.entries
    ] == [
        ("ws-1", "run", "orchestration", "acme.jobs/nightly", "Started a run"),
        ("ws-1", "paused", "orchestration", "acme.jobs/nightly", "Paused its schedules"),
        ("ws-1", "resumed", "orchestration", "acme.jobs/nightly", "Resumed its schedules"),
    ]
    # Read by who sees the orchestration in the workspace, as its page lists it.
    ids = {"acme.jobs/nightly", "acme.jobs/unknown"}

    def readable(user: str) -> set[str]:
        caller = User.model_construct(id=user, email=f"{user}@example.com", name=user)
        return asyncio.run(IamReadAccess().readable(caller, "ws-1", "orchestration", ids))

    assert readable("member") == {"acme.jobs/nightly"}
    assert readable("other") == set()


def _started_from(world: World, run_id: str, workspace: str, user: str = "other") -> None:
    """Record ``run_id`` (a run of the fixtures) as ``user``'s start from ``workspace``."""
    run = next(r for r in world.runs.runs if r.run_id == run_id)
    fired = datetime.fromisoformat(run.fired_at or NOW.isoformat())
    owner = RunOwner(run.module_id, run_id, run.job, user, workspace, fired - timedelta(seconds=1))
    asyncio.run(world.owners.record(owner))


def test_every_run_of_a_workspace_leaves_out_what_another_workspace_started(world) -> None:
    # ADR 20261130 §3: reading every run reads those started here and those nobody started
    # (a schedule's, an event's); a run started from another workspace keeps what it carried.
    world.iam.allow_scope("member", MAP_ITEM, world.scope)
    world.reads_every_run("member", MAP_ITEM)
    _started_from(world, "map_item:2", "ws-2")
    _started_from(world, "map_item:1", "ws-1")
    client = world.client("member")

    elsewhere = client.get(f"{WS}/runs/acme.flows/map_item:2").json()
    assert elsewhere["restricted"] is True
    assert (elsewhere["error"], elsewhere["payload"]) == ("", None)
    here = client.get(f"{WS}/runs/acme.flows/map_item:1").json()
    assert here.get("restricted") is not True

    feed = client.get(f"{WS}/runs", params={"module": "acme.flows", "job": "map_item"}).json()
    errors = {r["run_id"]: r["error"] for r in feed["runs"]}
    assert errors["map_item:2"] == ""
    job = _listed(client)["acme.flows/map_item"]
    assert all(r["error"] == "" for r in job["recent"] if r["run_id"] == "map_item:2")
    failed = client.get(f"{WS}/failures", params={"since": "2026-01-01T00:00:00+00:00"}).json()
    assert all(r["error"] == "" for r in failed["runs"] if r["run_id"] == "map_item:2")

    assert client.post(f"{WS}/runs/acme.flows/map_item:2/cancel").status_code == 403


def test_every_run_reads_whole_a_run_nobody_started_from_a_workspace(world) -> None:
    world.reads_every_run("member", INGEST)
    detail = world.client("member").get(f"{WS}/runs/acme.flows/ingest:5").json()
    assert detail.get("restricted") is not True
    assert detail["result"] is not None


def test_the_starter_reads_their_run_whole_whatever_they_hold(world) -> None:
    world.iam.allow_scope("member", MAP_ITEM, world.scope)
    _started_from(world, "map_item:2", "ws-1", user="member")
    detail = world.client("member").get(f"{WS}/runs/acme.flows/map_item:2").json()
    assert detail.get("restricted") is not True
    assert detail["error"] == "ValueError: bad item"


def _count_overviews(world: World) -> list[int]:
    """Count the overviews the jobs admin builds (a spy on the service's)."""
    calls = [0]
    jobs = world.service._jobs
    built = jobs.overview

    async def overview():
        calls[0] += 1
        return await built()

    jobs.overview = overview
    return calls


def test_the_badge_and_the_runs_reuse_what_the_caller_sees_for_a_while(world) -> None:
    world.iam.allow_scope("member", NIGHTLY, world.scope)
    built = _count_overviews(world)
    client = world.client("member")

    assert client.get(f"{WS}/failures").status_code == 200
    assert client.get(f"{WS}/failures").status_code == 200
    assert client.get(f"{WS}/runs").status_code == 200
    # IAM was asked once: the overview built once, then reused (ACCESS_TTL_SECONDS).
    assert built[0] == 1


def test_what_the_caller_sees_is_asked_again_once_it_expires(world) -> None:
    world.service._access_ttl = 0
    world.iam.allow_scope("member", NIGHTLY, world.scope)
    built = _count_overviews(world)
    client = world.client("member")

    client.get(f"{WS}/failures")
    client.get(f"{WS}/failures")
    assert built[0] == 2


def test_a_narrowed_credential_never_reuses_its_owner_s_access(world, monkeypatch) -> None:
    # An API key (read-only or custom) narrows its owner (the call's scope): what the owner's
    # session found is not its answer (security review of #1667).
    from naas_abi.apps.nexus.apps.api.app.services.orchestrations.adapters.primary import (
        orchestrations__primary_adapter__FastAPI as adapter,
    )

    world.iam.allow_scope("member", NIGHTLY, world.scope)
    built = _count_overviews(world)
    client = world.client("member")
    assert client.get(f"{WS}/failures").status_code == 200
    assert built[0] == 1

    monkeypatch.setattr(adapter, "_narrowed", lambda user: True)
    assert client.get(f"{WS}/failures").status_code == 200
    assert client.get(f"{WS}/failures").status_code == 200
    # Asked afresh each time, and not remembered for the session either.
    assert built[0] == 3


def test_cancel_asks_iam_afresh_whatever_was_remembered(world) -> None:
    world.iam.allow_scope("other", NIGHTLY, world.scope)
    world.iam.allow_scope("member", NIGHTLY, world.scope)
    world.reads_every_run("member")
    run_id = world.client("other").post(f"{WS}/acme.jobs/nightly/trigger", json={}).json()["run_id"]
    world.host_records(run_id)
    member = world.client("member")
    assert member.get(f"{WS}/failures").status_code == 200  # what they see, remembered

    # Their start is taken away within the TTL: a write is not decided on the remembered answer.
    world.iam.deny(
        "member", ["module:RunJob"], ["${scope}/module:job/acme.jobs/nightly"], world.scope
    )
    assert member.post(f"{WS}/runs/acme.jobs/{run_id}/cancel").status_code == 403
    assert world.control.cancelled == []


def test_a_call_narrowed_by_its_token_is_told_apart_from_its_owner_s_session() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.orchestrations.adapters.primary.orchestrations__primary_adapter__FastAPI import (  # noqa: E501
        _narrowed,
    )
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.engine.call_context_types import CallContext, user

    member = User.model_construct(id="member", email="member@example.com", name="member")
    session = CallContext(principal=user("member"), on_behalf_of=user("member"))
    read_only_key = CallContext(
        principal=user("member"),
        on_behalf_of=user("member"),
        scope=({"effect": "Allow", "actions": ["*:Get*"], "resources": ["*"]},),
    )
    with use_call_context(session):
        assert _narrowed(member) is False
    with use_call_context(read_only_key):
        assert _narrowed(member) is True


def _auto_paused(world) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.in_memory_jobs import (  # noqa: E501
        InMemoryJobPauses,
    )
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import JobPause

    world.service._jobs._pauses = InMemoryJobPauses(
        pauses={
            ("acme.jobs", "nightly"): JobPause(
                by="auto",
                at="2026-12-11T10:00:00+00:00",
                reason="RuntimeError: 402 Payment Required",
                failures=5,
                since="2026-12-11T09:00:00+00:00",
            )
        }
    )
    world.service._jobs._overview_ttl = 0


def test_an_automatic_pause_hides_why_from_who_does_not_read_the_runs(world) -> None:
    _auto_paused(world)
    world.iam.allow_scope("member", NIGHTLY, world.scope)

    nightly = _listed(world.client("member"))["acme.jobs/nightly"]

    assert nightly["paused"] is True
    assert nightly["pause"]["automatic"] is True and nightly["pause"]["failures"] == 5
    assert nightly["pause"]["reason"] == ""


def test_an_automatic_pause_says_why_to_who_reads_the_runs(world) -> None:
    _auto_paused(world)
    world.reads_every_run("member")

    nightly = _listed(world.client("member"))["acme.jobs/nightly"]

    assert nightly["pause"]["reason"] == "RuntimeError: 402 Payment Required"
