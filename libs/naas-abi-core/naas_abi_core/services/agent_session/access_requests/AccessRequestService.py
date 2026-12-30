"""The access requests of the agents' sandboxes: from a draft chunk to a
decision, with IAM, the floor, the session's events, the approvers' inbox and
the activity log.

**A chunk** (``on_chunk``, from the watchers): one record for each sandbox and
chunk (create-only). The floor first: a host that the organisation, the
workspace or the project blocks, a host outside the organisation's non-empty
boundary, an address in place of a host name, a name of the host that the
sandbox runs on (``host.openshell.internal``, ``localhost``: see
``SandboxPolicyPorts.HOST_NAMES``), or ``access_requests`` off in the
organisation: ABI rejects the chunk at once (``RejectDraftChunk`` with the
reason), the request is ``refused``, the activity log gets
``sandbox_access.refused`` by the engine, and the session shows nothing.
Else the session gets an ``access_request`` event and the approvers a "Needs
you" item.

**An answer** (``answer``): a call made in an organisation, a workspace or a
project, or in a container inside one, answers only a request of a sandbox in
it (else ``NOT_FOUND``); a call made in a container in none of them (the
platform, a service's own) is left to IAM alone.
``ApproveAccess`` on the session's container; the
session's owner rejects without it (``Answer`` on the session). An approval
with the scope of a workspace or a project needs ``UpdateSandboxPolicy``
there too. An approval checks the floor again, then: scope ``sandbox``,
``ApproveDraftChunk`` and the grant goes in the sandbox's composed policy
(until a block removes it); scope ``workspace`` or ``project``, the host goes
in that level's ``allowed`` list (``sandbox_policy.updated``), then
``ApproveDraftChunk``. A rejection is ``RejectDraftChunk``. Then an
``access_answer`` event, the inbox item closes, and the activity log gets
``sandbox_access.approved`` or ``.rejected`` by the person. A request that is
not pending is a conflict (``ACCESS_REQUEST_NOT_OPEN``, 409).

**A close** (``close``): a pending request whose session ended, or whose
sandbox is gone, or whose chunk the sandbox does not hold any more when an
answer comes, is ``closed``; its inbox item closes. When the session showed
the request and goes on (not ended), it gets an ``access_answer`` event with
``outcome: closed`` and the ``reason``, so its card closes. Written with no
lock held, as every event.

**One at a time**: a watcher's read of a chunk and an answer to its request
take the request's lock (in this process: the watchers and the answers run on
the serving engine), and read the record again under it. So a watcher never
answers the chunk of an answer in progress, and an answer never meets a
watcher half way. Only the record's changes and the sandbox's answers happen
under the lock: the session's events, the inbox and the activity log come
after it (the record's version stops a second announce).

**When an answer fails**: a failure before anything changed (no chunk answer,
no list saved) puts the request back to ``pending`` and raises. Once the
sandbox took the approval, or the level's list holds the host, the decision
stands: a later failure is logged, and the next read of the chunk answers it
again (``approved``: ``ApproveDraftChunk``; ``rejected``: ``RejectDraftChunk``).
When the sandbox's answer fails with no clear outcome (a timeout, a dropped
connection), ABI reads the pending chunks again: the chunk still pending, the
request is pending again; else the decision stands.

**The process**: the floor also refuses a request whose rule would name no
process (no binary, none in the rule: a grant would let any process through),
a glob (``*``: an access request names one process, never a set of them), or
a binary path that a policy does not take (too long, not absolute).

**One connection**: ``ApproveDraftChunk`` adds the chunk's whole proposed
rule, and the floor checks one host, one port and one binary. So the floor
refuses a chunk whose rule names more than one endpoint, port or binary,
another binary than the one that tried, addresses (``allowed_ips``), no port,
or sets any field that the request does not show: the chunk's ``too_wide``.
An approval checks it again on the chunk it reads again before
``ApproveDraftChunk``, and that this chunk still asks for the connection of
the stored request (``AccessRequest.asks_for``): else a 422, and the request
stays pending. A chunk still pending after its approval is approved again only
when both hold; else it is rejected, and the sandbox asks again.

**One event**: under the lock, a reader marks the request ``announced``
before it writes the event (only a pending one), so a second reader of the
same chunk writes none. A write that fails clears the mark (under the lock):
the next read writes it. A write that started and did not end in time
(``EventWriteUnknown``) keeps it: it may still end.
"""

