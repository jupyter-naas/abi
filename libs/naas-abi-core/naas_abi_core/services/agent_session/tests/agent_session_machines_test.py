"""Enrolled machines, in process: enrol codes, the enrolment, who sees a
machine, its removal, heartbeats and the audit events."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from naas_abi_proto.node import contract

from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.engine.nats_auth import parse_key
from naas_abi_core.services.agent_session.adapters.secondary.MachineStoreDocumentAdapter import (
    CODES,
    MACHINES,
    MachineStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    NAMESPACE,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    InvalidContentError,
    StoreConflict,
)
from naas_abi_core.services.agent_session.MachinePorts import (
    CODE_ALPHABET,
    EnrolCodeLimitError,
    EnrolRefusedError,
    MachineBusyError,
    MachineNotFoundError,
    MachineState,
    NodeFacts,
    code_digest,
    normalize_code,
)
from naas_abi_core.services.agent_session.MachineService import account_base
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    MachineEnrolled,
    MachineRemoved,
)
from naas_abi_core.services.agent_session.tests.machine_support import (
    FACTS,
    as_api,
    as_user,
    enrolled,
    machine_world,
)
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam import machines as machine_names
from naas_abi_core.services.iam.IAMPorts import KeyRefusedError, PermissionDeniedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.iam_harness import statement


@pytest.fixture
def world(tmp_path):
    return machine_world(tmp_path)


@pytest.fixture
def documents(tmp_path):
    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    yield DocumentService._for_engine(adapter)
    adapter.close()


@pytest.fixture
def stored_world(tmp_path, documents):
    """The machines in the Document Service, as the engine configures them."""
    store = MachineStoreDocumentAdapter()
    world = machine_world(tmp_path)
    store.wire_services(SimpleNamespace(document=documents))
    world.service.machines.store = store
    return world


def _all_values(documents: DocumentService) -> str:
    bound = documents.for_namespace(NAMESPACE)
    values = []
    for collection in bound.collections():
        for document in bound.iterate(collection):
            values.append(document.id)
            values.append(json.dumps(document.data, default=str))
    return "\n".join(values)


# -- codes ------------------------------------------------------------------------


def test_a_code_is_eight_characters_without_look_alikes_and_lasts_ten_minutes(world):
    with as_user(world.alice):
        code = world.service.machines.create_enrol_code()
    head, tail = code.code.split("-")
    assert len(head) == len(tail) == 4
    assert all(ch in CODE_ALPHABET for ch in head + tail)
    assert not set("01258BILOSZ") & set(CODE_ALPHABET)
    now = world.service.clock.now()
    assert timedelta(minutes=9) < code.expires_at - now <= timedelta(minutes=10)


def test_a_code_is_read_in_any_case_with_or_without_its_dash():
    assert normalize_code("acde-fghj") == "ACDEFGHJ"
    assert normalize_code(" ACDE FGHJ ") == "ACDEFGHJ"
    assert normalize_code("ACDE-FGH0") is None  # 0 is no code character
    assert normalize_code("ACDE-FGHJK") is None
    assert code_digest("acde-fghj") == hashlib.sha256(b"ACDEFGHJ").hexdigest()


def test_at_most_five_codes_are_open_for_a_user(tmp_path):
    clock = FakeClock()
    world = machine_world(tmp_path, clock=clock)
    with as_user(world.alice):
        for _ in range(5):
            world.service.machines.create_enrol_code()
        with pytest.raises(EnrolCodeLimitError):
            world.service.machines.create_enrol_code()
    with as_user(world.bob):
        world.service.machines.create_enrol_code()  # each user's own five
    clock.advance(601)
    with as_user(world.alice):
        world.service.machines.create_enrol_code()  # the expired ones are gone
    assert len(world.service.machines.store.codes_of(world.alice.id)) == 1


def test_a_service_account_makes_no_code(world):
    account = world.h.service_account("module/default/people")
    with (
        use_call_context(world.h.context(account)),
        pytest.raises(PermissionDeniedError),
    ):
        world.service.machines.create_enrol_code()


def test_a_user_denied_enrol_machine_makes_no_code(world):
    world.h.grant(
        world.alice.id, statement("Deny", ["agent_session:EnrolMachine"], ["*"])
    )
    with as_user(world.alice), pytest.raises(PermissionDeniedError):
        world.service.machines.create_enrol_code()


# -- enrolment --------------------------------------------------------------------


def test_the_enrolment_makes_the_machine_its_account_with_owner_and_one_key(world):
    enrolment = enrolled(world, world.alice)
    machine = enrolment.machine
    assert machine.owner == world.alice.id
    assert machine.name == "Ada's laptop"
    assert (machine.os, machine.arch, machine.node_version) == (
        "linux",
        "x86_64",
        "1.0.0",
    )
    assert machine.state == MachineState.ACTIVE
    assert machine.account_name.startswith("machine/ada-s-laptop-")
    assert machine_names.is_machine_account(machine.account_name)
    with as_service_account("engine"):
        account = world.iam.get_principal(machine.account_id)
        keys = world.iam.list_keys(machine.account_id)
    assert account.name == machine.account_name
    assert account.owner_id == world.alice.id
    assert [k.key_id for k in keys] == [enrolment.key_id]
    assert enrolment.key.startswith("abi_sk_")
    principal, key = world.iam.authenticate_key(enrolment.key)
    assert principal.id == machine.account_id and key.key_id == enrolment.key_id
    assert machine.subject_prefix == contract.prefix(machine.subject_token)
    assert world.service.machines.store.codes_of(world.alice.id) == []


def test_each_account_name_is_new_for_the_same_machine_name(world):
    names = {enrolled(world, world.alice).machine.account_name for _ in range(3)}
    assert len(names) == 3


def test_an_account_name_comes_from_any_machine_name():
    assert account_base("Ada's MacBook Pro") == "ada-s-macbook-pro"
    assert account_base("___") == "machine"
    assert len(account_base("x" * 300)) == 40


@pytest.mark.parametrize("case", ["wrong", "used", "expired", "malformed"])
def test_a_wrong_used_or_expired_code_gets_the_same_answer(tmp_path, case):
    clock = FakeClock()
    world = machine_world(tmp_path, clock=clock)
    with as_user(world.alice):
        code = world.service.machines.create_enrol_code().code
    if case == "wrong":
        code = "ACDE-ACDE" if code != "ACDE-ACDE" else "ACDE-ACDF"
    elif case == "used":
        with as_api():
            world.service.machines.enrol(code, **FACTS)
    elif case == "expired":
        clock.advance(601)
    else:
        code = "not a code"
    with as_api(), pytest.raises(EnrolRefusedError) as refused:
        world.service.machines.enrol(code, **FACTS)
    assert str(refused.value) == EnrolRefusedError.MESSAGE
    assert refused.value.status == 400


def test_two_enrolments_with_one_code_make_one_machine(world):
    with as_user(world.alice):
        code = world.service.machines.create_enrol_code().code
    digest = code_digest(code)
    stored = world.service.machines.store.get_code(digest)
    # Another enrolment used it between this one's read and its write.
    world.service.machines.store.put_code(stored.but(used_at=stored.created_at))
    original = world.service.machines.store.get_code
    world.service.machines.store.get_code = lambda d: stored  # the stale read
    try:
        with as_api(), pytest.raises(EnrolRefusedError):
            world.service.machines.enrol(code, **FACTS)
    finally:
        world.service.machines.store.get_code = original
    assert world.service.machines.store.list_machines().items == []


def test_only_a_first_party_caller_enrols(world):
    with as_user(world.alice):
        code = world.service.machines.create_enrol_code().code
    for context in (
        world.h.context(world.h.service_account("module/default/people")),
        world.h.context(world.alice),
    ):
        with use_call_context(context), pytest.raises(PermissionDeniedError):
            world.service.machines.enrol(code, **FACTS)
    with as_api():
        world.service.machines.enrol(code, **FACTS)  # the code was not used


def test_the_facts_of_a_machine_are_bounded(world):
    with as_user(world.alice):
        code = world.service.machines.create_enrol_code().code
    with as_api(), pytest.raises(InvalidContentError):
        world.service.machines.enrol(code, **{**FACTS, "os": "x" * 65})
    with as_api(), pytest.raises(InvalidContentError):
        world.service.machines.enrol(code, **{**FACTS, "name": ""})


def test_no_code_and_no_key_is_stored_in_clear(stored_world, documents):
    world = stored_world
    with as_user(world.alice):
        open_code = world.service.machines.create_enrol_code().code
    enrolment = enrolled(world, world.alice)
    stored = _all_values(documents)
    assert enrolment.key not in stored
    # The secret is base64url: it can hold "_", so take all that follows the key id.
    assert parse_key(enrolment.key)[2] not in stored
    for code in (open_code, open_code.replace("-", "")):
        assert code not in stored
    assert code_digest(open_code) in stored
    machines = documents.for_namespace(NAMESPACE)
    assert set(machines.collections()) >= {MACHINES, CODES}


# -- who sees a machine -----------------------------------------------------------


def test_another_user_gets_not_found_and_lists_nothing(world):
    machine = enrolled(world, world.alice).machine
    with as_user(world.bob):
        with pytest.raises(MachineNotFoundError):
            world.service.machines.get(machine.id)
        with pytest.raises(MachineNotFoundError):
            world.service.machines.remove(machine.id)
        assert world.service.machines.list().items == []
        assert world.service.machines.list_all().items == []  # an admin's only
    with as_user(world.alice):
        assert world.service.machines.get(machine.id).id == machine.id
        assert [m.id for m in world.service.machines.list().items] == [machine.id]
    with as_user(world.alice), pytest.raises(MachineNotFoundError):
        world.service.machines.get("no-such-machine")


def test_the_platform_admin_lists_every_machine_and_enrols_only_its_own(world):
    alices = enrolled(world, world.alice).machine
    bobs = enrolled(world, world.bob).machine
    admins = enrolled(world, world.admin).machine
    with as_user(world.admin):
        listed = world.service.machines.list_all().items
        assert {m.id for m in listed} == {alices.id, bobs.id, admins.id}
        assert [m.id for m in world.service.machines.list().items] == [admins.id]
        assert world.service.machines.get(alices.id).owner == world.alice.id
    # There is no owner to name: the admin's code enrols the admin's machine.
    assert admins.owner == world.admin.id


# -- removal ----------------------------------------------------------------------


def test_removal_revokes_every_key_suspends_the_account_and_tells_iam(world):
    enrolment = enrolled(world, world.alice)
    machine = enrolment.machine
    with as_service_account("engine"):
        second = world.iam.create_key(machine.account_id)
    changes: list[int] = []
    world.iam.add_change_listener(changes.append)
    with as_user(world.alice):
        removed = world.service.machines.remove(machine.id)
    assert removed.state == MachineState.REMOVED and removed.removed_at is not None
    assert changes  # the change notice the connection warden acts on
    with as_service_account("engine"):
        keys = world.iam.list_keys(machine.account_id)
        account = world.iam.get_principal(machine.account_id)
    assert {k.key_id for k in keys} == {enrolment.key_id, second.record.key_id}
    assert all(k.revoked_at is not None for k in keys)
    assert account.status == "suspended"
    for value in (enrolment.key, second.value):
        with pytest.raises(KeyRefusedError):
            world.iam.authenticate_key(value)
    with as_user(world.alice):
        assert world.service.machines.list().items == []
        listed = world.service.machines.list(include_removed=True).items
        assert [m.state for m in listed] == [MachineState.REMOVED]
        assert world.service.machines.remove(machine.id).state == MachineState.REMOVED


def test_removal_suspends_the_account_before_it_revokes_the_keys(world):
    # Suspended first, the account makes no new key while its keys are revoked.
    machine = enrolled(world, world.alice).machine
    order: list[str] = []
    suspend, revoke = world.iam.suspend_principal, world.iam.revoke_key

    def suspending(principal_id, *args, **kwargs):
        order.append("suspend")
        return suspend(principal_id, *args, **kwargs)

    def revoking(principal_id, key_id, *args, **kwargs):
        order.append("revoke")
        return revoke(principal_id, key_id, *args, **kwargs)

    world.iam.suspend_principal = suspending  # type: ignore[method-assign]
    world.iam.revoke_key = revoking  # type: ignore[method-assign]
    with as_user(world.alice):
        world.service.machines.remove(machine.id)
    assert order == ["suspend", "revoke"]
    # A suspended machine makes no key of its own.
    context = world.h.context(world.iam._get_principal(machine.account_id))
    with (
        use_call_context(context),
        pytest.raises(Exception, match="(?i)suspended|denied|not found"),
    ):
        world.iam.create_key(machine.account_id)


def test_a_removal_that_keeps_losing_its_write_says_so_and_ends_next_time(world):
    enrolment = enrolled(world, world.alice)
    machine = enrolment.machine
    store = world.service.machines.store
    put = store.put_machine

    def conflicting(_machine):
        raise StoreConflict("another write")

    store.put_machine = conflicting
    with as_user(world.alice), pytest.raises(MachineBusyError):
        world.service.machines.remove(machine.id)
    assert world.events.of(MachineRemoved) == []
    with pytest.raises(KeyRefusedError):  # the account is cut off already
        world.iam.authenticate_key(enrolment.key)
    store.put_machine = put
    with as_user(world.alice):
        assert world.service.machines.remove(machine.id).state == MachineState.REMOVED
    assert len(world.events.of(MachineRemoved)) == 1


def test_the_platform_admin_removes_a_machine(world):
    machine = enrolled(world, world.alice).machine
    with as_user(world.admin):
        assert world.service.machines.remove(machine.id).state == MachineState.REMOVED


def test_enrol_and_remove_are_audit_events(world):
    machine = enrolled(world, world.alice).machine
    with as_user(world.alice):
        world.service.machines.remove(machine.id)
    (enrolled_event,) = world.events.of(MachineEnrolled)
    assert enrolled_event.user == world.alice.id
    assert enrolled_event.machine_id == machine.id
    assert enrolled_event.account_name == machine.account_name
    (removed_event,) = world.events.of(MachineRemoved)
    assert (removed_event.user, removed_event.owner, removed_event.machine_id) == (
        world.alice.id,
        world.alice.id,
        machine.id,
    )


# -- heartbeats -------------------------------------------------------------------


def test_a_heartbeat_makes_a_machine_online_for_thirty_seconds(tmp_path):
    clock = FakeClock()
    world = machine_world(tmp_path, clock=clock)
    ticks = [1000.0]
    world.service.machines._monotonic = lambda: ticks[0]
    machine = enrolled(world, world.alice).machine
    with as_user(world.alice):
        assert world.service.machines.get(machine.id).online is False
    facts = NodeFacts(
        os="darwin", arch="arm64", node_version="1.1.0", direct_allowed=True
    )
    world.service.machines.heartbeat(machine.subject_token, facts)
    with as_user(world.alice):
        seen = world.service.machines.get(machine.id)
    assert seen.online is True
    assert (seen.os, seen.arch, seen.node_version, seen.direct_allowed) == (
        "darwin",
        "arm64",
        "1.1.0",
        True,
    )
    assert seen.last_seen_at == clock.now()
    ticks[0] += contract.OFFLINE_SECONDS
    with as_user(world.alice):
        assert world.service.machines.get(machine.id).online is False


def test_heard_from_reads_the_heartbeats_in_memory_only(tmp_path):
    """The machine transport's check, on the runner's loop: no store read."""
    world = machine_world(tmp_path)
    machines = world.service.machines
    ticks = [1000.0]
    machines._monotonic = lambda: ticks[0]
    machine = enrolled(world, world.alice).machine
    assert machines.heard_from(machine.id) is False
    machines.heartbeat(machine.subject_token, NodeFacts(os="linux"))

    def no_read(machine_id: str) -> None:
        raise AssertionError("heard_from read the store")

    store_read, machines.store.get_machine = machines.store.get_machine, no_read
    try:
        assert machines.heard_from(machine.id) is True
        ticks[0] += contract.OFFLINE_SECONDS
        assert machines.heard_from(machine.id) is False
        ticks[0] -= contract.OFFLINE_SECONDS
        assert machines.heard_from("unknown") is False
    finally:
        machines.store.get_machine = store_read
    with as_user(world.alice):
        machines.remove(machine.id)
    assert machines.heard_from(machine.id) is False  # a removal forgets it


def test_last_seen_is_written_at_most_once_a_minute(tmp_path):
    clock = FakeClock()
    world = machine_world(tmp_path, clock=clock)
    machine = enrolled(world, world.alice).machine
    facts = NodeFacts(os="linux", arch="x86_64", node_version="1.0.0")
    first = world.service.machines.heartbeat(machine.subject_token, facts)
    writes = first.version
    for _ in range(5):
        clock.advance(10)
        world.service.machines.heartbeat(machine.subject_token, facts)
    assert world.service.machines.store.get_machine(machine.id).version == writes
    clock.advance(10)  # a minute after the last write
    world.service.machines.heartbeat(machine.subject_token, facts)
    stored = world.service.machines.store.get_machine(machine.id)
    assert stored.version == writes + 1
    assert stored.last_seen_at == clock.now()


def test_a_heartbeat_with_empty_facts_keeps_the_known_ones(world):
    machine = enrolled(world, world.alice).machine  # linux, x86_64, 1.0.0
    beat = world.service.machines.heartbeat(machine.subject_token, NodeFacts())
    assert beat is not None
    assert (beat.os, beat.arch, beat.node_version) == ("linux", "x86_64", "1.0.0")
    newer = NodeFacts(node_version="1.2.0", direct_allowed=True)
    beat = world.service.machines.heartbeat(machine.subject_token, newer)
    assert (beat.os, beat.node_version, beat.direct_allowed) == ("linux", "1.2.0", True)


def test_a_heartbeat_of_a_removed_or_unknown_machine_does_nothing(world):
    machine = enrolled(world, world.alice).machine
    with as_user(world.alice):
        world.service.machines.remove(machine.id)
    facts = NodeFacts(os="linux")
    assert world.service.machines.heartbeat(machine.subject_token, facts) is None
    assert world.service.machines.heartbeat("UNKNOWN", facts) is None
    with as_user(world.alice):
        assert world.service.machines.get(machine.id).online is False


# -- the machine's own keys (builtin.machine) ------------------------------------


def test_a_machine_key_lasts_ninety_days_at_most(world):
    # A machine makes its own keys: a stolen one must not mint a key that
    # outlives the rotation.
    machine = enrolled(world, world.alice).machine
    iam: IAMService = world.iam
    context = world.h.context(iam._get_principal(machine.account_id))
    now = datetime.now(UTC)
    with use_call_context(context):
        for days in (91, 36500):
            with pytest.raises(ValueError, match="90 days at most"):
                iam.create_key(
                    machine.account_id, expires_at=now + timedelta(days=days)
                )
        asked = now + timedelta(days=89)
        assert (
            iam.create_key(machine.account_id, expires_at=asked).record.expires_at
            == asked
        )
        default = iam.create_key(machine.account_id).record.expires_at
    assert default is not None
    assert default - now <= timedelta(days=90, minutes=1)
    # The engine itself, an operator's path, is held to the same limit.
    with (
        as_service_account("engine"),
        pytest.raises(ValueError, match="90 days at most"),
    ):
        iam.create_key(machine.account_id, expires_at=now + timedelta(days=365))


def test_a_machine_rotates_its_own_key_and_touches_no_other_accounts_keys(world):
    ours = enrolled(world, world.alice)
    theirs = enrolled(world, world.bob)
    iam: IAMService = world.iam
    machine = ours.machine
    context = world.h.context(iam._get_principal(machine.account_id))
    with use_call_context(context):
        new = iam.create_key(machine.account_id)
        assert {k.key_id for k in iam.list_keys(machine.account_id)} == {
            ours.key_id,
            new.record.key_id,
        }
        iam.revoke_key(machine.account_id, ours.key_id)
        other = theirs.machine.account_id
        assert iam.list_keys(other) == []
        with pytest.raises(Exception, match="(?i)not found|denied"):
            iam.create_key(other)
        with pytest.raises(Exception, match="(?i)not found|denied"):
            iam.revoke_key(other, theirs.key_id)
        with pytest.raises(Exception, match="(?i)not found|denied"):
            iam.create_service_account("machine/another-one")
    principal, _ = iam.authenticate_key(new.value)
    assert principal.id == machine.account_id
    with pytest.raises(KeyRefusedError):  # the old key is revoked
        iam.authenticate_key(ours.key)
