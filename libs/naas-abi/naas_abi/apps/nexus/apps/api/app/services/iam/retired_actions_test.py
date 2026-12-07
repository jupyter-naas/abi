"""Catalog 25 drops Workspace Tasks' actions. IAM refuses a catalog that drops an action a
policy still names, so the start first removes them, and the ``tasks`` feature's grants,
from the customer policies (``retired_actions``). A real IAM in memory: the catalog of the
version before, the policies a deployment may hold, then the start."""

from __future__ import annotations

import dataclasses

import pytest
from naas_abi.apps.nexus.apps.api.app.services.iam import retired_actions
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import NEXUS_CATALOG
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.dsl import action, rtype
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import nothing_document
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    in_offer_form,
    offer_document,
    offer_of,
)
from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMPorts import IAMConflictError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.kernel_catalogs import register_kernel_catalogs
from naas_abi_core.services.iam.policy import POLICY_VERSION, PolicyDocument, Statement

# The nexus catalog as it was: version 24, with the task type and its three actions.
_TASKS = (
    action("ListTasks", "read", "task", feature="tasks"),
    action("UpdateTasks", "write", "task", feature="tasks"),
    action("ManageTasks", "admin", "task", feature="tasks"),
)
CATALOG_24 = dataclasses.replace(
    NEXUS_CATALOG,
    version=24,
    resource_types=(*NEXUS_CATALOG.resource_types, rtype("task")),
    actions=(*NEXUS_CATALOG.actions, *(a.spec for a in _TASKS)),
)


def _document(*statements: tuple[str, list[str], list[str]]) -> dict:
    return {
        "version": POLICY_VERSION,
        "statements": [
            {"effect": effect, "actions": actions, "resources": resources}
            for effect, actions, resources in statements
        ],
    }


@pytest.fixture
def iam() -> IAMService:
    service = IAMService(IAMStoreMemory())
    service.bootstrap()
    register_kernel_catalogs(service)
    with as_service_account("engine"):
        service.register_catalog(CATALOG_24)
    return service


def _create(iam: IAMService, name: str, document: dict) -> str:
    with as_service_account("engine"):
        return iam.create_policy(name, document).id


@pytest.fixture
def held(iam: IAMService) -> dict[str, str]:
    """A deployment's policies that name Workspace Tasks, by role in the test."""
    return {
        # An access policy: the features it offers, ``tasks`` among them.
        "offer": _create(
            iam,
            "Acme access",
            _document(
                (
                    "Allow",
                    ["nexus:UseFeature"],
                    ["${scope}/nexus:feature/chat", "${scope}/nexus:feature/tasks"],
                ),
            ),
        ),
        # A policy written by hand: the board, among other things.
        "mixed": _create(
            iam,
            "Board and chat",
            _document(
                ("Allow", ["nexus:ListTasks", "nexus:UpdateTasks", "nexus:SendMessage"], ["*"]),
                ("Deny", ["nexus:ManageTasks"], ["${scope}/nexus:task/*"]),
                ("Allow", ["nexus:*Tasks", "*:ListTasks"], ["*"]),
            ),
        ),
        # Only the board: nothing is left of it.
        "board": _create(
            iam,
            "Board only",
            _document(("Allow", ["nexus:ListTasks"], ["${scope}/nexus:task/*"])),
        ),
        # Nothing of Workspace Tasks: unchanged.
        "other": _create(iam, "Chat", _document(("Allow", ["nexus:SendMessage"], ["*"]))),
    }


def _statements(iam: IAMService, policy_id: str) -> list[dict]:
    with as_service_account("engine"):
        return iam.get_policy(policy_id).document.to_dict()["statements"]


def test_without_the_strip_iam_refuses_the_new_catalog(iam, held) -> None:
    with as_service_account("engine"), pytest.raises(IAMConflictError, match="ListTasks"):
        iam.register_catalog(NEXUS_CATALOG)


