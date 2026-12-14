from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.master.domain.models import (
    ApiAction,
    MasterFor,
    MasterKey,
    MasterKind,
    MasterRequest,
    MasterSession,
    Outcome,
    RequestKind,
    RequestState,
    key_of,
    key_text,
    person_key,
)

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 15, 9, 0, tzinfo=UTC)
OWNER = person_key("o1", "ann")


def test_a_request_expires_30_minutes_after_it_was_asked():
    assert MasterRequest(
        1, ApiAction("POST", "/x"), "why", T0, master=OWNER
    ).expires_at == T0 + timedelta(minutes=30)


def test_a_request_is_settled_once_denied_expired_or_approved_and_run():
    request = MasterRequest(1, ApiAction("POST", "/x"), "why", T0, master=OWNER)
    approved = request.decided(RequestState.APPROVED, None, T0)

    assert request.kind is RequestKind.API
    assert not request.settled and not approved.settled
    assert approved.finished(Outcome(status=200), T0).settled
    assert request.decided(RequestState.DENIED, "no", T0).settled
    assert request.decided(RequestState.EXPIRED, None, T0).settled


def test_an_outcome_failed_on_an_error_an_http_error_or_git_failing():
    assert not Outcome(status=204).failed and not Outcome(code=0).failed
    assert (
        Outcome(error="x").failed
        and Outcome(status=422).failed
        and Outcome(code=128).failed
    )


def test_a_key_reads_back_from_its_text():
    for key in (
        OWNER,
        MasterKey(MasterKind.PROJECT, 3, "ann"),
        MasterKey(MasterKind.WORKSPACE, "w1", "ann"),
    ):
        assert key_of(key_text(key)) == key
    assert key_text(MasterKey(MasterKind.PROJECT, 3, "ann")) == "project:3:ann"
    assert key_text(OWNER) == "person:o1:ann"


def test_a_project_s_master_is_keyed_by_its_number_and_the_others_by_a_string_id():
    with pytest.raises(ValueError):
        MasterKey(MasterKind.PROJECT, "3", "ann")
    with pytest.raises(ValueError):
        MasterKey(MasterKind.WORKSPACE, 1, "ann")
    with pytest.raises(ValueError):
        person_key("", "ann")


def test_a_coordinator_s_master_is_named_as_master_coordinator_send_takes_it():
    assert MasterFor(
        MasterKind.ORGANISATION,
        "o1",
        "Organisation coordinator",
        "the organisation coordinator",
        "ann",
    ).target == ("organisation")
    assert (
        MasterFor(
            MasterKind.WORKSPACE,
            "w1",
            "Coordinator · acme",
            "the coordinator of acme",
            "ann",
        ).target
        == "workspace:w1"
    )


def test_the_owner_s_requests_are_its_own_whatever_run_and_a_coordinator_s_only_its_own_run_s():
    owners = MasterSession(OWNER, 1, "claude", run_id="run-2")
    project = MasterKey(MasterKind.PROJECT, 3, "ann")
    coordinator = MasterSession(project, 1, "claude", run_id="run-2")

    assert MasterRequest(
        1, ApiAction("POST", "/x"), "w", T0, master=OWNER, master_run="run-1"
    ).asked_by(owners)
    assert MasterRequest(
        1, ApiAction("POST", "/x"), "w", T0, master=project, master_run="run-2"
    ).asked_by(coordinator)
    assert not MasterRequest(
        1, ApiAction("POST", "/x"), "w", T0, master=project, master_run="run-1"
    ).asked_by(coordinator)
