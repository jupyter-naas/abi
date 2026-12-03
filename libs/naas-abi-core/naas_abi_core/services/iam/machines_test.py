"""Enrolled machines: the ``machine/<name>`` service-account form."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam import broker, machines, modules, roles


@pytest.mark.parametrize(
    "name", ["laptop", "devbox-2", "build.eu_1", "0", "a" * 63, "x-"]
)
def test_a_machine_name_is_lowercase_letters_digits_and_three_signs(name):
    machines.check_name(name)
    assert machines.account_name(name) == f"machine/{name}"
    assert machines.parse_account(f"machine/{name}") == name
    assert machines.is_machine_account(f"machine/{name}")


@pytest.mark.parametrize(
    "name",
    ["", "Laptop", "lap top", "a/b", "-laptop", ".laptop", "_x", "a" * 64, "é", "a\n"],
)
def test_any_other_machine_name_is_refused(name):
    with pytest.raises(ValueError):
        machines.check_name(name)
    assert machines.parse_account(f"machine/{name}") is None
    assert not machines.is_machine_account(f"machine/{name}")


@pytest.mark.parametrize(
    "name", [None, "", "machine", "machines/x", "module/acme/x", "ci/laptop"]
)
def test_other_accounts_are_not_machines(name):
    assert not machines.is_machine_account(name)


@pytest.mark.parametrize("name", ["machine/", "machine/A", "machine/a/b"])
def test_an_account_named_like_a_bad_machine_is_not_created(h, name):
    with pytest.raises(ValueError):
        h.service_account(name)


def test_a_machine_account_is_created_with_an_optional_owner(h):
    owner = h.user("ada")
    with as_service_account("engine"):
        owned = h.iam.create_service_account("machine/ada-laptop", owner_id=owner.id)
    assert owned.owner_id == owner.id
    assert h.service_account("machine/build-1").owner_id is None


def test_a_machine_key_expires_in_90_days_unless_told_otherwise(h):
    account = h.service_account("machine/laptop")
    key = h.admin("create_key", account.id).record
    assert key.expires_at is not None
    life = key.expires_at - datetime.now(UTC)
    assert timedelta(days=89) < life <= timedelta(days=90)

    asked = datetime.now(UTC) + timedelta(days=7)
    key = h.admin("create_key", account.id, expires_at=asked).record
    assert key.expires_at == asked


def test_a_machine_holds_its_own_keys_and_gets_its_nodes_subtree_only(h, iam):
    owner = h.user("ada")
    with as_service_account("engine"):
        account = iam.create_service_account("machine/laptop", owner_id=owner.id)
    attached = iam.store.list_attachments(principal_id=account.id)
    assert [a.policy_id for a in attached] == [roles.MACHINE]
    key = h.admin("create_key", account.id).record

    granted = iam.broker_permissions(account, key)

    (node,) = broker.node_subjects(account.id)
    assert node == f"abi.node.{modules.subject_token(account.id)}.>"
    # The "Always" set, its subtree, and IAM's key calls (its own keys: rotation).
    assert granted.publish == (
        *broker.ALWAYS_PUBLISH,
        node,
        "abi.iam.v1.list_keys",
        "abi.iam.v1.create_key",
        "abi.iam.v1.revoke_key",
    )
    assert granted.subscribe == (
        f"_INBOX.{key.key_id}.{broker.MODULE_INBOX_TOKEN}.>",
        node,
    )
    assert granted.services == ("iam",)
    assert granted.bus_topics == () and not granted.claim_checks
    assert granted.hosted_jobs == () and granted.job_triggers == ()
    # No hosting subjects: it is not a module.
    assert not any(s.startswith(("abi.agent.", "abi.mod.")) for s in granted.subscribe)
    assert not any(s.startswith("abi.svc.") for s in granted.publish)


def test_another_service_account_gets_no_node_subtree(h, iam):
    account = h.service_account("ci/build")
    key = h.admin("create_key", account.id).record
    granted = iam.broker_permissions(account, key)
    assert not any(
        s.startswith("abi.node.") for s in (*granted.publish, *granted.subscribe)
    )
