"""The Orchestrations agent's tools decide as the workspace's orchestrations routes do:
an orchestration is there by module scope, a run reads whole to whoever started it or
reads every run of it, starting and cancelling need the start action, pausing is a
platform admin's. Real IAM, the in-memory jobs admin, the turn's call context."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

import pytest
from naas_abi_core.engine.call_context import use_call_context

from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.orchestrations.adapters.primary.orchestrations__primary_adapter__FastAPI_test import (
    INGEST,
    NIGHTLY,
    World,
)
from naas_abi.tools import orchestrations_tools as tools


@pytest.fixture
def world(monkeypatch) -> Iterator[World]:
    nexus = NexusIam()
    with nexus.installed():
        found = World(nexus)
        monkeypatch.setattr(tools, "_service", lambda db: found.service)
        monkeypatch.setattr(tools, "run_db", lambda fn: asyncio.run(fn(object())))
        yield found


@contextmanager
def _as(user: str, workspace: str = "ws-1") -> Iterator[None]:
    context = replace(
        NexusIam.context(user), container=workspace_container("org-1", workspace)
    )
    with use_call_context(context):
        yield


def _run(user: str, name: str, workspace: str = "ws-1", **args: Any) -> Any:
    found = {t.name: t for t in tools.orchestrations_tools()}
    with _as(user, workspace):
        return found[name].invoke(args)


def test_nothing_is_there_without_a_grant(world) -> None:
    for user in ("admin", "member"):
        assert _run(user, "list_orchestrations")["orchestrations"] == []
        assert _run(user, "list_orchestration_runs")["runs"] == []
        refused = _run(user, "run_orchestration", orchestration="acme.jobs/nightly")
        assert "error" in refused
        missing = _run(user, "get_orchestration_run", run="acme.jobs/nightly:3")
        assert missing["status"] == 404
    assert world.control.triggered == []


def test_a_stranger_and_another_workspace_are_refused(world) -> None:
    world.iam.user("stranger")
    assert "do not have access" in _run("stranger", "list_orchestrations")["error"]
    world.iam.allow_scope("member", NIGHTLY, world.scope)
    # The member holds nothing in ws-2.
    other = _run("member", "list_orchestrations", workspace="ws-2")
    assert "do not have access" in other["error"]


def test_a_runner_sees_every_run_s_status_not_what_it_carried(world) -> None:
    world.iam.allow_scope("member", NIGHTLY, world.scope)

    listed = _run("member", "list_orchestrations")["orchestrations"]
    assert [row["key"] for row in listed] == ["acme.jobs/nightly"]
    nightly = listed[0]
    assert (nightly["type"], nightly["can_run"], nightly["can_read_runs"]) == (
        "job",
        True,
        False,
    )
    runs = _run("member", "list_orchestration_runs", orchestration="nightly")["runs"]
    assert [(r["key"], r["status"]) for r in runs] == [
        ("acme.jobs/nightly:3", "SUCCEEDED"),
        ("acme.jobs/nightly:2", "FAILED"),
    ]
    assert "error" not in runs[1]

    failed = _run("member", "get_orchestration_run", run="acme.jobs/nightly:2")
    assert failed["restricted"] is True
    assert failed["status"] == "FAILED" and "error" not in failed
    assert (failed["input"], failed["result"], failed["logs"]) == (None, None, [])
    # Another job's run is not there.
    assert (
        _run("member", "get_orchestration_run", run="acme.jobs/sync:9")["status"] == 404
    )


def test_reading_every_run_reads_them_whole_and_does_not_start_one(world) -> None:
    world.reads_every_run("member")

    failed = _run("member", "get_orchestration_run", run="acme.jobs/nightly:2")
    assert failed["restricted"] is False
    assert failed["error"] == "RuntimeError: upstream 503"
    assert failed["logs"] == ["starting", "upstream 503"]
    failures = _run(
        "member", "list_orchestration_failures", since="2026-09-30T00:00:00Z"
    )
    assert [r["key"] for r in failures["runs"]] == ["acme.jobs/nightly:2"]

    refused = _run("member", "run_orchestration", orchestration="nightly")
    assert refused["status"] == 403
    assert world.control.triggered == []


def test_a_start_is_the_starter_s_to_read_whole_and_to_cancel(world) -> None:
    for user in ("member", "other"):
        world.iam.allow_scope(user, NIGHTLY, world.scope)

    started = _run(
        "member", "run_orchestration", orchestration="nightly", payload={"x": 1}
    )
    assert started["started"] == "acme.jobs/nightly"
    assert world.control.triggered == [("acme.jobs", "nightly", {"x": 1})]
    run_id = started["run"].split("/", 1)[1]
    world.host_records(run_id)

    mine = _run("member", "get_orchestration_run", run=started["run"])
    assert mine["restricted"] is False and mine["input"] == {"mine": True}
    assert (
        _run("other", "get_orchestration_run", run=started["run"])["restricted"] is True
    )

    refused = _run("other", "cancel_orchestration_run", run=started["run"])
    assert refused["status"] == 403
    assert world.control.cancelled == []
    done = _run("member", "cancel_orchestration_run", run=started["run"])
    assert done == {"cancelled": started["run"]}
    assert world.control.cancelled == [("acme.jobs", "nightly", run_id)]


def test_a_platform_admin_alone_pauses_a_schedule(world, monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.orchestrations.adapters.primary import (
        orchestrations__primary_adapter__FastAPI as routes,
    )
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.in_memory_jobs import (
        InMemoryJobPauses,
    )

    pauses = InMemoryJobPauses()
    world.service._jobs._pauses = pauses
    world.service._jobs._overview_ttl = 0
    world.iam.allow_scope("member", NIGHTLY, world.scope)
    admins: set[str] = set()

    async def is_platform_admin(user_id: str) -> bool:
        return user_id in admins

    monkeypatch.setattr(routes, "is_platform_admin", is_platform_admin)

    refused = _run("member", "pause_orchestration", orchestration="nightly")
    assert refused["status"] == 403 and pauses.paused_jobs == {}

    admins.add("member")
    paused = _run("member", "pause_orchestration", orchestration="nightly")
    assert paused == {"orchestration": "acme.jobs/nightly", "paused": True}
    assert pauses.paused_jobs == {"acme.jobs": {"nightly"}}


def test_names_resolve_among_what_the_caller_sees(world) -> None:
    world.iam.allow_scope("member", NIGHTLY, world.scope)
    world.iam.allow_scope("member", INGEST, world.scope)

    found = _run("member", "get_orchestration", orchestration="ingest")
    assert (found["key"], found["type"]) == ("acme.flows/ingest", "workflow")
    assert found["input_schema"]["required"] == ["filter"]
    assert _run("member", "list_orchestrations", type="job")["count"] == 1
    # "acme" names both; "sync" is not the member's.
    assert (
        "several" in _run("member", "get_orchestration", orchestration="acme")["error"]
    )
    assert (
        "No orchestration"
        in _run("member", "get_orchestration", orchestration="sync")["error"]
    )
    assert (
        "not a run key"
        in _run("member", "get_orchestration_run", run="nightly:3")["error"]
    )