from __future__ import annotations

import builtins
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    ANONYMOUS_PRINCIPAL,
    as_service_account,
    call_subject,
)
from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
    APPROVED,
    CLOSED,
    MAX_REASON,
    PENDING,
    REFUSED,
    REJECTED,
    SCOPE_PROJECT,
    SCOPE_SANDBOX,
    SCOPE_WORKSPACE,
    SCOPES,
    STATES,
    AccessRequest,
    AccessRequestInbox,
    AccessRequestPage,
    AccessRequestStore,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AccessRequestNotFoundError,
    AccessRequestNotOpenError,
    EventKind,
    EventWriteUnknown,
    InvalidContentError,
    Session,
    SessionStore,
    StoreConflict,
    StoredSessionNotFound,
)
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AccessRequestAnswered,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    MAX_NOTE,
    ORGANIZATION,
    PROJECT,
    WORKSPACE,
    AllowedHost,
    DraftChunk,
    DraftNotPending,
    LiveSandbox,
    Placement,
    blocked_by,
    canonical_container,
    check_binaries,
    check_host,
    enclosing_placement,
    host_refusal,
    inside_boundary,
    placement_of,
    within,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyService import (
    SandboxPolicyService,
)

if TYPE_CHECKING:
    from naas_abi_core.services.iam.guard import ServiceGuard

REFUSED_EVENT = "sandbox_access.refused"
APPROVED_EVENT = "sandbox_access.approved"
REJECTED_EVENT = "sandbox_access.rejected"
# Who refuses for the floor, and closes what ended.
ENGINE = "engine"
# The reason a rejection gives the sandbox.
REJECTED_REASON = "Rejected in ABI"
#: What the sandbox gets when its rule is not the approved one any more.
CHANGED_REASON = "The rule changed after its approval: ask again"

_OWNER = {ORGANIZATION: "organization", WORKSPACE: "workspace", PROJECT: "project"}

# ``(session id, kind, data) -> written``: the runner's ``note_event``.
NoteEvent = Callable[[str, EventKind, dict[str, Any]], bool]
Record = Callable[[str, dict[str, Any]], None]

# The locks of the requests: a request takes one of these by its id.
_LOCKS = 64


def approval_note(request: AccessRequest) -> str:
    """The note of a level's entry that an approval adds: what a person reads
    in the list (the request's id stays in the audit record)."""
    who = f" by {request.binary}" if request.binary else ""
    when = (
        f" on {request.decided_at:%Y-%m-%d}" if request.decided_at is not None else ""
    )
    return f"Allowed from an access request{who}{when}"[:MAX_NOTE]


class _Closed(Exception):
    """An answer found no chunk to answer: the request is closed
    (``request``: the closed record, or None when another writer changed it
    first)."""

    def __init__(self, request: AccessRequest | None) -> None:
        super().__init__("closed")
        self.request = request


class _Unchanged(Exception):
    """The sandbox did not take an answer: nothing changed (``error``: why)."""

    def __init__(self, error: BaseException) -> None:
        super().__init__(str(error))
        self.error = error


