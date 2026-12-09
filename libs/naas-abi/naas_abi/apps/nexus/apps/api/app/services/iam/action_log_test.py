"""Nexus's enforcement in IAM's action log (#1865): ``authz.require`` notes what
it allows for the request's boundary (``ActionScopeMiddleware``) and records
what it refuses, with the policy that refused it."""

from __future__ import annotations

from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.services.iam.action_scope import ActionScopeMiddleware
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ, AuthzDenied
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi_core.services.iam import action_log
from naas_abi_core.services.iam.action_log import ActionLogPolicy
from naas_abi_core.services.iam.ontologies.modules.ActionEventOntology import (
    ActionDenied,
    ActionPerformed,
)
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

FILE = ("workspace", "a.txt")


@pytest.fixture
def world():
    nexus = NexusIam()
    scope = nexus.workspace("org-1", "ws-1")
    nexus.org("org-1")
    for user, role in (("member", "member"), ("viewer", "viewer")):
        nexus.grant(user, role, scope)
    with nexus.installed():
        yield nexus


@pytest.fixture
def sent() -> list[Any]:
    events: list[Any] = []
    log = action_log.configure(ActionLogPolicy(), events.extend)
    assert log is not None
    return events


def _flush() -> None:
    log = action_log.current()
    assert log is not None
    log.flush()


@pytest.mark.asyncio
async def test_a_refused_write_is_recorded_with_its_action(world, sent) -> None:
    with pytest.raises(AuthzDenied):
        await AUTHZ.require("PutFile", user="viewer", workspace="ws-1", id=FILE)
    _flush()

    [event] = sent
    assert isinstance(event, ActionDenied)
    assert event.action_name == "nexus:PutFile"
    assert event.action_class == "http://ontology.naas.ai/abi/action/nexus/PutFile"
    assert event.access_level == "write"
    assert (event.outcome, event.decision_reason) == ("denied", "implicit_deny")
    assert event.resource_name and "/nexus:file/" in event.resource_name
    assert event.actor_id == "viewer"
    assert event.principal_id == "api"


@pytest.mark.asyncio
async def test_a_refusal_names_the_policy_that_refused_it(world, sent) -> None:
    scope = world.workspace("org-1", "ws-1")
    policy_id = world.deny("member", ["nexus:PutFile"], ["*"], scope)

    with pytest.raises(AuthzDenied):
        await AUTHZ.require("PutFile", user="member", workspace="ws-1", id=FILE)
    _flush()

    # (Naming the workspace registers it again: api's own write, performed.)
    [event] = [e for e in sent if isinstance(e, ActionDenied)]
    assert (event.decision_reason, event.policy_id) == ("explicit_deny", policy_id)
    assert event.decided_by == "user"


@pytest.mark.asyncio
async def test_probes_record_nothing(world, sent) -> None:
    assert not await AUTHZ.allowed("PutFile", user="viewer", workspace="ws-1", id=FILE)
    await AUTHZ.decide("PutFile", user="viewer", workspace="ws-1", id=FILE)
    _flush()
    assert sent == []


def _app() -> Starlette:
    async def put(request: Request) -> JSONResponse:
        await AUTHZ.require("PutFile", user="member", workspace="ws-1", id=FILE)
        status = int(request.query_params.get("status", "200"))
        return JSONResponse({}, status_code=status)

    app = Starlette(routes=[Route("/put", put, methods=["POST"])])
    app.add_middleware(ActionScopeMiddleware)
    return app


def test_an_allowed_write_is_recorded_once_its_request_succeeded(world, sent) -> None:
    client = TestClient(_app())

    assert client.post("/put").status_code == 200
    assert client.post("/put?status=500").status_code == 500
    _flush()

    [event] = sent
    assert isinstance(event, ActionPerformed)
    assert (event.action_name, event.outcome) == ("nexus:PutFile", "performed")
    assert event.actor_id == "member"
    assert event.policy_id is not None
    assert event.duration_ms is not None
