"""Enrolled machines: enrol codes, enrolment, the list, removal, heartbeats.

``AgentSessionService.machines``. Every operation is checked with IAM
(``iam_catalog.py``, type ``machine``), with the service's own guard. See
``AGENTS.md``, "Enrolled machines".
"""

from __future__ import annotations

import re
import secrets
import string
import threading
import time
from collections.abc import Callable
from datetime import timedelta

from naas_abi_proto.node import contract

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    ANONYMOUS_PRINCIPAL,
    call_subject,
    current_call_context,
    vouched_by_first_party,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Clock,
    InvalidContentError,
    StoreConflict,
    SystemClock,
)
from naas_abi_core.services.agent_session.iam_catalog import CATALOG, MACHINE
from naas_abi_core.services.agent_session.MachinePorts import (
    CODE_SECONDS,
    MAX_FACT,
    MAX_NAME,
    MAX_OPEN_CODES,
    EnrolCode,
    EnrolCodeLimitError,
    Enrolment,
    EnrolRefusedError,
    Machine,
    MachineAccount,
    MachineAccounts,
    MachineBusyError,
    MachineNotFoundError,
    MachinePage,
    Machines,
    MachineState,
    MachineStore,
    NodeFacts,
    StoredCodeNotFound,
    StoredEnrolCode,
    StoredMachineNotFound,
    code_digest,
    new_code,
)
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AllMachinesListed,
    MachineEnrolled,
    MachineRemoved,
)
from naas_abi_core.services.iam import machines as machine_names
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.modules import subject_token

# The account name: the user's name made fit (``machines.MACHINE_NAME``), then
# ``-<suffix>``, unique for the deployment.
_SUFFIX_ALPHABET = string.ascii_lowercase + string.digits
_SUFFIX_LENGTH = 6
_BASE_LENGTH = 40
_NAME_TRIES = 5
# How many times a removal writes the record before it gives up (MachineBusyError).
REMOVE_ATTEMPTS = 5
_UNFIT = re.compile(r"[^a-z0-9._-]+")


def account_base(name: str) -> str:
    """The user's machine name as the start of an account name."""
    base = _UNFIT.sub("-", (name or "").lower()).strip("-._")[:_BASE_LENGTH]
    return base.strip("-._") or "machine"


def _fact(value: str, field: str, limit: int = MAX_FACT) -> str:
    value = (value or "").strip()
    if len(value) > limit or any(ord(ch) < 32 for ch in value):
        raise InvalidContentError(f"{field}: at most {limit} printable characters")
    return value


