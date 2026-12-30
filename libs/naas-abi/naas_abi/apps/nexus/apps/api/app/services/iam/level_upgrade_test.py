"""The access levels stored before they named the projects of a workspace hold there after a
start (``upgrade_levels``), as the levels written since."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.services.iam import access_levels as levels
from naas_abi.apps.nexus.apps.api.app.services.iam.level_upgrade import upgrade_levels
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import offer_of
from naas_abi.apps.nexus.apps.api.app.services.work.testing import Grouped, grouped_iam
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.services.iam.IAMPorts import RevisionConflictError

WORKSPACE = workspace_container("org-1", "ws-1")
SESSIONS = "service:agent_session"


def _before(document: Any, mode: Any, chosen: dict[str, str]) -> dict[str, Any]:
    """``document`` with ``chosen`` as they were written before: the workspace's own resources."""
    written = levels.with_levels(document, mode, chosen)
    for statement in written["statements"]:
        statement["resources"] = [r for r in statement["resources"] if "work:project" not in r]
    return written


@pytest.fixture
def grouped() -> Iterator[Grouped]:
    with grouped_iam() as made:
        yield made


@pytest.fixture
def project(grouped) -> str:
    with as_service_account("engine"):
        return grouped.nexus.iam.register_container("work", "project", "7", parent=WORKSPACE).name


def _may(grouped: Grouped, person: str, action: str, container: str) -> bool:
    with use_call_context(NexusIam.context(person)):
        name = f"{container}/agent_session:session/{person}/s1"
        return bool(grouped.nexus.iam.authorize(f"agent_session:{action}", name).allowed)


def _rewrite(grouped: Grouped, policy_id: str, change: Any) -> None:
    iam = grouped.nexus.iam
    with as_service_account("api"):
        policy = iam.get_policy(policy_id)
        iam.update_policy(
            policy_id, expected_revision=policy.revision, document=change(policy.document)
        )


def _upgrade(grouped: Grouped) -> int:
    with as_service_account("api"):
        return upgrade_levels(grouped.nexus.iam)


@pytest.mark.parametrize("level", ["read", "none"])
def test_a_limit_stored_before_holds_in_the_projects_after_a_start(grouped, project, level):
    access = grouped.access_policy_id
    assert _may(grouped, "max", "StartSession", project)
    _rewrite(grouped, access, lambda document: _before(document, "cap", {SESSIONS: level}))
    # As it was: the workspace is limited, its projects are not.
    assert not _may(grouped, "max", "StartSession", WORKSPACE)
    assert _may(grouped, "max", "StartSession", project)
    with as_service_account("api"):
        offered = offer_of(grouped.nexus.iam.get_policy(access).document)

    assert _upgrade(grouped) == 1

    for container in (WORKSPACE, project):
        for action in ("StartSession", "Prompt", "Cancel"):
            assert not _may(grouped, "max", action, container), (container, action)
            assert not _may(grouped, "ada", action, container), (container, action)
        assert _may(grouped, "max", "GetSession", container) is (level == "read")
    with as_service_account("api"):
        after = grouped.nexus.iam.get_policy(access)
    assert levels.levels_of(after.document, "cap")[SESSIONS] == level
    assert offer_of(after.document) == offered
    # Up to date: the next start writes nothing.
    assert _upgrade(grouped) == 0
    with as_service_account("api"):
        assert grouped.nexus.iam.get_policy(access).revision == after.revision


def test_a_grant_stored_before_gives_the_same_in_the_projects_after_a_start(grouped, project):
    nexus = grouped.nexus
    empty = {"version": "2026-10-13", "statements": []}
    with as_service_account("api"):
        grant = nexus.iam.create_policy(
            "Agent sessions", _before(empty, "grant", {SESSIONS: "write"}), scope=WORKSPACE
        )
        nexus.iam.attach_policy(grant.id, nexus.principal("vera"), WORKSPACE)
    assert _may(grouped, "vera", "StartSession", WORKSPACE)
    assert not _may(grouped, "vera", "StartSession", project)

    assert _upgrade(grouped) == 1

    assert _may(grouped, "vera", "StartSession", WORKSPACE)
    assert _may(grouped, "vera", "StartSession", project)
    assert _upgrade(grouped) == 0


class _Iam:
    """The policies of an IAM whose writes can fail."""

    def __init__(self, *policies: Any) -> None:
        self.policies = {p.id: p for p in policies}
        self.fails: dict[str, list[Exception]] = {}

    def list_policies(self, **_: Any) -> Any:
        return SimpleNamespace(items=list(self.policies.values()), next_after=None)

    def get_policy(self, policy_id: str) -> Any:
        return self.policies[policy_id]

    def update_policy(self, policy_id: str, *, expected_revision: int, document: Any) -> None:
        if self.fails.get(policy_id):
            raise self.fails[policy_id].pop(0)
        self.policies[policy_id] = SimpleNamespace(
            id=policy_id, name=policy_id, revision=expected_revision + 1, document=document
        )


def _stored(policy_id: str) -> Any:
    empty = {"version": "2026-10-13", "statements": []}
    return SimpleNamespace(
        id=policy_id,
        name=policy_id,
        revision=1,
        document=_before(empty, "cap", {SESSIONS: "read"}),
    )


def test_a_policy_changed_meanwhile_is_read_again_and_one_that_fails_stops_no_other():
    iam = _Iam(_stored("busy"), _stored("broken"), _stored("fine"))
    iam.fails = {
        "busy": [RevisionConflictError("changed")],
        "broken": [RuntimeError("the store does not answer")],
    }
    assert upgrade_levels(iam) == 2
    assert levels.with_parts(iam.policies["busy"].document) is None
    assert levels.with_parts(iam.policies["fine"].document) is None
    assert levels.with_parts(iam.policies["broken"].document) is not None
    # The next start does the one left.
    assert upgrade_levels(iam) == 1
