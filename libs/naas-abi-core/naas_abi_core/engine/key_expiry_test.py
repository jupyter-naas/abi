"""The engine warns about module keys that expire soon (finding E10 of #904):
a module whose key expires is dropped by the broker, and the built-in IdP is
how everyone signs in to Nexus."""

import threading
from datetime import UTC, datetime, timedelta

from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.key_expiry import KeyExpiryWatch, warn_expiring_module_keys
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import (
    IAMStoreMemory,
)
from naas_abi_core.services.iam.IAMService import IAMService


def _iam() -> IAMService:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    return iam


def _key(iam: IAMService, name: str, days: float | None):
    with as_service_account("engine"):
        try:
            account = iam.create_service_account(name)
        except Exception:  # noqa: BLE001 - made by an earlier call
            account = iam.find_service_account(name)
        expires = None if days is None else datetime.now(UTC) + timedelta(days=days)
        return iam.create_key(account.id, expires_at=expires).record


def _warnings() -> tuple[list[str], int]:
    lines: list[str] = []
    sink = logger.add(lambda m: lines.append(str(m)), level="WARNING")
    return lines, sink


def test_a_module_key_expiring_within_30_days_is_named_with_its_account():
    iam = _iam()
    soon = _key(iam, "module/default/idp", 10)
    _key(iam, "module/default/people", 200)  # far off
    _key(iam, "ci/nightly", 5)  # not a module's
    lines, sink = _warnings()
    try:
        messages = warn_expiring_module_keys(iam)
    finally:
        logger.remove(sink)
    assert len(messages) == 1
    assert "module/default/idp" in messages[0] and soon.key_id in messages[0]
    assert "abi iam key rotate module/default/idp" in messages[0]
    assert any("module/default/idp" in line for line in lines)


def test_a_revoked_or_expired_key_is_not_warned_about():
    iam = _iam()
    record = _key(iam, "module/default/idp", 10)
    with as_service_account("engine"):
        iam.revoke_key(record.principal_id, record.key_id)
    assert warn_expiring_module_keys(iam) == []
    later = datetime.now(UTC) + timedelta(days=400)
    _key(iam, "module/default/other", 10)
    assert warn_expiring_module_keys(iam, now=later) == []


def test_the_watch_warns_at_start_then_periodically_until_stopped():
    iam = _iam()
    _key(iam, "module/default/idp", 10)
    checked = threading.Event()
    counts: list[int] = []

    def check(service, now=None):
        counts.append(1)
        if len(counts) >= 2:
            checked.set()
        return []

    watch = KeyExpiryWatch(iam, every_seconds=0.05, check=check)
    watch.start()
    assert checked.wait(2)
    watch.stop()
    seen = len(counts)
    threading.Event().wait(0.2)
    assert len(counts) == seen