class AccessRequestService:
    """See the module docstring."""

    def __init__(
        self,
        *,
        store: AccessRequestStore,
        policy: SandboxPolicyService,
        sessions: SessionStore,
        inbox: AccessRequestInbox,
        guard: ServiceGuard,
        note: NoteEvent,
        record: Record,
        emit: Callable[[object], None] = lambda event: None,
    ) -> None:
        self.store = store
        self._emit = emit
        self.policy = policy
        self.sessions = sessions
        self.inbox = inbox
        self._guard = guard
        self._note = note
        self._record = record
        self._locks = tuple(threading.Lock() for _ in range(_LOCKS))

    @contextmanager
    def _held(self, request_id: str) -> Iterator[None]:
        """The request's lock (see "One at a time"). Never taken on the
        runner's loop thread: ``_note`` waits for that thread."""
        with self._locks[hash(request_id) % _LOCKS]:
            yield

    @property
    def writer(self) -> Any:
        return self.policy.writer

    def _now(self) -> Any:
        return self.policy._clock.now()

    # -- the composer's grants --------------------------------------------------------

    def grants(self, sandbox: LiveSandbox) -> builtins.list[AllowedHost]:
        """The approved grants of a sandbox (scope ``sandbox``), for the
        composer: a block or the boundary still removes one. A grant that
        names no process is left out: the composer would give it every
        binary (the floor refuses such a request; this is a second guard)."""
        entries = (r.entry() for r in self.store.grants(sandbox.id))
        return [e for e in entries if e.binaries]

    # -- the floor ----------------------------------------------------------------------

    def refusal(self, placement: Placement, host: str, port: int) -> str | None:
        """Why the floor refuses a host at ``placement``, or None: an address
        in place of a host name, a name of the host that the sandbox runs on
        (``host_refusal``), a block of the platform (the base's),
        ``access_requests`` off in the organisation,
        a ``blocked`` entry of any level, a host outside the organisation's
        non-empty boundary."""
        try:
            name = check_host(host, "host")
        except InvalidContentError:
            return "Not a host name: the sandbox policy names hosts, not addresses"
        if name.startswith("*."):
            return "Not one host name"
        why = host_refusal(name)
        if why is not None:
            return why
        entry = AllowedHost(host=name, port=port)
        pattern = blocked_by(self.policy.writer.base().blocked, entry)
        if pattern is not None:
            return f"Blocked by the platform ({pattern.label})"
        documents = {d.level: d for d in self.policy._documents(placement)}
        floor = documents.get(ORGANIZATION)
        if floor is not None and not floor.access_requests:
            return "The organization does not take access requests"
        for level in (ORGANIZATION, WORKSPACE, PROJECT):
            document = documents.get(level)
            pattern = blocked_by(document.blocked, entry) if document else None
            if pattern is not None:
                return f"Blocked by the {_OWNER[level]} ({pattern.label})"
        if floor is not None and not inside_boundary(floor.may_allow, entry):
            return "Outside the organization's boundary (may_allow: " + (
                ", ".join(p.label for p in floor.may_allow) + ")"
            )
        return None

    def floor(self, request: AccessRequest) -> str | None:
        """Why the floor refuses ``request``, or None: its host (``refusal``),
        then the process it names. A rule with no binary would let any
        process through, and a binary path a policy does not take (too long,
        not absolute) cannot be named."""
        why = self.refusal(request.placement, request.host, request.port)
        if why is not None:
            return why
        binaries = request.entry().binaries
        if not binaries:
            return "The sandbox named no process for this connection"
        if any("*" in binary for binary in binaries):
            return "The process is a glob: an access request names one process"
        try:
            check_binaries(binaries, "binary")
        except InvalidContentError:
            return "The binary path is not one a sandbox policy takes"
        return None

    # -- a chunk ------------------------------------------------------------------------

    def on_chunk(
        self, sandbox: LiveSandbox, session: Session, chunk: DraftChunk
    ) -> None:
        """A pending chunk of a session's sandbox (each time a watcher reads
        it: the same chunk again does nothing new). Runs as the engine.
        Under the request's lock: the record and the sandbox's answer; after
        it: the event, the inbox item, the activity log."""
        if chunk.status != PENDING:
            return
        request = AccessRequest.of_chunk(
            chunk,
            sandbox_id=sandbox.id,
            session_id=session.id,
            owner=session.owner,
            container=self._container_of(session, sandbox.placement),
            placement=sandbox.placement,
            at=self._now(),
        )
        with self._held(request.id):
            held = self.store.get(request.id)
            if held is None:
                try:
                    held = self.store.create(request)
                except StoreConflict:
                    return  # another reader took it
            elif not (held.state == PENDING and not held.announced):
                self._again(held, chunk)
                return
            # Not shown yet: the floor first, each time.
            why = chunk.too_wide or self.floor(held)
            if why is not None:
                refused, marked = self._refuse(held, why), None
            else:
                # The mark first, under the lock: a second reader of this
                # chunk writes no second event.
                refused = None
                marked = self._settle(held, announced=True, updated_at=self._now())
        if marked is not None:
            self._announce(marked)
        elif refused is not None:
            with as_service_account(ENGINE):
                self._record(
                    REFUSED_EVENT,
                    {**self._attributes(refused), "reason": refused.reason},
                )

    def _again(self, held: AccessRequest, chunk: DraftChunk) -> None:
        """A chunk still pending in the sandbox whose request is answered (the
        caller holds its lock): the answer the sandbox did not take."""
        try:
            if held.state in (REFUSED, REJECTED):
                self.writer.reject_draft(
                    held.sandbox_id, chunk.id, held.reason or REJECTED_REASON
                )
            elif held.state == APPROVED:
                if self._not_as_asked(held, chunk):
                    # Another rule than the approved one: never approved.
                    self.writer.reject_draft(held.sandbox_id, chunk.id, CHANGED_REASON)
                else:
                    self.writer.approve_draft(held.sandbox_id, chunk)
        except DraftNotPending:
            pass
        except Exception as exc:  # noqa: BLE001 - the next read tries again
            logger.warning(
                f"agent_session: access request {held.id} not settled "
                f"({type(exc).__name__})"
            )

    @staticmethod
    def _not_as_asked(request: AccessRequest, chunk: DraftChunk) -> str:
        """Why an approval of ``chunk`` would give something else than
        ``request`` shows (a text for the approver), else ""."""
        if chunk.too_wide:
            return chunk.too_wide
        if not request.asks_for(chunk):
            return "The sandbox asks for another connection now: reject this request"
        return ""

    @staticmethod
    def _container_of(session: Session, placement: Placement) -> str:
        """Where ``ApproveAccess`` is checked: the session's container, else
        the sandbox's innermost one."""
        if session.container:
            try:
                return canonical_container(session.container)
            except InvalidContentError:
                pass
        return placement.container()

    def _refuse(self, request: AccessRequest, why: str) -> AccessRequest | None:
        """The floor's refusal in the sandbox and in the record (the caller
        holds the lock, and records it after); the record, or None when
        another writer changed it first."""
        reason = why[:MAX_REASON]
        try:
            self.writer.reject_draft(request.sandbox_id, request.chunk_id, reason)
        except DraftNotPending:
            pass
        except Exception as exc:  # noqa: BLE001 - refused all the same; read again later
            logger.warning(
                f"agent_session: the sandbox did not take the refusal of "
                f"{request.id} ({type(exc).__name__})"
            )
        now = self._now()
        return self._settle(
            request,
            state=REFUSED,
            reason=reason,
            decided_by=ENGINE,
            decided_at=now,
            updated_at=now,
        )

    def _announce(self, request: AccessRequest) -> None:
        """The ``access_request`` event in the session and the approvers'
        item, with no lock held (``request`` is marked ``announced``). An
        event not written clears the mark: the next read of the chunk tries
        again. The item opens only when the request is still pending."""
        try:
            written = self._note(
                request.session_id, EventKind.ACCESS_REQUEST, request.event_data()
            )
        except EventWriteUnknown:
            written = True  # it started: it may still end, never write it again
        except Exception as exc:  # noqa: BLE001 - the next read tries again
            logger.warning(
                f"agent_session: access request {request.id} not shown in its "
                f"session ({type(exc).__name__})"
            )
            written = False
        if not written:
            self._unmark(request)
            return
        current = self.store.get(request.id)
        if current is None or current.state != PENDING:
            return
        self.inbox.open(current)
        # Answered or closed while the item opened (no lock is held): its
        # close may have come first, so close it.
        now = self.store.get(request.id)
        if now is not None and now.state != PENDING:
            self.inbox.close(now)

    def _unmark(self, request: AccessRequest) -> None:
        """An event not written: the mark goes, under the lock, when the
        request is still pending (the next read writes the event)."""
        with self._held(request.id):
            current = self.store.get(request.id)
            if current is not None and current.state == PENDING and current.announced:
                self._settle(current, announced=False, updated_at=self._now())

    def _settle(self, request: AccessRequest, **changes: Any) -> AccessRequest | None:
        """``request`` with ``changes``, stored; None when another writer
        changed it first."""
        try:
            return self.store.put(request.but(**changes))
        except StoreConflict:
            return None

    # -- an answer ------------------------------------------------------------------------

    def answer(
        self,
        session_id: str,
        request_id: str,
        approve: bool,
        scope: str = SCOPE_SANDBOX,
    ) -> AccessRequest:
        """Approve or reject one access request of a session (see the module
        docstring). The request as answered."""
        scope = scope or SCOPE_SANDBOX
        if scope not in SCOPES:
            raise InvalidContentError("scope is sandbox, workspace or project")
        request = self.store.get(request_id)
        if (
            request is None
            or request.session_id != session_id
            or not self._in_call_container(request)
        ):
            raise AccessRequestNotFoundError(request_id)
        try:
            session = self.sessions.get_session(session_id)
        except StoredSessionNotFound:
            raise AccessRequestNotFoundError(request_id) from None
        principal = call_subject() or ANONYMOUS_PRINCIPAL.id
        scope_container = self._authorize(session, request, approve, scope, principal)
        try:
            with self._held(request_id):
                claimed = self._decide(
                    request_id, approve, scope, scope_container, principal
                )
        except _Closed as gone:
            if gone.request is not None:
                self._show_close(gone.request)
            raise AccessRequestNotOpenError(
                f"Access request {request_id}: the sandbox does not hold it any more"
            ) from None
        self._answered(claimed)
        return claimed

    def _in_call_container(self, request: AccessRequest) -> bool:
        """Whether the request's sandbox is in the organisation, workspace or
        project of the call's container (a caller that checks its own rules
        there, such as a feature, answers only the requests of that
        container). A call made in no container, or in one that is in none of
        these (the platform, a service's own): IAM decides alone. A container
        name that does not parse holds no request."""
        container = self.policy._call_container()
        if not container:
            return True
        try:
            where = enclosing_placement(container)
        except InvalidContentError:
            return False
        return where is None or within(where, request.placement)

    def _decide(
        self,
        request_id: str,
        approve: bool,
        scope: str,
        scope_container: str | None,
        principal: str,
    ) -> AccessRequest:
        """The answer in the record and in the sandbox (the caller holds the
        request's lock). See "When an answer fails"."""
        request = self.store.get(request_id)  # as it is now, under the lock
        if request is None:
            raise AccessRequestNotFoundError(request_id)
        if not request.open:
            raise AccessRequestNotOpenError(
                f"Access request {request_id} is {request.state} already"
            )
        if approve:
            why = self.floor(request)
            if why is not None:
                raise InvalidContentError(f"The floor refuses {request.host}: {why}")
        now = self._now()
        claimed = self._claim(
            request,
            state=APPROVED if approve else REJECTED,
            decided_by=principal,
            decided_at=now,
            updated_at=now,
            scope=scope if approve else "",
        )
        try:
            if approve:
                self._approve(claimed, scope_container)
            else:
                self._in_sandbox(
                    claimed,
                    lambda: self.writer.reject_draft(
                        claimed.sandbox_id, claimed.chunk_id, REJECTED_REASON
                    ),
                )
        except DraftNotPending:
            # Its event comes after the lock (``answer``).
            closed = self.close(
                claimed, "The sandbox does not hold it any more", show=False
            )
            raise _Closed(closed) from None
        except _Unchanged as unchanged:
            self._reopen(claimed)
            raise unchanged.error from None
        except BaseException:
            self._reopen(claimed)  # nothing changed yet
            raise
        return claimed

    def _reopen(self, claimed: AccessRequest) -> None:
        """An answer that changed nothing: the request is open again."""
        self._settle(
            claimed,
            state=PENDING,
            decided_by="",
            decided_at=None,
            scope="",
            updated_at=self._now(),
        )

    def _in_sandbox(self, request: AccessRequest, call: Callable[[], None]) -> None:
        """The sandbox's answer to the chunk of ``request``. An error with no
        clear outcome (a timeout, a dropped connection): the pending chunks
        are read again. The chunk still pending: ``_Unchanged``. Not pending,
        or not known (the read fails too): the sandbox may hold the answer,
        so it stands; the next read of a chunk still pending answers it
        again."""
        try:
            call()
        except DraftNotPending:
            raise
        except Exception as exc:
            try:
                pending = any(
                    c.id == request.chunk_id
                    for c in self.writer.drafts(request.sandbox_id)
                )
            except Exception:  # noqa: BLE001 - not known: the answer stands
                pending = False
            if pending:
                raise _Unchanged(exc) from exc
            logger.warning(
                f"agent_session: the sandbox's answer to {request.id} failed "
                f"({type(exc).__name__}), but the chunk is not pending: the "
                f"decision stands"
            )

    def _authorize(
        self,
        session: Session,
        request: AccessRequest,
        approve: bool,
        scope: str,
        principal: str,
    ) -> str | None:
        """IAM for an answer; the container of a workspace or project scope.
        ``ApproveAccess`` on the session's container; the session's owner
        rejects with ``Answer`` on the session alone."""
        if scope == SCOPE_WORKSPACE:
            scope_container = request.placement.workspace_container()
        elif scope == SCOPE_PROJECT:
            scope_container = request.placement.project_container()
        else:
            scope_container = None
        iam = self._guard.iam
        if iam is not None:
            if not approve and principal == session.owner:
                self._guard.require("Answer", "session", [session.owner, session.id])
            else:
                iam.require(
                    self._guard.action("ApproveAccess"),
                    self.policy.name(request.container),
                )
        if approve and scope != SCOPE_SANDBOX:
            if scope_container is None:
                raise InvalidContentError(
                    f"The sandbox of access request {request.id} is in no {scope}"
                )
            self.policy.require_update(scope_container)
        return scope_container

    def _claim(self, request: AccessRequest, **changes: Any) -> AccessRequest:
        """The request with the answer, stored at its version: a second answer
        at the same time loses (a conflict)."""
        claimed = self._settle(request, **changes)
        if claimed is None:
            raise AccessRequestNotOpenError(
                f"Access request {request.id} was answered meanwhile"
            )
        return claimed

    def _approve(self, request: AccessRequest, scope_container: str | None) -> None:
        """An approval in the sandbox. It raises only when nothing changed
        yet: after that, the decision stands (see "When an answer fails")."""
        chunk = next(
            (
                c
                for c in self.writer.drafts(request.sandbox_id)
                if c.id == request.chunk_id
            ),
            None,
        )
        if chunk is None:
            raise DraftNotPending(f"No pending chunk {request.chunk_id}")
        why = self._not_as_asked(request, chunk)
        if why:
            # Nothing changed yet: the request is pending again.
            raise InvalidContentError(f"The floor refuses {request.host}: {why}")
        if scope_container is not None:
            # The level's list first: it lets the host through in each of its
            # sandboxes, this one too, also when the chunk then goes.
            self.policy.allow(
                scope_container,
                request.entry(note=approval_note(request)),
                access_request=request.id,
            )
            try:
                self.writer.approve_draft(request.sandbox_id, chunk)
            except DraftNotPending:
                pass
            except Exception as exc:  # noqa: BLE001 - the list holds it: it stands
                logger.warning(
                    f"agent_session: the sandbox did not take the approval of "
                    f"{request.id} ({type(exc).__name__}); the next read of the "
                    "chunk approves it"
                )
            return
        self._in_sandbox(
            request, lambda: self.writer.approve_draft(request.sandbox_id, chunk)
        )
        try:
            sandbox = self.writer.sandbox(request.sandbox_id)
            if sandbox is not None:
                # Its composed policy with the grant (the approval moved it).
                self.policy.apply_one(sandbox)
        except Exception as exc:  # noqa: BLE001 - approved: the next write has it
            logger.warning(
                f"agent_session: the policy of sandbox {request.sandbox_id} was "
                f"not written after {request.id} ({type(exc).__name__})"
            )

    def _answered(self, request: AccessRequest) -> None:
        """The answer's event, the inbox, the activity log."""
        self._note_answer(
            request,
            {
                "request_id": request.id,
                "outcome": request.state,
                "scope": request.scope or None,
                "by": request.decided_by,
            },
        )
        self.inbox.close(request)
        self._emit(
            AccessRequestAnswered(
                user=request.decided_by or None,
                session_id=request.session_id,
                request_id=request.id,
                outcome=request.state,
                scope=request.scope or None,
                host=request.host,
                port=request.port,
            )
        )
        attributes = self._attributes(request)
        if request.state == APPROVED:
            self._record(APPROVED_EVENT, {**attributes, "scope": request.scope})
        else:
            self._record(REJECTED_EVENT, attributes)

    def _note_answer(self, request: AccessRequest, data: dict[str, Any]) -> None:
        """The ``access_answer`` event of ``request`` in its session (with no
        lock held). Not written: logged; the record stands."""
        try:
            if not self._note(request.session_id, EventKind.ACCESS_ANSWER, data):
                logger.info(
                    f"agent_session: the answer of {request.id} is not in its "
                    "session (it ended, or another engine holds it)"
                )
        except Exception as exc:  # noqa: BLE001 - the record stands
            logger.warning(
                f"agent_session: the answer of {request.id} is not in its "
                f"session ({type(exc).__name__})"
            )

    def _show_close(self, request: AccessRequest) -> None:
        """A closed request's ``access_answer`` event (``outcome: closed``),
        when its session showed it: so its card closes."""
        if not request.announced:
            return
        self._note_answer(
            request,
            {
                "request_id": request.id,
                "outcome": CLOSED,
                "scope": None,
                "by": None,
                "reason": request.reason or None,
            },
        )

    @staticmethod
    def _attributes(request: AccessRequest) -> dict[str, Any]:
        return {
            "request": request.id,
            "session": request.session_id,
            "sandbox": request.sandbox_id,
            "container": request.container,
            "owner": request.owner,
            "host": request.host,
            "port": request.port,
            "binary": request.binary[:MAX_REASON],
        }

    # -- lists and closes ---------------------------------------------------------------

    def list(
        self,
        container: str | None = None,
        state: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> AccessRequestPage:
        """The requests of the sandboxes of the call's container (an
        organisation's: of each of its workspaces), newest first
        (``ApproveAccess`` on its sandbox policy)."""
        if state is not None and state not in STATES:
            raise InvalidContentError(f"state is one of {', '.join(STATES)}")
        where = self.policy._authorized("ApproveAccess", container)
        return self.store.list(
            placement=placement_of(where),
            state=state,
            cursor=cursor,
            limit=max(1, min(limit, 500)),
        )

    def close(
        self, request: AccessRequest, why: str, *, show: bool = True
    ) -> AccessRequest | None:
        """A pending request whose sandbox or session ended: ``closed``, its
        inbox item too. None when it was answered meanwhile. ``show``: the
        session gets its ``access_answer`` event (``outcome: closed``); never
        with a lock held, nor for an ended session (its ``status`` event
        closes the card). No one decided a closed request: an answer that
        claimed it and found no chunk leaves no ``decided_by``, ``decided_at``
        nor ``scope``."""
        now = self._now()
        closed = self._settle(
            request,
            state=CLOSED,
            reason=why[:MAX_REASON],
            decided_by="",
            decided_at=None,
            scope="",
            updated_at=now,
        )
        if closed is not None:
            self.inbox.close(closed)
            if show:
                self._show_close(closed)
        return closed

    def close_session(self, session_id: str, why: str = "The session ended") -> int:
        """Close the pending requests of a session that ended; how many."""
        closed = 0
        for request in builtins.list(self.store.pending(session_id=session_id)):
            if self.close(request, why, show=False) is not None:
                closed += 1
        return closed