def test_the_strip_lets_the_new_catalog_register(iam, held) -> None:
    with as_service_account("engine"):
        report = retired_actions.strip(iam, NEXUS_CATALOG)
        assert iam.register_catalog(NEXUS_CATALOG)
        catalog = next(c for c in iam.list_catalogs() if c.service == "nexus")
    assert catalog.version == NEXUS_CATALOG.version
    assert catalog.resource_type("task") is None
    assert not any(a.name.endswith("Tasks") for a in catalog.actions)

    assert sorted(report.updated) == sorted([held["offer"], held["mixed"], held["board"]])
    assert report.emptied == [held["board"]]
    assert report.failed == {}

    # The offer keeps its other features.
    assert _statements(iam, held["offer"]) == [
        {
            "effect": "Allow",
            "actions": ["nexus:UseFeature"],
            "resources": ["${scope}/nexus:feature/chat"],
        }
    ]
    # The Deny on tasks goes; ``*:ListTasks`` stays: it matches ``work:ListTasks``.
    assert _statements(iam, held["mixed"]) == [
        {"effect": "Allow", "actions": ["nexus:SendMessage"], "resources": ["*"]},
        {"effect": "Allow", "actions": ["*:ListTasks"], "resources": ["*"]},
    ]
    # Nothing is left of the board: the policy stays, and grants nothing.
    assert _statements(iam, held["board"]) == [
        {
            "sid": retired_actions.RETIRED_SID,
            "effect": "Allow",
            "actions": ["module:UseAgent"],
            "resources": ["${scope}/module:agent/%00"],
        }
    ]
    assert _statements(iam, held["other"]) == [
        {"effect": "Allow", "actions": ["nexus:SendMessage"], "resources": ["*"]}
    ]


def test_a_stripped_policy_saves_under_the_new_catalog(iam, held) -> None:
    with as_service_account("engine"):
        retired_actions.strip(iam, NEXUS_CATALOG)
        iam.register_catalog(NEXUS_CATALOG)
        policy = iam.get_policy(held["mixed"])
        saved = iam.update_policy(
            policy.id, expected_revision=policy.revision, document=policy.document.to_dict()
        )
    assert saved.revision == policy.revision + 1


def test_the_next_start_does_nothing(iam, held) -> None:
    with as_service_account("engine"):
        retired_actions.strip(iam, NEXUS_CATALOG)
        iam.register_catalog(NEXUS_CATALOG)
        # A policy written later that names the feature is not the strip's: it no
        # longer runs once the new catalog is registered.
        later = iam.create_policy(
            "Later",
            _document(("Allow", ["nexus:UseFeature"], ["${scope}/nexus:feature/tasks"])),
        ).id
        assert not retired_actions.strip(iam, NEXUS_CATALOG)
        assert iam.register_catalog(NEXUS_CATALOG) is True
    assert _statements(iam, later)[0]["resources"] == ["${scope}/nexus:feature/tasks"]


def test_a_fresh_iam_has_nothing_to_strip() -> None:
    service = IAMService(IAMStoreMemory())
    service.bootstrap()
    register_kernel_catalogs(service)
    with as_service_account("engine"):
        assert not retired_actions.strip(service, NEXUS_CATALOG)
        assert service.register_catalog(NEXUS_CATALOG)


def test_without_retired_keeps_a_document_with_nothing_of_tasks() -> None:
    document = PolicyDocument(
        statements=(Statement(effect="Allow", actions=("work:ListTasks",), resources=("*",)),)
    )
    declared = ["work:ListTasks", "nexus:SendMessage"]
    assert retired_actions.without_retired(document, declared) == (document, False)


@pytest.mark.parametrize(
    ("pattern", "retired"),
    [
        ("nexus:ListTasks", True),
        ("nexus:*Tasks", True),
        ("nexus:Manage*", False),  # ManageTasks went, other Manage actions stay
        ("*:ListTasks", False),  # work:ListTasks
        ("nexus:*", False),
        ("nexus:SendMessage", False),
    ],
)
def test_a_pattern_goes_when_it_matches_only_retired_actions(pattern, retired) -> None:
    declared = [NEXUS_CATALOG.qualified(a.name) for a in NEXUS_CATALOG.actions]
    declared.append("work:ListTasks")
    document = PolicyDocument(
        statements=(
            Statement(effect="Allow", actions=(pattern, "nexus:SendMessage"), resources=("*",)),
        )
    )
    stripped, changed = retired_actions.without_retired(document, declared)
    assert changed is retired
    assert stripped is not None
    assert (pattern in stripped.statements[0].actions) is not retired


def _board_only(iam: IAMService, name: str, **kwargs) -> str:
    with as_service_account("engine"):
        return iam.create_policy(
            name, _document(("Allow", ["nexus:ListTasks"], ["*"])), **kwargs
        ).id


