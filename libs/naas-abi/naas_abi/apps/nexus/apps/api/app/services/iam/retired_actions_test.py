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

    assert sorted(report.updated) == sorted([held["offer"], held["mixed"]])
    assert report.deleted == [held["board"]]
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
    with as_service_account("engine"):
        assert held["board"] not in {p.id for p in iam.list_policies(limit=500).items}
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
