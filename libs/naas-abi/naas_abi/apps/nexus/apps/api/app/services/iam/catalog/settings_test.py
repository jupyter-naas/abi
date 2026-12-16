"""The ABI server routes are removed (#1458): their actions stay declared, deprecated.

IAM refuses a catalog version that drops an action a custom policy still names
(``IAMService.register_catalog``), and Nexus would not start.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import NEXUS_CATALOG
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMPorts import IAMConflictError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.kernel_catalogs import register_kernel_catalogs

ABI_SERVER_ACTIONS = (
    "ListAbiServers",
    "GetAbiServer",
    "CreateAbiServer",
    "UpdateAbiServer",
    "DeleteAbiServer",
)


def test_the_abi_server_actions_stay_declared_and_deprecated() -> None:
    for name in ABI_SERVER_ACTIONS:
        spec = NEXUS_CATALOG.action(name)
        assert spec is not None, name
        assert spec.description.startswith("Deprecated: authorizes nothing"), name
    (abi_server,) = [t for t in NEXUS_CATALOG.resource_types if t.name == "abi_server"]
    assert abi_server.description.startswith("Deprecated: authorizes nothing")


def _iam_with_custom_policy(previous_version: int) -> IAMService:
    """An IAM whose stored ``nexus`` catalog is an earlier version, with a custom
    policy that names ``nexus:ListAbiServers``."""
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    register_kernel_catalogs(iam)
    with as_service_account("engine"):
        iam.register_catalog(replace(NEXUS_CATALOG, version=previous_version))
        iam.create_policy(
            "old-abi-servers",
            {
                "version": "2026-10-13",
                "statements": [
                    {
                        "effect": "Allow",
                        "actions": ["nexus:ListAbiServers", "nexus:CreateAbiServer"],
                        "resources": ["*"],
                    }
                ],
            },
        )
    return iam


def test_nexus_registers_its_catalog_when_a_policy_names_an_abi_server_action() -> None:
    iam = _iam_with_custom_policy(NEXUS_CATALOG.version - 1)
    with as_service_account("engine"):
        assert iam.register_catalog(NEXUS_CATALOG)


def test_a_catalog_that_dropped_the_abi_server_actions_would_stop_nexus() -> None:
    """Why the actions stay: without them, the same start is refused."""
    iam = _iam_with_custom_policy(NEXUS_CATALOG.version)
    dropped = replace(
        NEXUS_CATALOG,
        version=NEXUS_CATALOG.version + 1,
        actions=tuple(a for a in NEXUS_CATALOG.actions if a.name not in ABI_SERVER_ACTIONS),
    )
    with as_service_account("engine"), pytest.raises(IAMConflictError, match="ListAbiServers"):
        iam.register_catalog(dropped)
