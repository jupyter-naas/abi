"""``secret:Use``: a first-party service hands a secret on for its user, who
may use it without reading it."""

from __future__ import annotations

import pytest
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.tests.authorization_contract import (
    contract_iam,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement
from naas_abi_core.services.secret.iam_catalog import CATALOG
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets

KEY = "MODEL_API_KEY"
VALUE = "value-that-stays-hidden"
RESOURCE = f"abi:secret:secret/{KEY}"


def _service() -> tuple[Secret, IAMHarness]:
    adapter = MemorySecrets()
    adapter.values[KEY] = VALUE
    iam = contract_iam()
    return wire(Secret([adapter]), iam), IAMHarness(iam)


def _may(h: IAMHarness, principal_id: str, *actions: str) -> None:
    h.grant(
        principal_id,
        statement("Allow", [f"secret:{a}" for a in actions], [RESOURCE]),
    )


def test_use_is_a_write_action_a_member_has_and_a_viewer_has_not():
    action = next(a for a in CATALOG.actions if a.name == "Use")
    assert action.level == "write"
    # In process only: no NATS subject sends the value to a remote caller.
    assert action.subjects == ()


def test_a_user_with_use_and_without_get_gives_the_secret_but_cannot_read_it():
    secrets, h = _service()
    alice = h.user("alice")
    _may(h, alice.id, "Use")
    with h.as_(actor="api", on_behalf_of=alice):
        assert secrets.use(KEY) == VALUE
        with pytest.raises(PermissionDeniedError):
            secrets.get(KEY)
        # A listing never shows the value either.
        assert secrets.list().get(KEY) is None


def test_a_user_without_use_is_refused():
    secrets, h = _service()
    alice, bob = h.user("alice"), h.user("bob")
    _may(h, alice.id, "Get")
    with h.as_(actor="api", on_behalf_of=alice), pytest.raises(PermissionDeniedError):
        # Reading is not using.
        secrets.use(KEY)
    with h.as_(actor="api", on_behalf_of=bob):
        # A key bob may not see answers as a missing one.
        assert secrets.use(KEY) is None


@pytest.mark.parametrize("actor", ["user", "ci-nightly", "engine-for-no-one"])
def test_an_actor_that_is_not_a_first_party_service_for_a_user_gets_nothing(actor):
    secrets, h = _service()
    alice = h.user("alice")
    _may(h, alice.id, "Use", "Get")
    if actor == "user":
        # The user, calling directly, holds Use: still nothing.
        with h.as_(alice):
            assert secrets.use(KEY) is None
    elif actor == "ci-nightly":
        account = h.service_account("ci-nightly")
        _may(h, account.id, "Use")
        with h.as_(actor="ci-nightly", on_behalf_of=alice):
            assert secrets.use(KEY) is None
    else:
        # The engine holds every secret action, but a grant is always for a user.
        with as_service_account("engine"):
            assert secrets.use(KEY) is None


def test_use_without_iam_still_needs_a_first_party_service_for_a_user():
    adapter = MemorySecrets()
    adapter.values[KEY] = VALUE
    assert Secret([adapter]).use(KEY) is None


class _NoRead(MemorySecrets):
    """A route that must not be read (a NATS client of the engine's own
    endpoint, whose owner would check ``Get``)."""

    def get(self, key, default=None):
        raise AssertionError("use read the route")


def test_a_view_with_use_in_gives_the_secret_of_the_engines_own_service():
    owner, h = _service()
    view = Secret([_NoRead()], use_in=owner)
    alice, bob = h.user("alice"), h.user("bob")
    _may(h, alice.id, "Use")
    with h.as_(actor="api", on_behalf_of=alice):
        assert view.use(KEY) == VALUE
    with h.as_(actor="api", on_behalf_of=bob):
        assert view.use(KEY) is None
    with h.as_(alice):
        # Only a first-party service for a user, as on the owner.
        assert view.use(KEY) is None


class _Events:
    def __init__(self) -> None:
        self.published: list = []

    def emit(self, event) -> None:
        self.published.append(event)


def test_a_use_that_gives_the_value_is_recorded_by_its_key_never_its_value():
    adapter = MemorySecrets()
    adapter.values[KEY] = VALUE
    iam, events = contract_iam(), _Events()
    secrets = wire(Secret([adapter]), iam, events=events)
    h = IAMHarness(iam)
    alice, bob = h.user("alice"), h.user("bob")
    _may(h, alice.id, "Use")
    with h.as_(actor="api", on_behalf_of=bob):
        assert secrets.use(KEY) is None  # refused: nothing recorded
    assert events.published == []
    with h.as_(actor="api", on_behalf_of=alice):
        assert secrets.use(KEY) == VALUE

    (used,) = events.published
    assert type(used).__name__ == "SecretUsed" and used.key == KEY
    assert VALUE not in used.model_dump_json()