def _register(iam: IAMService) -> retired_actions.Report:
    """The start: the strip, then the new catalog, which must register."""
    with as_service_account("engine"):
        report = retired_actions.strip(iam, NEXUS_CATALOG)
        assert iam.register_catalog(NEXUS_CATALOG)
    assert report.failed == {}
    return report


def _ids(iam: IAMService) -> set[str]:
    with as_service_account("engine"):
        return {p.id for p in iam.list_policies(limit=500).items}


def test_an_attached_policy_left_with_nothing_stays_attached_and_grants_nothing(iam) -> None:
    """Attached unscoped (to a group): IAM refuses to delete it, and refuses ``${scope}``
    in it. It stays, on the platform's absolute name of nothing."""
    board = _board_only(iam, "Tasks members")
    with as_service_account("engine"):
        group = iam.create_group("Tasks members")
        iam.attach_policy(board, group.id)

    report = _register(iam)

    assert report.emptied == [board]
    assert board in _ids(iam)
    assert _statements(iam, board) == [
        {
            "sid": retired_actions.RETIRED_SID,
            "effect": "Allow",
            "actions": ["module:UseAgent"],
            "resources": ["abi:module:agent/%00"],
        }
    ]
    with as_service_account("engine"):
        assert [a.principal_id for a in iam.list_attachments(policy_id=board)] == [group.id]


def test_a_policy_waiting_in_an_invitation_stays(iam) -> None:
    board = _board_only(iam, "Invited to the board")
    with as_service_account("engine"):
        grant = iam.create_pending_grant("builtin", "ada@example.com", board)

    report = _register(iam)

    assert report.emptied == [board]
    assert board in _ids(iam)
    with as_service_account("engine"):
        assert [g.id for g in iam.list_pending_grants(policy_id=board)] == [grant.id]


def test_a_parent_and_its_sub_policy_left_with_nothing_both_stay(iam) -> None:
    parent = _board_only(iam, "Board")
    child = _board_only(iam, "Board, read", parent=parent)

    report = _register(iam)

    assert sorted(report.emptied) == sorted([parent, child])
    assert {parent, child} <= _ids(iam)
    with as_service_account("engine"):
        assert iam.get_policy(child).parent_id == parent


def test_an_offer_of_tasks_only_stays_an_offer_of_nothing(iam) -> None:
    """An access policy (an offer) is named by its container's record: it stays, as the
    empty offer, and reads back as an offer."""
    with as_service_account("engine"):
        offer = iam.create_policy("Acme access", offer_document(Offer.of(features=["tasks"]))).id
        workspace = iam.create_policy(
            "Alpha access", offer_document(Offer.of(features=["tasks"])), parent=offer
        ).id

    report = _register(iam)

    assert sorted(report.emptied) == sorted([offer, workspace])
    for policy_id in (offer, workspace):
        with as_service_account("engine"):
            document = iam.get_policy(policy_id).document
        assert document.to_dict() == PolicyDocument.from_dict(nothing_document()).to_dict()
        assert in_offer_form(document)
        assert offer_of(document).is_empty()


def test_nothing_left_keeps_an_offer_an_offer() -> None:
    offer = PolicyDocument.from_dict(offer_document(Offer.of(features=["tasks"])))
    assert retired_actions.nothing_left(offer) == [nothing_document()]
    other = PolicyDocument.from_dict(_document(("Allow", ["nexus:ListTasks"], ["*"])))
    assert [d["statements"][0]["resources"] for d in retired_actions.nothing_left(other)] == [
        ["${scope}/module:agent/%00"],
        ["abi:module:agent/%00"],
    ]


def test_the_start_says_in_one_info_line_what_it_changed(iam, held) -> None:
    """Through the core logger, as the other start steps: the API's standard logging
    keeps WARNING and above only."""
    lines: list[tuple[str, str]] = []
    sink = logger.add(
        lambda message: lines.append((message.record["level"].name, message.record["message"])),
        level="DEBUG",
        filter=retired_actions.__name__,
    )
    try:
        _register(iam)
    finally:
        logger.remove(sink)

    assert [level for level, _ in lines] == ["INFO"]
    assert "removed from 3 policies; 1 of them granted nothing else" in lines[0][1]
    assert held["board"] in lines[0][1]
