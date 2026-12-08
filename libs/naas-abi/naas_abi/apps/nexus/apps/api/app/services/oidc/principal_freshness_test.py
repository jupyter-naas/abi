"""The session check's principal read, from IAM's record cache (#1833).

Each request checks that the session's IAM principal is still active
(``EngineIAMPrincipals.is_active`` -> ``IAMService.get_principal``). IAM now keeps
the principal's record, so a check repeated within the revision check reads no
store; a principal suspended or deleted by another API worker (another IAM
service on the same store, which this one hears nothing from) is refused once
this one's revision check sees the store moved. These tests run without the
adapter's own short cache (``cache_seconds=0``), to show IAM's bound alone.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator

import pytest
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.secondary.engine import (
    EngineIAMPrincipals,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.adapters.secondary.IAMStoreSQLite import IAMStoreSQLite
from naas_abi_core.services.iam.IAMService import IAMService

CHECK = 0.05  # the second worker's revision_check_seconds


@pytest.fixture
def workers(tmp_path) -> Iterator[tuple[NexusIam, IAMService]]:
    """Two API workers on one IAM database: the first (a full Nexus IAM) writes,
    the second checks sessions."""
    path = str(tmp_path / "iam.sqlite")
    first = NexusIam(store=IAMStoreSQLite(path))
    second = IAMService(IAMStoreSQLite(path), revision_check_seconds=CHECK)
    try:
        yield first, second
    finally:
        first.iam.close()
        second.close()


def _active(iam: IAMService, principal_id: str) -> bool:
    principals = EngineIAMPrincipals(lambda: iam, cache_seconds=0)
    return asyncio.run(principals.is_active(principal_id))


def test_a_session_check_repeated_reads_the_principal_once(workers, monkeypatch):
    first, second = workers
    principal_id = first.principal("u-1")
    second.refresh_if_changed()  # the write above, heard (else its check drops all)
    assert _active(second, principal_id)  # warm: the caller's subject, the record
    reads = [0]
    original = second.store.get_principal

    def counting(*args, **kwargs):
        reads[0] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(second.store, "get_principal", counting)
    for _ in range(20):
        assert _active(second, principal_id)
    assert reads[0] == 0


@pytest.mark.parametrize("change", ["suspend_principal", "delete_principal"])
def test_a_principal_another_worker_disables_is_refused_within_the_check(workers, change):
    first, second = workers
    principal_id = first.principal("u-1")
    assert _active(second, principal_id)  # cached by the second worker
    with as_service_account("engine"):
        getattr(first.iam, change)(principal_id)  # no notice reaches the second
    time.sleep(2 * CHECK)
    assert not _active(second, principal_id)


def test_a_principal_this_worker_suspends_is_refused_at_once(workers):
    first, _ = workers
    principal_id = first.principal("u-1")
    assert _active(first.iam, principal_id)
    with as_service_account("engine"):
        first.iam.suspend_principal(principal_id)
    assert not _active(first.iam, principal_id)
