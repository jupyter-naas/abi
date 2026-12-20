from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.master.domain.models import (
    ApiAction,
    GitAction,
    MasterRequest,
    Outcome,
    Place,
    RequestState,
    person_key,
)
from naas_abi_core.services.work.master.domain.views import request_json

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 15, 9, 0, tzinfo=UTC)
OWNER = person_key("o1", "ann")


def test_a_request_shows_exactly_what_runs_once_approved():
    git = GitAction(Place(2, 44, "task 44's sandbox (api)"), ("branch", "-f", "x"))

    assert request_json(
        MasterRequest(2, ApiAction("POST", "/api/x", {"a": 1}), "why", T0, master=OWNER)
    )["api"] == {
        "method": "POST",
        "path": "/api/x",
        "body": {"a": 1},
    }
    shown = request_json(MasterRequest(3, git, "why", T0, master=OWNER))
    assert shown["git"] == {
        "project_id": 2,
        "task_id": 44,
        "label": "task 44's sandbox (api)",
        "argv": ["branch", "-f", "x"],
    }
    assert (shown["api"], shown["kind"], shown["state"]) == (None, "git", "pending")
    assert shown["expires_at"] == "2026-10-15T09:30:00+00:00"
    assert shown["master"] == {
        "kind": "person",
        "id": "o1",
        "person": "ann",
        "label": None,
    }


def test_without_output_the_log_says_whether_there_is_one():
    request = MasterRequest(
        1, ApiAction("POST", "/api/x"), "why", T0, master=OWNER
    ).decided(RequestState.APPROVED, "ok", T0, Actor("user:ada", "Ada"))
    done = request.finished(Outcome(output="{}", status=200), T0)

    assert request_json(done)["outcome"]["output"] == "{}"
    assert request_json(done, output=False)["outcome"] == {
        "has_output": True,
        "status": 200,
        "code": None,
        "error": None,
        "failed": False,
    }
    assert request_json(done)["decided_by"] == {"id": "user:ada", "name": "Ada"}