class MachineService(Machines):
    """The machines of ``agent_session``, on the serving engine."""

    def __init__(
        self,
        *,
        store: MachineStore,
        accounts: MachineAccounts,
        guard: ServiceGuard,
        emit: Callable[[object], None],
        clock: Clock | None = None,
        new_id: Callable[[], str] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.store, self.accounts, self._guard = store, accounts, guard
        self._emit = emit
        self.clock = clock or SystemClock()
        self._new_id = new_id or (lambda: secrets.token_hex(16))
        self._monotonic = monotonic
        # machine id -> the monotonic time of its last heartbeat (this engine's)
        self._heartbeats: dict[str, float] = {}
        self._lock = threading.Lock()
        # Called after each heartbeat of an active machine (the service checks
        # the node's open sessions).
        self.on_heartbeat: Callable[[Machine, NodeFacts], None] | None = None

    # -- who ----------------------------------------------------------------------

    @staticmethod
    def _principal() -> str:
        return call_subject() or ANONYMOUS_PRINCIPAL.id

    def _check(self, action: str, machine_id: str) -> Machine:
        try:
            machine = self.store.get_machine(machine_id)
        except StoredMachineNotFound:
            raise MachineNotFoundError(machine_id) from None
        self._guard.require(
            action,
            MACHINE,
            [machine.owner, machine.id],
            not_found=lambda: MachineNotFoundError(machine_id),
        )
        return self._with_online(machine)

    def _with_online(self, machine: Machine) -> Machine:
        with self._lock:
            seen = self._heartbeats.get(machine.id)
        online = (
            machine.state == MachineState.ACTIVE
            and seen is not None
            and self._monotonic() - seen < contract.OFFLINE_SECONDS
        )
        return machine.but(online=online)

    def heard_from(self, machine_id: str) -> bool:
        """Whether a heartbeat of the machine came in the last 30 seconds, from
        memory only (no store read): a removal forgets the machine's
        heartbeats, and a heartbeat counts for an active machine only."""
        with self._lock:
            seen = self._heartbeats.get(machine_id)
        return seen is not None and self._monotonic() - seen < contract.OFFLINE_SECONDS

    def online(self, machine_id: str) -> bool:
        """Whether a heartbeat of the machine came in the last 30 seconds."""
        try:
            return self._with_online(self.store.get_machine(machine_id)).online
        except StoredMachineNotFound:
            return False

    # -- codes and enrolment --------------------------------------------------------

    def create_enrol_code(self) -> EnrolCode:
        """A code for the caller's next machine: single use, 10 minutes, at most
        5 open at a time. The caller is a person (a service account enrols no
        machine), and its own machine's owner: no one makes a code for
        another."""
        context = current_call_context()
        owner = self._principal()
        if context.user is None:
            raise PermissionDeniedError(
                CATALOG.qualified("EnrolMachine"),
                f"agent_session:machine/{owner}/-",
                message="Only a person enrols a machine",
            )
        self._guard.require(
            "EnrolMachine",
            MACHINE,
            [owner, "-"],
            not_found=lambda: MachineNotFoundError("-"),
        )
        now = self.clock.now()
        open_codes = 0
        for stored in self.store.codes_of(owner):
            if stored.open(now):
                open_codes += 1
            else:
                self.store.delete_code(stored)  # used or expired: of no use now
        if open_codes >= MAX_OPEN_CODES:
            raise EnrolCodeLimitError(
                f"At most {MAX_OPEN_CODES} enrol codes are open at a time: "
                "use one, or wait until one expires"
            )
        expires_at = now + timedelta(seconds=CODE_SECONDS)
        while True:
            code = new_code()
            digest = code_digest(code)
            assert digest is not None
            try:
                self.store.create_code(
                    StoredEnrolCode(
                        digest=digest,
                        owner=owner,
                        created_at=now,
                        expires_at=expires_at,
                    )
                )
            except StoreConflict:
                continue  # the same code is open for someone: draw again
            return EnrolCode(code=code, expires_at=expires_at)

    def enrol(
        self, code: str, *, name: str, os: str, arch: str, node_version: str
    ) -> Enrolment:
        """Use the code up (one compare-and-set write), then, as the engine,
        make the account ``machine/<name>-<suffix>`` owned by the code's owner,
        its key and the machine. A code that is wrong, used or expired gets
        the same answer, ``EnrolRefusedError``."""
        if not vouched_by_first_party():
            raise PermissionDeniedError(
                CATALOG.qualified("EnrolMachine"),
                "agent_session:machine/-",
                message="Machines enrol through Nexus",
            )
        name = _fact(name, "name", MAX_NAME)
        facts = (
            _fact(os, "os"),
            _fact(arch, "arch"),
            _fact(node_version, "node_version"),
        )
        if not name:
            raise InvalidContentError("A machine has a name")
        now = self.clock.now()
        digest = code_digest(code)
        if digest is None:
            raise EnrolRefusedError()
        try:
            stored = self.store.get_code(digest)
        except StoredCodeNotFound:
            raise EnrolRefusedError() from None
        if not stored.open(now):
            raise EnrolRefusedError()
        try:
            stored = self.store.put_code(stored.but(used_at=now))
        except StoreConflict:
            raise EnrolRefusedError() from None  # another enrol used it first
        account = self._create_account(name, stored.owner)
        try:
            key = self.accounts.create_key(account.id)
            machine = self.store.create_machine(
                Machine(
                    id=self._new_id(),
                    owner=stored.owner,
                    name=name,
                    account_id=account.id,
                    account_name=account.name,
                    subject_token=subject_token(account.id),
                    os=facts[0],
                    arch=facts[1],
                    node_version=facts[2],
                    created_at=now,
                )
            )
        except BaseException:
            self.accounts.remove_account(account.id)
            raise
        self.store.delete_code(stored)
        self._emit(
            MachineEnrolled(
                user=stored.owner,
                machine_id=machine.id,
                account_name=machine.account_name,
            )
        )
        return Enrolment(key=key.value, key_id=key.key_id, machine=machine)

    def _create_account(self, name: str, owner: str) -> MachineAccount:
        base = account_base(name)
        for _ in range(_NAME_TRIES):
            suffix = "".join(
                secrets.choice(_SUFFIX_ALPHABET) for _ in range(_SUFFIX_LENGTH)
            )
            account_name = f"{base}-{suffix}"
            machine_names.check_name(account_name)
            try:
                return self.accounts.create_account(account_name, owner)
            except ValueError:
                continue  # taken: draw another suffix
        raise RuntimeError("Could not find a free machine account name")

    # -- reads ----------------------------------------------------------------------

    def _page(
        self,
        action: str,
        owner: str | None,
        cursor: str | None,
        limit: int,
        include_removed: bool,
    ) -> MachinePage:
        page = self.store.list_machines(
            owner=owner,
            state=None if include_removed else MachineState.ACTIVE,
            cursor=cursor,
            limit=max(1, min(limit, 500)),
        )
        items = self._guard.filter(
            action, MACHINE, page.items, lambda m: [m.owner, m.id]
        )
        return MachinePage(
            items=[self._with_online(m) for m in items], cursor=page.cursor
        )

    def list(
        self,
        *,
        cursor: str | None = None,
        limit: int = 50,
        include_removed: bool = False,
    ) -> MachinePage:
        return self._page(
            "ListMachines", self._principal(), cursor, limit, include_removed
        )

    def list_all(
        self,
        *,
        cursor: str | None = None,
        limit: int = 50,
        include_removed: bool = False,
    ) -> MachinePage:
        page = self._page("ListAllMachines", None, cursor, limit, include_removed)
        if page.items:
            # An administrator read every person's machines: how many, not which.
            self._emit(
                AllMachinesListed(
                    user=call_subject(),
                    include_removed=include_removed,
                    count=len(page.items),
                )
            )
        return page

    def get(self, machine_id: str) -> Machine:
        return self._check("GetMachine", machine_id)

    # -- removal --------------------------------------------------------------------

    def remove(self, machine_id: str) -> Machine:
        """Its owner, or a platform admin. Revokes every key of its account and
        suspends it (IAM's change notice: the warden cuts the node off within
        seconds), then marks it removed. Can be done again: a removal that
        stopped half-way ends the next time."""
        machine = self._check("RemoveMachine", machine_id)
        self.accounts.remove_account(machine.account_id)
        if machine.state == MachineState.REMOVED:
            return machine
        for _ in range(REMOVE_ATTEMPTS):
            try:
                removed = self.store.put_machine(
                    machine.but(
                        state=MachineState.REMOVED,
                        removed_at=self.clock.now(),
                        online=False,
                    )
                )
                break
            except StoreConflict:
                machine = self.store.get_machine(machine_id)  # a heartbeat wrote
                if machine.state == MachineState.REMOVED:
                    return machine.but(online=False)
        else:
            # The account is cut off already; the record says so at the next try.
            raise MachineBusyError(
                f"Machine {machine_id} changed while it was removed: remove it again"
            )
        with self._lock:
            self._heartbeats.pop(machine_id, None)
        self._emit(
            MachineRemoved(
                user=self._principal(),
                machine_id=machine.id,
                owner=machine.owner,
                account_name=machine.account_name,
            )
        )
        return removed.but(online=False)

    # -- heartbeats (the serving engine's NATS primary) ------------------------------

    def heartbeat(self, token: str, facts: NodeFacts) -> Machine | None:
        """A node's heartbeat on ``abi.node.<token>.heartbeat``: only that
        node's account publishes there (the broker). Marks the machine online
        and writes its facts, and ``last_seen_at`` at most once a minute. None
        for a token of no active machine."""
        machine = self._record_heartbeat(token, facts)
        hook = self.on_heartbeat
        if machine is not None and hook is not None:
            try:
                hook(machine, facts)
            except Exception:  # noqa: BLE001 - a heartbeat stays recorded
                logger.opt(exception=True).warning(
                    f"Machine {machine.id}: its open sessions could not be checked"
                )
        return machine

    def _record_heartbeat(self, token: str, facts: NodeFacts) -> Machine | None:
        machine = self.store.find_by_token(token)
        if machine is None or machine.state != MachineState.ACTIVE:
            return None
        with self._lock:
            self._heartbeats[machine.id] = self._monotonic()
        try:
            # A fact the node leaves empty keeps the value it has (from its
            # enrolment, or an earlier heartbeat).
            values = (
                _fact(facts.os, "os") or machine.os,
                _fact(facts.arch, "arch") or machine.arch,
                _fact(facts.node_version, "node_version") or machine.node_version,
            )
        except InvalidContentError:
            logger.warning(f"Machine {machine.id}: a heartbeat with unreadable facts")
            return machine
        now = self.clock.now()
        due = (
            machine.last_seen_at is None
            or (now - machine.last_seen_at).total_seconds()
            >= contract.LAST_SEEN_SECONDS
        )
        changed = (
            machine.os,
            machine.arch,
            machine.node_version,
            machine.direct_allowed,
        ) != (*values, facts.direct_allowed)
        if not (due or changed):
            return machine
        try:
            return self.store.put_machine(
                machine.but(
                    os=values[0],
                    arch=values[1],
                    node_version=values[2],
                    direct_allowed=facts.direct_allowed,
                    last_seen_at=now,
                )
            )
        except StoreConflict:
            return machine  # a removal or another heartbeat wrote: the next one

    def forget_heartbeats(self) -> None:
        with self._lock:
            self._heartbeats.clear()
