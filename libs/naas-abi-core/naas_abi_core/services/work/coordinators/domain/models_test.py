from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.coordinators.domain.models import (
    UNREAD_KINDS,
    CoordinatorKey,
    CoordinatorSettings,
    EntryKind,
    InvalidRequest,
    Kind,
    NewEntry,
    Place,
    Recipe,
    RequestOutcome,
    ScopeWorkspace,
    SeenAgent,
    key_of,
    key_text,
    organisation_key,
    project_key,
    whole_number,
    workspace_key,
)
from naas_abi_core.services.work.runs.domain.models import SessionState

ACME = workspace_key("w1")
ORG = organisation_key("o1")


def test_a_coordinator_is_named_after_its_workspace_and_project():
    assert Place(ACME, "w1", "acme", None, ()).label == "Coordinator · acme"
    assert (
        Place(project_key(3), "w1", "acme", "web", ()).label == "Coordinator · acme/web"
    )
    assert str(project_key(3)) == "project 3"


def test_each_kind_has_its_default_recipe():
    settings = CoordinatorSettings(Recipe("codex"), Recipe("claude", "opus"))

    assert settings.default_recipe(Kind.PROJECT) == Recipe("codex")
    assert settings.default_recipe(Kind.WORKSPACE) == Recipe("claude", "opus")
    assert (
        CoordinatorSettings().wait_timeout_minutes,
        CoordinatorSettings().idle_stop_minutes,
    ) == (10, 15)
    assert (
        CoordinatorSettings().quiet_minutes == 10
    )  # 0 turns the quiet-project wakes off


def test_each_kind_has_its_default_recipe_the_organisation_s_too():
    settings = CoordinatorSettings(
        Recipe("codex"),
        Recipe("claude", "opus"),
        organisation_recipe=Recipe("claude", "sonnet"),
    )

    assert [
        settings.default_recipe(kind).model
        for kind in (Kind.PROJECT, Kind.WORKSPACE, Kind.ORGANISATION)
    ] == [None, "opus", "sonnet"]


def test_a_ready_or_idle_session_takes_input():
    assert [
        SeenAgent(state).ready
        for state in (
            SessionState.READY,
            SessionState.IDLE,
            SessionState.RUNNING,
            SessionState.WAITING,
            SessionState.STARTING,
        )
    ] == [True, True, False, False, False]
    assert SeenAgent(SessionState.WAITING).blocked
    assert SeenAgent(SessionState.RUNNING).working
    assert SeenAgent(SessionState.CLOSED).ended and SeenAgent(SessionState.FAILED).ended


def test_keys_order_the_organisation_first_then_workspaces_then_projects():
    keys = [
        project_key(1),
        workspace_key("w2"),
        ORG,
        workspace_key("w1"),
        project_key(0),
    ]

    assert sorted(keys) == [
        ORG,
        workspace_key("w1"),
        workspace_key("w2"),
        project_key(0),
        project_key(1),
    ]


def test_a_project_key_holds_a_number_and_the_others_a_string_id():
    with pytest.raises(ValueError):
        CoordinatorKey(Kind.PROJECT, "3")
    with pytest.raises(ValueError):
        CoordinatorKey(Kind.PROJECT, True)
    with pytest.raises(ValueError):
        CoordinatorKey(Kind.WORKSPACE, 1)
    with pytest.raises(ValueError):
        CoordinatorKey(Kind.ORGANISATION, "")
    assert project_key(3).project_id == 3
    with pytest.raises(ValueError):
        _ = ACME.project_id


@pytest.mark.parametrize(
    "key, text",
    [(project_key(3), "project:3"), (ACME, "workspace:w1"), (ORG, "organisation:o1")],
)
def test_a_key_is_kept_as_one_string_and_read_back(key, text):
    assert key_text(key) == text
    assert key_of(text) == key


def test_a_task_or_proposal_number_is_a_whole_number_from_one():
    assert whole_number(44, "usage") == 44
    for value in (0, -3, True, 4.0, "44", None):
        with pytest.raises(InvalidRequest, match="usage"):
            whole_number(value, "usage")


# The organisation coordinator


def test_the_organisation_coordinator_is_labelled_and_keyed_as_one():
    place = Place(
        ORG,
        None,
        "",
        None,
        (),
        workspaces=(ScopeWorkspace("w1", "acme"), ScopeWorkspace("w2", "globex")),
        organisation_id="o1",
    )

    assert (ORG, str(ORG), place.label) == (
        CoordinatorKey(Kind.ORGANISATION, "o1"),
        "organisation o1",
        "Organisation coordinator",
    )


def test_a_request_entry_is_unread_for_the_owner_and_said_to_no_one():
    outcome = RequestOutcome(3, ("landing:off", "move:done"), "open", detail="Why")
    entry = NewEntry(
        project_key(3),
        EntryKind.REQUEST,
        "Asks to …",
        datetime(2026, 11, 16, tzinfo=UTC),
        request=outcome,
    )

    assert EntryKind.REQUEST in UNREAD_KINDS
    assert (
        entry.addressed is False
    )  # an open request is no open item of its coordinator's
    assert (outcome.ran, entry.settled) == (0, None)
