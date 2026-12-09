"""IAM records the changes it makes for others itself (#1868): a user created,
refreshed or linked (``iam:PrincipalChange``), tokens revoked
(``iam:TokenRevocation``), a manifest submitted (``iam:ManifestSubmitted``).
Once made, never on a refusal, never with an email or a policy."""

from __future__ import annotations

from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.context import with_event_service_override
from naas_abi_core.services.iam import own_events
from naas_abi_core.services.iam.IAMPorts import (
    IAMNotFoundError,
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.IAMService import LEGACY_NEXUS_ISSUER, IAMService
from naas_abi_core.services.iam.ontologies.modules.IAMChangeEventOntology import (
    PrincipalChange,
)
from naas_abi_core.services.iam.ontologies.modules.IAMEventOntology import (
    ManifestSubmitted,
    TokenRevocation,
)
from naas_abi_core.services.iam.tests.iam_harness import document, statement

ISSUER = "https://idp.example"
MANIFEST = document(
    statement(
        "Allow",
        ["triple_store:Query"],
        ["abi:triple_store:graph/${module.id}-*"],
        sid="OwnGraphs",
    )
)


class _Events:
    def __init__(self) -> None:
        self.emitted: list[Any] = []

    def emit(self, event: Any) -> None:
        self.emitted.append(event)

    def of(self, kind: type) -> list[Any]:
        return [e for e in self.emitted if isinstance(e, kind)]


@pytest.fixture
def events(iam: IAMService) -> _Events:
    recorded = _Events()
    iam.events = recorded
    return recorded


# -- users ------------------------------------------------------------------------


def test_a_user_created_on_first_sign_in_is_recorded(h, events):
    bob = h.user("bob", provider="acme-idp", email="bob@example.com")

    (event,) = events.of(PrincipalChange)
    assert event.operation == "create_user"
    assert event.phase == "succeeded"
    assert event.target_service == "iam"
    assert event.resource_id == bob.id
    assert event.detail == "provider acme-idp"
    assert "bob@example.com" not in str(event.model_dump())


def test_a_sign_in_that_changes_nothing_records_nothing(h, events):
    bob = h.user("bob", provider="acme-idp", email="bob@example.com")
    events.emitted.clear()

    again = h.user("bob", provider="acme-idp", email="bob@example.com")

    assert again.id == bob.id
    assert events.of(PrincipalChange) == []


def test_a_refreshed_profile_is_recorded(h, events):
    bob = h.user("bob", provider="acme-idp", email="bob@example.com")
    events.emitted.clear()

    h.user("bob", provider="acme-idp", email="robert@example.com")

    (event,) = events.of(PrincipalChange)
    assert event.operation == "update_user"
    assert event.resource_id == bob.id


def test_a_linked_identity_is_recorded(h, iam, events):
    with as_service_account("engine"):
        legacy = iam.ensure_user(LEGACY_NEXUS_ISSUER, "user-0123456789ab")
    events.emitted.clear()

    with as_service_account("engine"):
        iam.link_user(legacy.id, ISSUER, "sub-1", provider="acme-idp")

    (event,) = events.of(PrincipalChange)
    assert event.operation == "link_user"
    assert event.resource_id == legacy.id
    assert event.detail == "provider acme-idp"


def test_a_refused_link_records_nothing(h, iam, events):
    bob = h.user("bob")
    events.emitted.clear()

    with h.as_(bob), pytest.raises((IAMNotFoundError, PermissionDeniedError)):
        iam.link_user(bob.id, ISSUER, "sub-2")

    assert events.of(PrincipalChange) == []


# -- tokens -----------------------------------------------------------------------


def test_revoked_tokens_are_recorded(h, iam, events):
    bob = h.user("bob")
    events.emitted.clear()

    with h.as_(actor="api", on_behalf_of=bob):
        iam.revoke_tokens(bob.id, include_keys=True)

    (event,) = events.of(TokenRevocation)
    assert event.principal_id == bob.id
    assert event.include_keys is True
    assert event.keys_revoked == 0


def test_revoked_keys_are_counted(h, iam, events):
    account = h.service_account("module/acme/people")
    h.admin("create_key", account.id, description="dev")
    events.emitted.clear()

    h.admin("revoke_tokens", account.id, include_keys=True)

    (event,) = events.of(TokenRevocation)
    assert event.keys_revoked == 1


def test_a_refused_revocation_records_nothing(h, iam, events):
    bob, alice = h.user("bob"), h.user("alice")
    events.emitted.clear()

    with (
        h.as_(bob),
        pytest.raises((IAMNotFoundError, PermissionDeniedError, ResourceNotFoundError)),
    ):
        iam.revoke_tokens(alice.id)

    assert events.of(TokenRevocation) == []


# -- manifests --------------------------------------------------------------------


def _submit(h, account):
    with h.as_(account):
        return h.iam.submit_manifest("people", "acme", MANIFEST)


def test_a_new_manifest_is_recorded_pending(h, events):
    account = h.service_account("module/acme/people")

    submitted = _submit(h, account)

    (event,) = events.of(ManifestSubmitted)
    assert event.principal_id == account.id
    assert event.module_id == "people"
    assert event.project == "acme"
    assert event.manifest_sha256 == submitted.manifest.sha256
    assert event.manifest_status == "pending"
    assert "OwnGraphs" not in str(event.model_dump())  # never the policy


def test_a_manifest_already_decided_is_not_recorded_again(h, events):
    account = h.service_account("module/acme/people")
    _submit(h, account)
    h.admin("approve_manifest", account.id)
    events.emitted.clear()

    again = _submit(h, account)

    assert again.manifest.status == "approved" and not again.approved_now
    assert events.of(ManifestSubmitted) == []


def test_an_auto_approved_manifest_is_recorded_approved(h, iam, events):
    iam.auto_approve = True
    account = h.service_account("module/acme/people")

    _submit(h, account)

    (event,) = events.of(ManifestSubmitted)
    assert event.manifest_status == "approved"


# -- where the events go ----------------------------------------------------------


def test_without_an_emitter_the_events_go_to_the_process_event_service(h, iam):
    recorded = _Events()
    iam.events = None
    with with_event_service_override(recorded):  # type: ignore[arg-type]
        bob = h.user("carol")
    (event,) = recorded.of(PrincipalChange)
    assert event.resource_id == bob.id


def test_a_failing_event_log_does_not_fail_the_change(h, iam):
    class _Broken:
        def emit(self, event: Any) -> None:
            raise RuntimeError("event log down")

    iam.events = _Broken()
    bob = h.user("dave")
    assert iam.store.find_user(ISSUER, "dave").id == bob.id


def test_nothing_is_built_when_there_is_nowhere_to_send():
    def build() -> Any:
        raise AssertionError("built for nobody")

    with with_event_service_override(None):
        own_events.emit(None, build)
