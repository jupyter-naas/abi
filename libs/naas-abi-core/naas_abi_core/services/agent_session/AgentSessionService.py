"""``agent_session``: ABI's one agent system. Every agent speaks ACP.

The service checks each operation with IAM (``iam_catalog.py``), reads from
its store, and hands the agent work to the runner (``AgentSessionRunner.py``),
which runs on the serving engine. See ``AGENTS.md``.
"""

from __future__ import annotations

import builtins
import contextlib
import contextvars
import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import replace
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    ANONYMOUS_PRINCIPAL,
    CallContext,
    as_service_account,
    call_subject,
    current_call_context,
    use_call_context,
    vouched_by_first_party,
)
from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
    SCOPE_SANDBOX,
    AccessRequest,
    AccessRequestInbox,
    AccessRequestPage,
    AccessRequestStore,
)
from naas_abi_core.services.agent_session.access_requests.AccessRequestService import (
    AccessRequestService,
)
from naas_abi_core.services.agent_session.access_requests.AccessRequestWatchers import (
    AccessRequestWatchers,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EVERY_WAIT_DAYS,
    FINAL_STATES,
    LIVE_STATES,
    AgentSessionError,
    AgentSessions,
    AgentsStop,
    AgentTransport,
    Answer,
    Clock,
    EventKind,
    FeatureNotOfferedError,
    FileTooBigError,
    Ids,
    InvalidContentError,
    LivePublisher,
    McpKeyRefusedError,
    ModelNotOfferedError,
    NotOwnerError,
    OfferNotReadError,
    PersonNotAllowedError,
    RandomIds,
    ServiceNotRunningError,
    Session,
    SessionClosedError,
    SessionEvent,
    SessionEventStream,
    SessionNotFoundError,
    SessionPage,
    SessionSandboxes,
    SessionState,
    SessionStore,
    StartedFor,
    StoreConflict,
    StoredSessionNotFound,
    SystemClock,
    TerminalSize,
    TerminalStream,
    WaitNotifier,
    WaitTaker,
    effort_ok,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import (
    AcpRunner,
    RunnerSettings,
)
from naas_abi_core.services.agent_session.git_identity import identity_in_iam
from naas_abi_core.services.agent_session.iam_catalog import (
    CATALOG,
    LIVE_SESSIONS,
    SERVICE,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    LoginSealer,
    LoginStore,
    LoginUsageReader,
)
from naas_abi_core.services.agent_session.LoginService import LoginService
from naas_abi_core.services.agent_session.MachinePorts import (
    DirectModeOffError,
    DirectModeSwitch,
    Machine,
    MachineAccounts,
    MachineNotFoundError,
    MachineOfflineError,
    MachineRemovedError,
    MachineState,
    MachineStore,
    NodeFacts,
    StoredMachineNotFound,
)
from naas_abi_core.services.agent_session.MachineService import MachineService
from naas_abi_core.services.agent_session.McpKeyPorts import (
    McpSessionKey,
    parse_mcp_resource,
)
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AgentSessionAnswered,
    AgentSessionCancelled,
    AgentSessionClosed,
    AgentSessionFileAdded,
    AgentSessionFileRead,
    AgentSessionOfferRefused,
    AgentSessionPrompted,
    AgentSessionQuestionAsked,
    AgentSessionQuestionWithdrawn,
    AgentSessionResumed,
    AgentSessionStarted,
    AgentSessionStartedDirectly,
    AllAgentsAllowedAgain,
    AllAgentsStopped,
    AllSessionsListed,
)
from naas_abi_core.services.agent_session.paste_files import (
    NO_FILES_ON_MACHINES,
    clean_name,
    content_type_ok,
    link_in_folder,
    resource_link,
)
from naas_abi_core.services.agent_session.ProfilePorts import (
    AgentProfile,
    CredentialDelivery,
    OfferCheck,
    ProfileSpec,
    ProfileView,
)
from naas_abi_core.services.agent_session.ProfileService import (
    ProfileCatalog,
    ProfileService,
    workspace_of,
)
from naas_abi_core.services.agent_session.sandbox_audit.SandboxAuditReceiver import (
    SandboxAuditReceiver,
    SandboxAuditSettings,
)
from naas_abi_core.services.agent_session.sandbox_files import (
    SessionFile,
    checked_read_path,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    EffectiveSandboxPolicy,
    SandboxPolicyDocument,
    SandboxPolicyStore,
    SandboxPolicyUpdate,
    SandboxPolicyWriter,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyService import (
    SandboxPolicyService,
)
from naas_abi_core.services.agent_session.SessionCredentials import (
    AskedBy,
    SessionCredentials,
    asked_before,
    current_asked,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    MAX_CUT_FROM,
    branch_name_ok,
    repository_ok,
)
from naas_abi_core.services.iam.agent_accounts import (
    is_agent_account,
    principal_name,
)
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_core.services.iam.IAMPorts import (
    IAMError,
    IAMNotFoundError,
    IIAMService,
    PermissionDeniedError,
)
from naas_abi_core.services.iam.names import PLATFORM, resource_name
from naas_abi_core.services.iam.roles import WORK_ACCOUNT, owner_principal
from naas_abi_core.services.ServiceBase import ServiceBase

if TYPE_CHECKING:
    from naas_abi_core.engine.IEngine import IEngine

# A node's list of open sessions is checked again when it changes, or after
# this long: a session closed while its node was offline is closed there then.
NODE_CHECK_SECONDS = 60.0
# How long an access request's event write waits for the runner's loop (a
# watcher's, an answer's) before it starts; one that started gets as long
# again (20 s in all). Never as long as a call (CALL_TIMEOUT).
ACCESS_NOTE_SECONDS = 10.0
# At most this many sessions of one heartbeat are checked.
NODE_CHECK_SESSIONS = 256
# Why a session that asked for direct mode runs jailed: the missing parts.
DIRECT_MISSING = {
    "organisation": "the organisation does not allow direct mode on enrolled machines",
    "machine": "the machine's node was not started with --allow-direct",
}
# The service accounts that cancel the turn of a session they do not own, or close it,
# when IAM lets them (``Cancel``, ``CloseSession`` on it): the work service's, for the
# people who stop a run through its task, and to end the Master of a person who left
# (``builtin.work``: sessions under a ``work:project`` only). A user, a platform admin
# included, acts on its own sessions only.
CANCELS_FOR_OWNERS = frozenset({WORK_ACCOUNT})
# The actions an account of ``CANCELS_FOR_OWNERS`` takes on a session it does not own.
FOR_OWNERS_ACTIONS = frozenset({"Cancel", "CloseSession"})
# What an administrator of the session's container does with ``EndSessions`` on a
# session of another person: end its turn, its agent, or the session. Nothing else.
ENDING_ACTIONS = FOR_OWNERS_ACTIONS
MAX_STOP_REASON = 500
STOP_WRITES = 20
ONLY_A_PERSON = "Only a person stops all agents, or allows them again"
NO_OFFER_CHECK = (
    "Agent sessions do not start now: no offer check is registered on this engine "
    "(the host that knows the workspaces' offers registers it at its start; "
    "in NATS mode the Nexus API must be the serving engine)"
)
OFFER_NOT_READ = "The workspace's offer could not be read: try again later"


@contextlib.contextmanager
def _rights_read() -> Iterator[None]:
    """Around the checks of a start that may be tried again later (a work run that
    waits for its place): an answer of IAM, or of this service, goes through as it
    is. Any other error is a right that could not be read: nobody said no, and
    nothing was made (``OfferNotReadError``)."""
    try:
        yield
    except (IAMError, AgentSessionError):
        raise
    except Exception as exc:
        raise OfferNotReadError(USE_NOT_READ) from exc


USE_NOT_READ = (
    "Whether you may use agent sessions in this workspace could not be read: try "
    "again later"
)
FEATURE_NOT_USABLE = "You may not use agent sessions in this workspace"
# The MCP tool ``ask``: a question of at most this many characters, and at
# most this many choices of at most CHOICE_CHARS each.
QUESTION_CHARS = 4000
MAX_CHOICES = 20
CHOICE_CHARS = 200


def _is_engine(principal: Any) -> bool:
    return (
        principal.kind == "service_account"
        and (principal.name or principal.id) == "engine"
    )


def question_schema(choices: builtins.list[str] | None) -> dict[str, Any]:
    """The form of a question of the MCP tool ``ask`` (the shape of
    ``elicitation/create``'s): one string field ``answer``, one of
    ``choices`` when given."""
    answer: dict[str, Any] = {"type": "string", "title": "Answer"}
    if choices:
        answer["enum"] = list(choices)
    return {"type": "object", "properties": {"answer": answer}, "required": ["answer"]}


def text_content(content: str | list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A first prompt's content blocks (``start``): text only, as a session
    has no file before it starts."""
    return prompt_content(content, folder=None, max_files=0, max_bytes=0)


def prompt_content(
    content: str | list[dict[str, Any]],
    *,
    folder: str | None,
    max_files: int,
    max_bytes: int,
) -> list[dict[str, Any]]:
    """A prompt's content blocks: text blocks, and at most ``max_files``
    ``resource_link`` blocks to files of the session's paste folder
    (``folder``; see ``paste_files.link_in_folder``), each file once. A
    prompt of links only is valid. Any other block, or a link anywhere else, is ``INVALID_REQUEST``."""
    if isinstance(content, str):
        raw: list[dict[str, Any]] = [{"type": "text", "text": content}]
    else:
        raw = [dict(block) for block in content]
    if not raw:
        raise InvalidContentError("A prompt has at least one content block")
    blocks: list[dict[str, Any]] = []
    links = 0
    seen: set[str] = set()
    for block in raw:
        kind = block.get("type", "text")
        if kind == "resource_link":
            kept = link_in_folder(block, folder, max_bytes)
            if kept is None:
                raise InvalidContentError(
                    "A prompt links only to the files added to its own session"
                )
            if kept["uri"] in seen:
                continue  # the same file once: the agent reads it once
            seen.add(kept["uri"])
            links += 1
            if links > max_files:
                raise InvalidContentError(
                    f"A prompt links to at most {max_files} files"
                )
            blocks.append(kept)
            continue
        if kind != "text" or not isinstance(block.get("text"), str):
            raise InvalidContentError(
                "A prompt's content blocks are text blocks and links to the "
                "session's files"
            )
        blocks.append({**block, "type": "text"})
    return blocks


def _has_links(content: str | list[dict[str, Any]]) -> bool:
    """Whether a prompt has a ``resource_link`` block: only then does it need
    the session's paste folder."""
    return not isinstance(content, str) and any(
        isinstance(block, dict) and block.get("type") == "resource_link"
        for block in content
    )


class EventStream(SessionEventStream):
    """A session's events after ``after_seq``: stored, then live, with no gap
    and no duplicate.

    It subscribes first, reads the store, then takes live events in ``seq``
    order. A live event past the next ``seq`` (a lost message) makes it read
    the store again; so does ``poll_seconds`` with no live event (a lost last
    message). It ends after the ``status`` event of ``closed`` or ``failed``,
    and at once when the store has nothing more for a session that is closed or
    failed (a stream that starts after its last event).

    ``may_read`` is asked again each ``CHECK_SECONDS``, in the context of the
    caller that opened the stream: a reader who lost the right, or whose session
    is gone, gets no more events and the stream ends. An answer that does not
    come decides nothing: it is asked again at the next time.
    """

    PAGE = 500
    CHECK_SECONDS = 30.0

    def __init__(
        self,
        store: SessionStore,
        publisher: LivePublisher,
        session_id: str,
        after_seq: int,
        poll_seconds: float,
        may_read: Callable[[], object] | None = None,
    ) -> None:
        self._store, self._session_id = store, session_id
        self._may_read = may_read
        self._context = contextvars.copy_context()
        self._checked = time.monotonic()
        self._session_ended = lambda: (
            store.get_session(session_id).state in FINAL_STATES
        )
        self._poll = max(0.05, poll_seconds)
        self._live: queue.SimpleQueue[SessionEvent] = queue.SimpleQueue()
        self._subscription = publisher.subscribe(session_id, self._live.put)
        self._next = max(0, after_seq) + 1
        self._backlog: deque[SessionEvent] = deque()
        self._read_store = True
        self._polled = time.monotonic()  # the last store read or live event
        self._final = False
        self.ended = False

    @property
    def next_seq(self) -> int:
        return self._next

    def _fill(self) -> None:
        self._read_store = False
        self._backlog.extend(
            self._store.read_events(
                self._session_id, after_seq=self._next - 1, limit=self.PAGE
            )
        )
        # After the read: a slow store never makes the next poll due at once.
        self._polled = time.monotonic()
        if len(self._backlog) >= self.PAGE:
            self._read_store = True  # more after this page

    def read(self, timeout: float | None = None) -> SessionEvent | None:
        """The next event; None after ``timeout`` seconds, or at the end."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while not self.ended:
            if not self._still_reads():
                self.close()
                return None
            while self._backlog:
                event = self._backlog.popleft()
                if event.seq != self._next:
                    continue  # sent already, or past a gap (read again below)
                self._next += 1
                if event.kind == EventKind.STATUS and event.data.get("state") in {
                    s.value for s in FINAL_STATES
                }:
                    self._final = True
                    self._read_store = True  # the next read ends it at once
                return event
            if self._read_store:
                self._fill()
                if self._backlog:
                    continue
                if self._final:
                    self.close()
                    return None
                if self._session_ended():
                    # Its last events were stored before its state moved: read
                    # them, then end after the final status.
                    self._fill()
                    if self._backlog:
                        continue
                    self.close()
                    return None
            # The caller's deadline first: a slow store never keeps a read past it.
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                return None
            # The store is read again once ``poll_seconds`` pass with no store
            # read and no live event, however short the caller's timeouts are.
            quiet = now - self._polled
            if quiet >= self._poll:
                self._read_store = True  # the store is the truth
                continue
            wait = self._poll - quiet
            if self._may_read is not None:
                due = self.CHECK_SECONDS - (now - self._checked)
                wait = min(wait, max(0.0, due))
            if deadline is not None:
                wait = min(wait, deadline - now)
            try:
                live = self._live.get(timeout=wait)
            except queue.Empty:
                continue
            if live.seq == self._next:
                self._polled = time.monotonic()  # not quiet
                self._backlog.append(live)
            elif live.seq > self._next:
                self._read_store = True  # a gap: the store has it
        return None

    def _still_reads(self) -> bool:
        """Whether the reader may read on, asked when it is time."""
        now = time.monotonic()
        if self._may_read is None or now - self._checked < self.CHECK_SECONDS:
            return True
        self._checked = now
        try:
            # A copy for each time: a context runs in one thread at a time.
            self._context.copy().run(self._may_read)
        except (SessionNotFoundError, PermissionDeniedError):
            return False
        except Exception as exc:  # noqa: BLE001 - a failed read ends nothing
            logger.warning(
                f"agent_session: the right to read session {self._session_id} was "
                f"not read ({type(exc).__name__}): asked again later"
            )
        return True

    def close(self) -> None:
        if not self.ended:
            self.ended = True
            self._subscription.close()


def _cancels_for_owners() -> bool:
    """The call is one of ``CANCELS_FOR_OWNERS``'s, in process, for no user. In process,
    a built-in account's principal id is its name (``as_service_account``); a token
    carries the stored account's id (``sa_...``), so an account that only has the name,
    or a remote caller, is not one of them."""
    context = current_call_context()
    return (
        context.on_behalf_of is None
        and context.principal.kind == "service_account"
        and context.principal.id in CANCELS_FOR_OWNERS
    )


class AgentSessionService(ServiceBase, AgentSessions):
    """Start, prompt, answer, cancel, resume, close, list, get, events, stream;
    and ``machines``, the enrolled machines (``MachineService``).

    A session is personal: ``session/<owner>/<id>``, placed in the container of
    the start call. Only its owner acts on it. Reads follow IAM: the owner, and
    a platform admin (read only).
    """

    def __init__(
        self,
        *,
        store: SessionStore,
        transport: AgentTransport,
        publisher: LivePublisher,
        waits: WaitNotifier,
        profiles: ProfileCatalog,
        clock: Clock | None = None,
        ids: Ids | None = None,
        settings: RunnerSettings | None = None,
        stream_poll_seconds: float = 15.0,
        machine_store: MachineStore | None = None,
        machine_accounts: MachineAccounts | None = None,
        direct_switch: DirectModeSwitch | None = None,
        offers: OfferCheck | None = None,
        offer_check: bool = True,
        credentials: CredentialDelivery | None = None,
        mcp_url: str | None = None,
        sandboxes: SessionSandboxes | None = None,
        mcp_keys: McpSessionKey | None = None,
        login_store: LoginStore | None = None,
        login_sealer: LoginSealer | None = None,
        login_usage: LoginUsageReader | None = None,
        sandbox_policies: SandboxPolicyStore | None = None,
        sandbox_policy_writer: SandboxPolicyWriter | None = None,
        sandbox_policy_write_attempts: int = 3,
        sandbox_policy_reconcile_seconds: int | None = None,
        sandbox_policy_write_workers: int = 8,
        sandbox_policy_apply_seconds: float = 5.0,
        access_requests: AccessRequestStore | None = None,
        access_request_inbox: AccessRequestInbox | None = None,
        access_request_scan_seconds: float = 30.0,
        access_request_poll_seconds: float = 5.0,
        access_request_watchers: bool = True,
        sandbox_audit: SandboxAuditSettings | None = None,
    ) -> None:
        """``offers``: the workspaces' offer, or None until its host registers
        one (``register_offer_check``): until then every start, prompt and
        resume is refused. ``offer_check=False`` turns the check off: a
        single-user development setting only. ``credentials``: how an agent
        gets its profile's secrets and its MCP key (``CredentialDelivery``).
        ``mcp_url``: ABI's MCP route as an agent sees it. ``sandboxes``: one
        sandbox for each session that runs on ABI (``SessionSandboxes``).
        ``mcp_keys``: the session keys of the agents' ABI tools
        (``McpSessionKey``); with no ``mcp_url``, ``mcp_keys`` or
        ``credentials``, an agent gets no ABI tools. ``sandbox_policies``: the
        sandbox policy documents (in memory by default);
        ``sandbox_policy_writer``: where the composed policies go (none by
        default: a save updates no sandbox).
        ``sandbox_policy_reconcile_seconds``: the interval of the reconcile
        job (``AgentSessionJobs``; None: no job).
        ``sandbox_policy_write_workers``: the sandboxes a save writes at a
        time; ``sandbox_policy_apply_seconds``: how long a save waits for its
        writes before it answers (below the NATS deadline of the call).
        ``access_requests``: the access requests (in memory by default);
        ``access_request_inbox``: the approvers' "Needs you" items (none by
        default); ``access_request_scan_seconds``: the interval of the
        watchers' scan; ``access_request_poll_seconds``: how often they read
        the pending drafts of each followed sandbox;
        ``access_request_watchers=False``: the serving engine
        follows no sandbox (tests drive ``access_watchers`` themselves).
        ``sandbox_audit``: the receiver of OpenShell's OCSF records
        (``sandbox_audit``; None: no receiver). ``login_store``,
        ``login_sealer``, ``login_usage``: the people's own logins
        (``LoginService``): in memory, a key in memory and a fake reader
        unless given."""
        super().__init__()
        self.store, self.publisher, self.profiles = store, publisher, profiles
        self.transport, self.waits = transport, waits
        self.clock = clock or SystemClock()
        self.ids = ids or RandomIds()
        self.stream_poll_seconds = stream_poll_seconds
        self.offers = offers
        self.offer_check = offer_check
        self.credentials = credentials
        self.mcp_url = mcp_url
        self.sandboxes = sandboxes
        self.mcp_keys = mcp_keys
        self.runner = AcpRunner(
            store=store,
            transport=transport,
            publisher=publisher,
            waits=waits,
            profiles=profiles,
            clock=self.clock,
            ids=self.ids,
            settings=settings,
            offer_refusal=self.offer_refusal,
            credentials=credentials,
            audit=self._emit,
            sandboxes=sandboxes,
            mcp_keys=mcp_keys,
            mcp_url=mcp_url,
            git_identity=lambda person: identity_in_iam(self._guard.iam, person),
            standing=self.standing,
        )
        self._guard = ServiceGuard.of(CATALOG, self)
        self.profile_ops = ProfileService(
            catalog=profiles,
            guard=self._guard,
            emit=self._emit,
            clock=self.clock,
            model_offered=self._model_offered,
        )
        if sandbox_policies is None:
            from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyStoreInMemoryAdapter import (
                SandboxPolicyStoreInMemoryAdapter,
            )

            sandbox_policies = SandboxPolicyStoreInMemoryAdapter()
        if sandbox_policy_writer is None:
            from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterInMemoryAdapter import (
                SandboxPolicyWriterInMemoryAdapter,
            )

            sandbox_policy_writer = SandboxPolicyWriterInMemoryAdapter()
        self.policy_ops = SandboxPolicyService(
            store=sandbox_policies,
            writer=sandbox_policy_writer,
            guard=self._guard,
            clock=self.clock,
            record=self._record_activity,
            emit=self._emit,
            grants=lambda sandbox: self.access_ops.grants(sandbox),
            max_write_attempts=sandbox_policy_write_attempts,
            write_workers=sandbox_policy_write_workers,
            apply_seconds=sandbox_policy_apply_seconds,
        )
        sandbox_policy_writer.bind_source(self.policy_ops)
        if access_requests is None:
            from naas_abi_core.services.agent_session.adapters.secondary.AccessRequestStoreInMemoryAdapter import (
                AccessRequestStoreInMemoryAdapter,
            )

            access_requests = AccessRequestStoreInMemoryAdapter()
        if access_request_inbox is None:
            from naas_abi_core.services.agent_session.adapters.secondary.AccessRequestInboxAdapters import (
                AccessRequestInboxNoopAdapter,
            )

            access_request_inbox = AccessRequestInboxNoopAdapter()
        self.access_ops = AccessRequestService(
            store=access_requests,
            policy=self.policy_ops,
            sessions=store,
            inbox=access_request_inbox,
            guard=self._guard,
            note=lambda session_id, kind, data: self.runner.note_event(
                session_id, kind, data, timeout=ACCESS_NOTE_SECONDS
            ),
            record=self._record_activity,
            emit=self._emit,
        )
        self.access_watchers = AccessRequestWatchers(
            ops=self.access_ops,
            sessions=store,
            scan_seconds=access_request_scan_seconds,
            poll_seconds=access_request_poll_seconds,
        )
        self.access_request_watchers = access_request_watchers
        self.sandbox_policy_reconcile_seconds = sandbox_policy_reconcile_seconds
        # The reconcile of an engine without NATS (``start_runner``).
        self.in_process_reconcile: Any = None
        # The receiver of the sandbox backend's records (OCSF over OTLP/HTTP),
        # which a host (Nexus) serves; None when it is not configured.
        self.sandbox_audit: SandboxAuditReceiver | None = (
            SandboxAuditReceiver(
                sandbox_audit,
                writer=sandbox_policy_writer,
                store=sandbox_policies,
                clock=self.clock,
                activity_log=self._activity_log,
            )
            if sandbox_audit is not None
            else None
        )
        if machine_store is None:
            from naas_abi_core.services.agent_session.adapters.secondary.MachineStoreInMemoryAdapter import (
                MachineStoreInMemoryAdapter,
            )

            machine_store = MachineStoreInMemoryAdapter()
        if machine_accounts is None:
            from naas_abi_core.services.agent_session.adapters.secondary.MachineAccountsIAMAdapter import (
                MachineAccountsIAMAdapter,
            )

            machine_accounts = MachineAccountsIAMAdapter()
        self.machines: MachineService = MachineService(
            store=machine_store,
            accounts=machine_accounts,
            guard=self._guard,
            emit=self._emit,
            clock=self.clock,
            new_id=lambda: self.ids.new("machine"),
        )
        self.logins: LoginService = self._login_service(
            login_store, login_sealer, login_usage
        )
        # Each agent's credential: the organisation's key or its owner's own
        # login. A removed or replaced token stops the agents on it at once.
        self.session_credentials = SessionCredentials(
            logins=self.logins,
            logins_offered=self.logins_offered,
            takes_logins=lambda: bool(
                self.credentials is not None
                and getattr(self.credentials, "takes_logins", False)
            ),
            clock=self.clock,
            agent_account=self._is_agent_account,
            account_name=lambda p: principal_name(p, self._guard.iam),
        )
        self.runner.session_credentials = self.session_credentials
        self.logins.on_token_end = self.runner.stop_on_login
        if direct_switch is None:
            # The organisation's switch, in its sandbox policy (off by default).
            from naas_abi_core.services.agent_session.adapters.secondary.MachinePolicyAdapters import (
                DirectModeSwitchSandboxPolicyAdapter,
            )

            direct_switch = DirectModeSwitchSandboxPolicyAdapter(self.policy_ops)
        self.direct_switch = direct_switch
        self.machines.on_heartbeat = self._check_node_sessions
        on_machines = self.machine_transport
        if on_machines is not None:
            on_machines.bind_machines(
                lambda machine_id: self.machines.store.get_machine(machine_id),
                self.machines.heard_from,
            )
            # The composed sandbox policy of the session's organisation,
            # workspace and project, unless the transport was given its own.
            from naas_abi_core.services.agent_session.adapters.secondary.MachinePolicyAdapters import (
                MachineNetworkPolicySandboxPolicyAdapter,
            )

            on_machines.bind_network_policy(
                MachineNetworkPolicySandboxPolicyAdapter(self.policy_ops)
            )
        # machine id -> (the open sessions its node named, when they were checked)
        self._node_checks: dict[str, tuple[frozenset[str], float]] = {}
        self._node_lock = threading.Lock()

    def set_services(self, services: IEngine.Services) -> None:
        """Hand the engine's services to the adapters built on them (the
        document store, the bus), as the activity log does."""
        super().set_services(services)
        for adapter in (
            self.store,
            self.publisher,
            self.transport,
            self.waits,
            self.machines.store,
            self.machines.accounts,
            self.logins.store,
            self.logins.sealer,
            self.logins.usage,
            self.profiles.store,
            self.credentials,
            self.sandboxes,
            self.mcp_keys,
            self.policy_ops.store,
            self.policy_ops.writer,
            self.access_ops.store,
            self.access_ops.inbox,
        ):
            wire = getattr(adapter, "wire_services", None)
            if callable(wire):
                wire(services)
        if self.sandbox_audit is not None and services.secret_available():
            # The receiver's bearer token: a secret, read by its name as the engine.
            self.sandbox_audit.use_secrets(self._engine_secret)
        if self.sandbox_audit is None and self.sandboxes is not None:
            logger.warning(
                "agent_session: the decisions of the sandboxes' gateway are not in "
                "the activity log: services.agent_session.ocsf_receiver is not set"
            )
        if (
            self.sandboxes is not None
            and self.mcp_url
            and services.coding_environment_available()
        ):
            # ABI's MCP route on the sandboxes' allow-list, with its provider.
            try:
                services.coding_environment.use_mcp_endpoint(self.mcp_url)
            except Exception as exc:  # noqa: BLE001 - the agents run with no MCP
                logger.warning(
                    f"agent_session: the sandboxes do not reach mcp_url ({exc})"
                )

    # -- the people's own logins ------------------------------------------------------

    def _login_service(
        self,
        store: LoginStore | None,
        sealer: LoginSealer | None,
        usage: LoginUsageReader | None,
    ) -> LoginService:
        if store is None:
            from naas_abi_core.services.agent_session.adapters.secondary.LoginStoreInMemoryAdapter import (
                LoginStoreInMemoryAdapter,
            )

            store = LoginStoreInMemoryAdapter()
        if sealer is None:
            from naas_abi_core.services.agent_session.adapters.secondary.LoginSealerAdapters import (
                LoginSealerAesGcmAdapter,
                SealingKeyInMemory,
            )

            sealer = LoginSealerAesGcmAdapter(SealingKeyInMemory())
        if usage is None:
            from naas_abi_core.services.agent_session.adapters.secondary.LoginUsageReaderAdapters import (
                LoginUsageReaderStaticAdapter,
            )

            usage = LoginUsageReaderStaticAdapter()
        return LoginService(
            store=store,
            sealer=sealer,
            usage=usage,
            guard=self._guard,
            offered=self.logins_offered,
            record=self._record_activity,
            clock=self.clock,
            new_id=lambda: self.ids.new("login"),
            emit=self._emit,
        )

    def logins_offered(self, container: str | None) -> bool:
        """Whether people may use their own logins (``agent_session_logins``):
        the platform's offer when ``container`` is None, else the workspace's
        too. Fails closed: no adapter, or an offer that cannot be read, is
        not offered. ``offer_check: false`` (single-user development) offers
        it."""
        if not self.offer_check:
            return True
        offers = self.offers
        if offers is None:
            return False
        try:
            return bool(offers.logins_offered(container))
        except Exception as exc:  # noqa: BLE001 - not offered when unreadable
            logger.warning(
                f"agent_session: the logins' offer could not be read ({type(exc).__name__})"
            )
            return False

    def who_asks(self, container: str | None) -> AskedBy | None:
        """Who makes this call, for a start in ``container`` that waits and is
        made for them later (``SessionCredentials.asked_by``): in process
        only."""
        return self.session_credentials.who_asks(container, current_call_context())

    def agent_asks(self, session_id: str) -> AskedBy | None:
        """Who asks for what follows from this call of the session's agent,
        made with its session key (``SessionCredentials.follows``): in process
        only. ``session_id`` is the one of the verified key, never a value of
        a request."""
        try:
            session = self.store.get_session(session_id)
        except StoredSessionNotFound:
            return None
        return self.session_credentials.agent_asks(session, current_call_context())

    # -- the offer --------------------------------------------------------------------

    def register_offer_check(self, offers: OfferCheck) -> None:
        """The host that knows the workspaces' offers (Nexus) registers its
        adapter at its start: until then, the check refuses, as
        ``UNAVAILABLE``: the engine does not serve sessions yet."""
        self.offers = offers

    def offer_refusal(
        self, container: str | None, model: str | None
    ) -> AgentSessionError | None:
        """Why the workspace of ``container`` refuses a session on ``model``
        (``FEATURE_NOT_OFFERED``, ``MODEL_NOT_OFFERED``), or None. Fails
        closed: no adapter yet (``UNAVAILABLE``), or an offer that cannot be read
        (``OFFER_NOT_READ``), refuses too: nobody said no, so the caller may try
        again."""
        if not self.offer_check:
            return None
        offers = self.offers
        if offers is None:
            return ServiceNotRunningError(NO_OFFER_CHECK)
        try:
            if not offers.feature_offered(container):
                return FeatureNotOfferedError()
            if model is not None and not offers.model_offered(container, model):
                return ModelNotOfferedError(model)
        except Exception as exc:  # noqa: BLE001 - refused, never let through
            logger.warning(
                f"agent_session: the workspace's offer could not be read ({type(exc).__name__})"
            )
            return OfferNotReadError(OFFER_NOT_READ)
        return None

    def _offered(self, session: Session) -> bool:
        """Before a prompt or a resume is accepted: whether the workspace offers
        ``session``. An offer that is not known (``ServiceNotRunningError``) refuses
        the call, so that its caller can make it again. A no is the runner's to
        say: an ``offer_refused`` event."""
        model = session.profile.model if session.profile is not None else None
        refusal = self.offer_refusal(session.container, model)
        if isinstance(refusal, ServiceNotRunningError):
            raise refusal
        return refusal is None

    def _require_use(self, container: str | None) -> None:
        """The caller may use agent sessions in the workspace of ``container``
        (``OfferCheck.caller_may_use``, in this call), or
        ``PermissionDeniedError``. A start, a resume, a prompt and an answer ask
        it: whoever calls the service (a route, a work run, a call over NATS).
        Fails closed: a check that cannot be made refuses too (no adapter yet:
        ``UNAVAILABLE``; one that fails: ``OFFER_NOT_READ``). Nothing is checked
        without the offer check (single-user development) or without IAM."""
        if not self.offer_check or not self._guard.enforcing:
            return
        offers = self.offers
        if offers is None:
            raise ServiceNotRunningError(NO_OFFER_CHECK)
        context = current_call_context()
        if context.on_behalf_of is not None and (
            self._is_agent_account(context.principal) or _is_engine(context.principal)
        ):
            # A work agent's account, and the engine that goes on for a person (a
            # start that waited, a landing), use the feature as that person: the
            # person is checked, as the account holds no feature itself (its own
            # side is its policy, on the session). A scope still narrows.
            context = replace(
                context,
                principal=context.on_behalf_of,
                on_behalf_of=None,
                audience=None,
                delegated_token=None,
            )
        try:
            with use_call_context(context):
                allowed = bool(offers.caller_may_use(container))
        except Exception as exc:
            logger.warning(
                "agent_session: the caller's use of the feature could not be "
                f"checked ({type(exc).__name__})"
            )
            raise OfferNotReadError(USE_NOT_READ) from exc
        if not allowed:
            raise PermissionDeniedError(
                "UseFeature", "agent_session", message=FEATURE_NOT_USABLE
            )

    def standing(
        self, session: Session, context: CallContext
    ) -> AgentSessionError | None:
        """Why the live agent of ``session`` may not go on, or None: the
        workspace's offer (``offer_refusal``), then its person, as IAM has them
        now (``PERSON_NOT_ALLOWED``: suspended or gone, without the use of the
        feature, or without ``Prompt`` on the session). Its owner may be a service
        account: it is asked for as one. ``context``: of the call that started the
        agent; only who its owner is counts, with the groups of their sign-in,
        never its token or its scope. Fails to neither side: an
        answer that could not be read is a ``ServiceNotRunningError``, and ends
        nothing."""
        model = session.profile.model if session.profile is not None else None
        refusal = self.offer_refusal(session.container, model)
        iam = self._guard.iam
        if refusal is not None or iam is None:
            return refusal
        person = next(
            (
                caller
                for caller in (context.user, context.principal)
                if caller is not None and caller.id == session.owner
            ),
            owner_principal(session.owner),
        )
        offers = self.offers if self.offer_check else None
        try:
            with use_call_context(
                CallContext(principal=person, container=session.container)
            ):
                allowed = iam.authorize(
                    self._guard.action("Prompt"),
                    self._guard.name("session", [session.owner, session.id]),
                ).allowed and (
                    offers is None or bool(offers.caller_may_use(session.container))
                )
            if allowed:
                return None
            barred = person.kind != "user" or _barred(iam, person.id)
        except Exception as exc:  # noqa: BLE001 - not known: nothing ends
            logger.warning(
                f"agent_session {session.id}: its person's rights could not be read "
                f"({type(exc).__name__})"
            )
            return OfferNotReadError(USE_NOT_READ)
        return PersonNotAllowedError(barred=barred)

    def _model_offered(self, container: str | None, model: str) -> bool:
        """For a list of profiles: whether the workspace offers the model."""
        if not self.offer_check:
            return True
        offers = self.offers
        if offers is None:
            return False
        try:
            return bool(offers.model_offered(container, model))
        except Exception:  # noqa: BLE001 - not offered when unreadable
            return False

    # -- the runner (the serving engine) ------------------------------------------------

    def take_waits_with(self, taker: WaitTaker | None) -> None:
        """The work service, which takes the waits of sessions under a
        ``work:project`` that a coordinator of their owner holds: the runner
        asks it as a request opens (async, at most ``TAKE_SECONDS``) and
        records the answer with the request (``Session.taken_requests``); such
        a request opens no "Needs you" item here. None: it takes none."""
        self.waits.take_with(taker)

    def on_logins_changed(self, listener: Callable[[str], object]) -> None:
        """``listener`` is called with a person's principal id once their logins
        may run more than before (a login added, a token replaced, a new order,
        room again): the work service starts again their coordinators refused
        for want of a login. In process only; it never raises into the write."""
        self.logins.on_logins_changed(listener)

    def start_runner(self, instance_id: str, *, reconcile: bool = False) -> None:
        """This engine serves: run agents, and clean a crashed runner's
        sessions; follow the drafts of the sandboxes (access requests) when a
        backend writes the policies. ``reconcile``: the engine has no job
        host (no NATS), so the runner runs the sandbox policy reconcile on a
        thread of its own (``InProcessReconcile``), when one is configured
        and a backend writes the policies."""
        self.runner.start(instance_id)
        if self.access_request_watchers and getattr(
            self.policy_ops.writer, "wired", True
        ):
            self.access_watchers.start()
        interval = self.sandbox_policy_reconcile_interval()
        if reconcile and interval:
            from naas_abi_core.services.agent_session.AgentSessionJobs import (
                InProcessReconcile,
            )

            if self.in_process_reconcile is None:
                self.in_process_reconcile = InProcessReconcile(self, interval)
            self.in_process_reconcile.start()

    def stop_runner(self) -> None:
        """Before the lease goes: end running turns with ``interrupted``.
        First the watchers: the stop signal, then one wait for all of them
        (``stop_seconds``, 5 s) while the loop still runs; then the runner.
        So the turns are interrupted up to ``stop_seconds`` later. A watcher
        still in an event write after the wait (it can wait
        ``2 * ACCESS_NOTE_SECONDS``) ends it on its own: the runner's stop
        does not wait for it."""
        if self.in_process_reconcile is not None:
            self.in_process_reconcile.stop()
        self.access_watchers.signal()
        if not self.access_watchers.join():
            logger.warning(
                "agent_session: a draft watcher did not end in time; it ends "
                "after its current read"
            )
        self.runner.stop()

    # -- enrolled machines: the transport to their nodes -------------------------

    @property
    def machine_transport(self) -> Any:
        """The transport to the machines' nodes (``services.agent_session.machines``),
        or None: this engine runs no session on a machine."""
        return getattr(self.transport, "on_machines", None)

    def attach_nodes(self, nc: Any, loop: Any) -> None:
        """The serving engine's NATS connection, on its own loop (the NATS
        primary, at its start): the machines' nodes are reached through it."""
        transport = self.machine_transport
        if transport is not None:
            transport.attach(nc, loop)

    def detach_nodes(self, nc: Any) -> None:
        transport = self.machine_transport
        if transport is not None:
            transport.detach(nc)

    # -- who ----------------------------------------------------------------------

    def _principal(self, action: str) -> str:
        """Whose the call is: its user, else its actor. A work agent's account
        (``iam.agent_accounts``: a coordinator, a thread's agent, a Master) acts
        for its person only: alone, it owns nothing (``PermissionDeniedError``
        on ``action``, the operation refused)."""
        context = current_call_context()
        if context.on_behalf_of is None and self._is_agent_account(context.principal):
            raise PermissionDeniedError(
                CATALOG.qualified(action),
                "agent_session",
                message=(
                    "A work agent's account acts on behalf of its person: it never "
                    "owns a session"
                ),
            )
        return call_subject() or ANONYMOUS_PRINCIPAL.id

    def _is_agent_account(self, principal: Any) -> bool:
        if principal.kind != "service_account":
            return False
        # Named by its id only (an engine token names its account too): the
        # name is IAM's (``agent_accounts.principal_name``).
        return is_agent_account(principal_name(principal, self._guard.iam))

    def _acting_account(self) -> str | None:
        """The service account that acts on behalf of the call's user, by id
        (a work agent's account, or any actor that is not first party); None
        when the user acts, or a first-party service (``api``, ``engine``) for
        them. The one that asked for it, for a start that waited. Recorded in
        the audit events, and on a session it starts (``_started_by``)."""
        if (asked := asked_before()) is not None:
            return asked.account
        context = current_call_context()
        principal = context.principal
        if (
            context.on_behalf_of is None
            or principal.kind != "service_account"
            or vouched_by_first_party(context)
        ):
            return None
        return principal.id

    def _acting_account_name(self) -> str | None:
        """The name of `_acting_account`, read at the start (its delegation
        carries it, else IAM's record); None when there is none or it has no
        name."""
        if self._acting_account() is None:
            return None
        if (asked := asked_before()) is not None:
            return asked.account_name
        return principal_name(current_call_context().principal, self._guard.iam)

    def _started_by(self) -> tuple[str | None, str | None]:
        """The account a session that starts now records, and its name: the one
        that asked for it, also when an agent of it caused the start (its
        person's agents keep the rule of a work agent's session)."""
        if (asked := current_asked()) is not None:
            return asked.account, asked.account_name
        return self._acting_account(), self._acting_account_name()

    def _emit(self, event: object) -> None:
        if self.services_wired and self.services.events_available():
            self.services.events.emit(event)

    def _engine_secret(self, name: str) -> str | None:
        with as_service_account("engine"):
            value = self.services.secret.get(name)
        return value if isinstance(value, str) else None

    def _activity_log(self) -> Any | None:
        if self.services_wired and self.services.activity_log_available():
            return self.services.activity_log
        return None

    def _record_activity(self, event_type: str, attributes: dict[str, Any]) -> None:
        """One entry of the activity log, by the call's user, else its actor
        (fail-open); ``acting_account``: the service account that acted for that
        user (a work agent's), as in the audit events' ``actor``."""
        if not (self.services_wired and self.services.activity_log_available()):
            return
        from naas_abi_core.services.activity_log.ActivityLogPort import ActivityEvent

        try:
            acting = self._acting_account()
            if acting is not None:
                attributes = {**attributes, "acting_account": acting}
            self.services.activity_log.record(
                ActivityEvent(
                    actor_id=call_subject() or ANONYMOUS_PRINCIPAL.id,
                    event_type=event_type,
                    attributes=attributes,
                )
            )
        except Exception as exc:  # noqa: BLE001 - the log is fail-open
            logger.warning(f"agent_session: {event_type} not recorded ({exc})")

    def _check(self, action: str, session_id: str) -> Session:
        try:
            session = self.store.get_session(session_id)
        except StoredSessionNotFound:
            raise SessionNotFoundError(session_id) from None
        self._guard.require(
            action,
            "session",
            [session.owner, session.id],
            not_found=lambda: SessionNotFoundError(session_id),
        )
        return session

    def _may_end(self, session: Session) -> bool:
        """The caller is an administrator who may end the sessions of other
        people where this one is (``EndSessions`` on its container's
        ``live_sessions/-``)."""
        iam = self._guard.iam
        if iam is None:
            return True
        try:
            name = resource_name(
                SERVICE,
                LIVE_SESSIONS,
                kind="singleton",
                container=session.container or PLATFORM,
            )
        except ValueError:
            return False  # it names no container that anyone administers
        return bool(iam.authorize(self._guard.action("EndSessions"), name).allowed)

    def _end(self, action: str, session_id: str) -> tuple[Session, str, bool]:
        """``_act`` for ``cancel``, ``stop`` and ``close``, and whether the call
        is an administrator's on a session of another person (``_may_end``). To
        anyone else, such a session is not found, or not theirs, as before."""
        assert action in ENDING_ACTIONS
        try:
            return (*self._act(action, session_id), False)
        except (SessionNotFoundError, PermissionDeniedError):
            # ``NotOwnerError`` is one: who reads every session owns only theirs.
            try:
                session = self.store.get_session(session_id)
            except StoredSessionNotFound:
                raise SessionNotFoundError(session_id) from None
            principal = self._principal(action)
            if principal == session.owner or not self._may_end(session):
                raise
            return session, principal, True

    def _seen(self, session: Session) -> Session:
        """The session as its ender may see it: whole with ``GetSession`` on it."""
        iam = self._guard.iam
        if (
            iam is None
            or iam.authorize(
                self._guard.action("GetSession"),
                self._guard.name("session", [session.owner, session.id]),
            ).allowed
        ):
            return session
        return session.seen_by_an_administrator()

    def _act(self, action: str, session_id: str) -> tuple[Session, str]:
        """A write: IAM, then only the owner (a platform admin reads only). A
        ``Cancel`` or a ``CloseSession`` by an account of ``CANCELS_FOR_OWNERS``
        for no user is IAM's alone."""
        session = self._check(action, session_id)
        principal = self._principal(action)
        if (
            self._guard.enforcing
            and principal != session.owner
            and not (action in FOR_OWNERS_ACTIONS and _cancels_for_owners())
        ):
            raise NotOwnerError(
                CATALOG.qualified(action),
                f"agent_session:session/{session.owner}/{session.id}",
                message="Only the owner of a session acts on it",
            )
        return session, principal

    # -- operations ----------------------------------------------------------------

    def start(
        self,
        *,
        workspace_id: str,
        profile_id: str,
        title: str | None = None,
        prompt: str | list[dict[str, Any]] | None = None,
        machine_id: str | None = None,
        direct: bool = False,
        repository: str | None = None,
        branch: str | None = None,
        credential: str | None = None,
        cut_from: Sequence[str] = (),
        effort: str | None = None,
        started_for: StartedFor | None = None,
    ) -> Session:
        """Write the session (``starting``) and return at once; the agent starts
        in the background, then takes the first prompt if given.

        ``credential``: ``organisation`` or one of the caller's own login ids
        (``AGENTS.md``, "The credential of a session"); checked here, before
        anything is written. None: the first entry of the caller's order that
        has room, chosen when the agent starts.

        ``repository`` (a ``source_control`` id: ``<owner>/<name>``, or
        ``<forge>:<owner>/<name>`` on a named forge) is cloned into the
        session's sandbox, on ``branch`` when given: checked out, or made from
        the first of ``cut_from`` that the remote has (none of them: the
        agent's start fails; empty: the default branch). They need sandboxes
        and no ``machine_id``; a branch needs a repository, and ``cut_from``
        a branch.

        ``effort``: the level to set at each start of the agent, in place of
        the profile's (a program that refuses it starts all the same).

        ``started_for``: the task that the caller starts it for. A label for
        its readers: it is not checked and grants nothing.

        ``machine_id``: run the agent on that enrolled machine of the caller,
        jailed (in the machine's sandbox) unless ``direct`` is asked and both
        the organisation and the machine's node allow it. The checks, in this
        order: the caller sees the machine and owns it (else 404), it is
        active (``MACHINE_REMOVED``), it is online (``MACHINE_OFFLINE``); then
        the mode."""
        principal = self._principal("StartSession")
        with _rights_read():
            self._guard.create(
                "StartSession",
                "session",
                [principal, "-"],
                not_found=lambda: SessionNotFoundError("-"),
            )
        content = text_content(prompt) if prompt else None
        iam = self._guard.iam
        container = iam.call_container() if iam is not None else None
        # The workspace whose profiles and offer apply: the call's container's,
        # never a request field (``workspace_id`` must name it).
        workspace = workspace_of(container) if self._guard.enforcing else workspace_id
        if (
            self._guard.enforcing
            and workspace is not None
            and workspace != workspace_id
        ):
            raise InvalidContentError(
                "workspace_id is not the workspace of the call's container"
            )
        machine: Machine | None = None
        missing: tuple[str, ...] = ()
        if machine_id:
            machine = self._machine_to_start_on(principal, machine_id)
            direct, missing = self._mode(machine, direct, workspace_id, container)
        elif direct:
            raise InvalidContentError(
                "Direct mode runs a session on one of your enrolled machines: "
                "give its machine_id"
            )
        repository, branch = repository or None, branch or None
        cut_from = tuple(cut_from or ())
        self._check_clone(repository, branch, machine_id, cut_from)
        self._require_use(container)
        self.runner.require_agents()
        self.profile_ops.require("UseProfile", container, profile_id)
        effort = self._effort(effort)
        profile = self.profiles.resolve(profile_id, workspace)  # PROFILE_NOT_FOUND
        if effort:
            profile = replace(profile, effort=effort)
        credential = self.session_credentials.checked(credential)
        self.session_credentials.check_choice(
            credential,
            profile=profile,
            owner=principal,
            container=container,
            machine_id=machine_id,
            context=current_call_context(),
        )
        refusal = self.offer_refusal(container, profile.model)
        if refusal is not None:
            # At once: no session, no agent, no sandbox. An offer that was not
            # read refused nothing.
            if not isinstance(refusal, ServiceNotRunningError):
                self._emit(
                    AgentSessionOfferRefused(
                        user=principal,
                        workspace_id=workspace,
                        profile_id=profile_id,
                        model=profile.model,
                        reason=refusal.code.lower(),
                        at="start",
                    )
                )
            raise refusal
        runner = self.runner
        now = self.clock.now()
        session_id = self.ids.new("session")
        started_by, started_by_name = self._started_by()
        # The place first: a start that finds none leaves no session.
        with runner.place_for(session_id):
            session = self.store.create_session(
                Session(
                    id=session_id,
                    owner=principal,
                    workspace_id=workspace_id,
                    container=container,
                    profile_id=profile_id,
                    title=title or "",
                    state=SessionState.STARTING,
                    created_at=now,
                    updated_at=now,
                    last_activity_at=now,
                    runner=runner.instance_id,
                    machine_id=machine.id if machine is not None else None,
                    direct=direct,
                    profile=profile,
                    repository=repository,
                    branch=branch,
                    cut_from=cut_from,
                    started_by=started_by,
                    started_by_name=started_by_name,
                    started_for=started_for,
                    # None: not recorded, as for a session stored before, or one on an
                    # enrolled machine, whose node gives its own credentials.
                    keys_given=() if machine is None else None,
                )
            )
            self._guard.place_new(
                "session", [principal, session.id], action="StartSession"
            )
            runner.start_session(
                session,
                content,
                placement=None if machine is None else self._placement(direct, missing),
                credential=credential,
            )
        self._emit(
            AgentSessionStarted(
                user=principal,
                actor=session.started_by,
                session_id=session.id,
                workspace_id=workspace_id,
                profile_id=profile_id,
            )
        )
        if machine is not None and direct:
            self._audit_direct_start(principal, session, machine)
        return session

    @staticmethod
    def _effort(effort: str | None) -> str | None:
        """An effort as a call gives it: a level's name, "" or None."""
        if effort and not effort_ok(effort):
            raise InvalidContentError(
                "An effort is a level of the program (low, high...): leave it out "
                "for the program's own default"
            )
        return effort

    def _check_clone(
        self,
        repository: str | None,
        branch: str | None,
        machine_id: str | None,
        cut_from: tuple[str, ...] = (),
    ) -> None:
        """A repository, a branch and where it is cut from: valid names, for
        a sandbox."""
        if repository is None and branch is None and not cut_from:
            return
        if self.sandboxes is None:
            raise InvalidContentError(
                "This deployment runs its agents in no sandbox: it clones no repository"
            )
        if machine_id:
            raise InvalidContentError(
                "A repository is cloned into a sandbox of ABI, not on a machine"
            )
        if repository is None or not repository_ok(repository):
            raise InvalidContentError(
                "A repository is <owner>/<name>, or <forge>:<owner>/<name>"
            )
        if branch is not None and not branch_name_ok(branch):
            raise InvalidContentError(
                "A branch is letters, digits, '.', '_', '-' and '/'"
            )
        if cut_from and (
            branch is None
            or len(cut_from) > MAX_CUT_FROM
            or not all(branch_name_ok(b) for b in cut_from)
        ):
            raise InvalidContentError(
                f"A branch is cut from 1 to {MAX_CUT_FROM} valid branch names, "
                "with a branch"
            )

    def _machine_to_start_on(self, principal: str, machine_id: str) -> Machine:
        """The caller's own machine, active and online."""
        if self.machine_transport is None:
            raise InvalidContentError(
                "This deployment runs no agent session on enrolled machines"
            )
        machine = self.machines.get(machine_id)  # GetMachine: 404 when not seen
        if machine.owner != principal:
            # Personal machines: only the owner runs sessions on one. A platform
            # admin who reads another's machine sees nothing to start on.
            raise MachineNotFoundError(machine_id)
        if machine.state != MachineState.ACTIVE:
            raise MachineRemovedError(f"Machine {machine_id} is removed")
        if not machine.online:
            raise MachineOfflineError(
                f"Machine {machine.name or machine_id} is offline: start abi-node up on it"
            )
        return machine

    def _mode(
        self,
        machine: Machine,
        asked: bool,
        workspace_id: str,
        container: str | None,
    ) -> tuple[bool, tuple[str, ...]]:
        """Direct mode only when the call asks for it, the organisation allows
        it and the machine's node allows it; else jailed. The parts that were
        missing for a call that asked."""
        if not asked:
            return False, ()
        missing = []
        if not self.direct_switch.allows_direct(
            workspace_id=workspace_id, container=container
        ):
            missing.append("organisation")
        if not machine.direct_allowed:
            missing.append("machine")
        return not missing, tuple(missing)

    @staticmethod
    def _placement(direct: bool, missing: tuple[str, ...]) -> dict[str, Any]:
        """What the first ``status`` event says of where and how the agent runs."""
        if direct:
            detail = "runs directly as the user on the machine, with no sandbox"
        elif missing:
            detail = "runs jailed, in the machine's sandbox: " + "; ".join(
                DIRECT_MISSING[part] for part in missing
            )
        else:
            detail = "runs jailed, in the machine's sandbox"
        placement: dict[str, Any] = {"direct": direct, "detail": detail}
        if missing:
            placement["direct_refused"] = list(missing)
        return placement

    def _machine_ready(self, session: Session) -> Machine | None:
        """Before the agent of a session on a machine starts again (a prompt on
        ``stopped``, a resume): its machine is active and online, and for a
        session in direct mode, direct mode is still allowed by the
        organisation and by the machine's node (else ``DirectModeOffError``:
        the mode of a session never changes). The machine when a new agent
        process starts in direct mode, else None."""
        if session.machine_id is None or self.runner.is_live(session.id):
            return None
        try:
            machine = self.machines.store.get_machine(session.machine_id)
        except StoredMachineNotFound:
            raise MachineRemovedError(
                f"Machine {session.machine_id} is removed"
            ) from None
        if machine.state != MachineState.ACTIVE:
            raise MachineRemovedError(f"Machine {session.machine_id} is removed")
        if not self.machines.online(machine.id):
            raise MachineOfflineError(
                f"Machine {machine.name or machine.id} is offline: start abi-node up on it"
            )
        if not session.direct:
            return None
        _, missing = self._mode(machine, True, session.workspace_id, session.container)
        if missing:
            raise DirectModeOffError(
                "This session runs directly as its owner, and direct mode is now "
                "off: "
                + "; ".join(DIRECT_MISSING[part] for part in missing)
                + ". Its agent does not start again in a sandbox: start a new session"
            )
        return machine

    def _audit_direct_start(
        self, principal: str, session: Session, machine: Machine
    ) -> None:
        """Each new agent process of a session in direct mode is audited (a
        start, a prompt on ``stopped``, a resume): each one runs as the user."""
        self._emit(
            AgentSessionStartedDirectly(
                user=principal,
                session_id=session.id,
                workspace_id=session.workspace_id,
                profile_id=session.profile_id,
                machine_id=machine.id,
            )
        )

    def _release_on_machine(self, session: Session) -> None:
        """A closed session's sandbox (or folder) on its machine goes: the node
        gets ``close_session`` now, or again when it comes back."""
        transport = self.machine_transport
        if session.machine_id is None or transport is None:
            return
        try:
            machine = self.machines.store.get_machine(session.machine_id)
        except StoredMachineNotFound:
            return
        with self._node_lock:
            self._node_checks.pop(machine.id, None)  # its next heartbeat checks
        transport.release(machine, session.id)

    def _check_node_sessions(self, machine: Machine, facts: NodeFacts) -> None:
        """A heartbeat: each open session the node names that is closed, of
        another machine or unknown gets ``close_session``."""
        transport = self.machine_transport
        if transport is None or not facts.open_sessions:
            return
        named = frozenset(facts.open_sessions[:NODE_CHECK_SESSIONS])
        now = time.monotonic()
        with self._node_lock:
            checked = self._node_checks.get(machine.id)
            if (
                checked is not None
                and checked[0] == named
                and now - checked[1] < NODE_CHECK_SECONDS
            ):
                return
            self._node_checks[machine.id] = (named, now)
        with as_service_account("engine"):
            for session_id in sorted(named):
                if self.runner.is_live(session_id):
                    continue
                try:
                    session: Session | None = self.store.get_session(session_id)
                except StoredSessionNotFound:
                    session = None
                if (
                    session is None
                    or session.machine_id != machine.id
                    or session.state in FINAL_STATES
                ):
                    transport.release(machine, session_id)

    def prompt(self, session_id: str, content: str | list[dict[str, Any]]) -> str:
        """Start a turn; its id at once. On ``stopped``, the agent resumes first.
        ``content``: text blocks, and links to the session's own files
        (``add_file``)."""
        session, principal = self._act("Prompt", session_id)
        self._require_use(session.container)
        if session.state in FINAL_STATES:
            raise SessionClosedError(f"Session {session_id} is {session.state.value}")
        self.runner.require_agents()
        blocks = prompt_content(
            content,
            folder=self._paste_folder(session) if _has_links(content) else None,
            max_files=self.max_prompt_files,
            max_bytes=self.max_file_bytes,
        )
        offered = self._offered(session)
        direct_on = self._machine_ready(session)
        turn_id = self.runner.prompt(session, blocks, offered=offered)
        if direct_on is not None:
            self._audit_direct_start(principal, session, direct_on)
        self._emit(
            AgentSessionPrompted(
                user=principal,
                actor=self._acting_account(),
                session_id=session_id,
                turn_id=turn_id,
            )
        )
        return turn_id

    # -- a person's files -------------------------------------------------------------

    def _paste_folder(self, session: Session) -> str | None:
        """The session's paste folder, for the links of a prompt. A session
        whose transport cannot name one has no file to link to."""
        try:
            return self.transport.paste_folder(self.runner.file_target(session))
        except ValueError:
            raise InvalidContentError(
                "This session has no folder for files: a prompt cannot link to one"
            ) from None

    @property
    def max_file_bytes(self) -> int:
        """The size of one file, at most (``max_file_bytes``)."""
        return self.runner.settings.max_file_bytes

    @property
    def max_prompt_files(self) -> int:
        """The links of one prompt, at most (``max_prompt_files``)."""
        return self.runner.settings.max_prompt_files

    def _check_add_file(self, session_id: str, size: int | None) -> tuple[Session, str]:
        session, principal = self._act("AddFile", session_id)
        self._require_use(session.container)
        if session.state in FINAL_STATES:
            raise SessionClosedError(f"Session {session_id} is {session.state.value}")
        if session.machine_id:
            raise InvalidContentError(NO_FILES_ON_MACHINES)
        if size is not None and size < 0:
            raise InvalidContentError("A file's size is 0 or more bytes")
        if size is not None and size > self.max_file_bytes:
            raise FileTooBigError(
                f"A file has at most {self.max_file_bytes} bytes in this session"
            )
        return session, principal

    def authorize_add_file(self, session_id: str, size: int | None) -> None:
        """Refuse as ``add_file`` does, before any byte is read: the session
        (404, ``AddFile``, the owner only), its state, its machine, and the
        declared ``size``. The NATS primary asks it at an upload's open."""
        self._check_add_file(session_id, size)

    def add_file(
        self,
        session_id: str,
        *,
        name: str,
        content_type: str | None,
        data: bytes | Iterable[bytes],
        size: int | None = None,
    ) -> dict[str, Any]:
        """Write a person's file into the session's sandbox, in its paste
        folder, with a clean name (``paste_files.clean_name``); the ACP
        ``resource_link`` block of it, for a next prompt. Every state but
        ``closed`` and ``failed`` (on ``stopped``, the sandbox is made ready;
        no agent starts). Over ``max_file_bytes``: ``FILE_TOO_BIG``; a write
        that fails: ``FILE_WRITE_FAILED``; no runner here: ``UNAVAILABLE``.
        Audited by name and size, never content."""
        if isinstance(data, (bytes, bytearray, memoryview)):
            if size is None:
                size = len(data)
            chunks: Iterable[bytes] = [bytes(data)]
        else:
            chunks = data
        session, principal = self._check_add_file(session_id, size)
        clean = clean_name(name, content_type, self.clock.now())
        path, written = self.runner.put_file(session, clean, chunks)
        self._emit(
            AgentSessionFileAdded(
                user=principal,
                actor=self._acting_account(),
                session_id=session_id,
                file_name=clean,
                size=written,
            )
        )
        return resource_link(path, clean, content_type_ok(content_type), written)

    def read_file(self, session_id: str, path: str, *, max_bytes: int) -> SessionFile:
        """Read the regular file at ``path`` in the session's sandbox: an
        absolute path, as its agent sees it (see ``AGENTS.md``, "Files that ABI
        reads"). The owner only (``ReadFile``), in every state but ``closed``
        and ``failed`` (on ``stopped``, the sandbox is made ready; no agent
        starts); a session on an enrolled machine gives no file. Over
        ``max_bytes``: ``FILE_TOO_BIG``; a path refused: ``INVALID_REQUEST``;
        a read that fails: ``FILE_READ_FAILED``. The file is on the engine:
        close it once read. Audited by name and size, never content."""
        session, principal = self._act("ReadFile", session_id)
        self._require_use(session.container)
        if session.state in FINAL_STATES:
            raise SessionClosedError(f"Session {session_id} is {session.state.value}")
        if session.machine_id:
            raise InvalidContentError(NO_FILES_ON_MACHINES)
        if (
            not isinstance(max_bytes, int)
            or isinstance(max_bytes, bool)
            or max_bytes < 0
        ):
            raise InvalidContentError("A file's most bytes is 0 or more")
        checked_read_path(path)
        file = self.runner.read_file(session, path, max_bytes)
        self._emit(
            AgentSessionFileRead(
                user=principal,
                session_id=session_id,
                file_name=file.name,
                size=file.size,
            )
        )
        return file

    def answer(self, session_id: str, request_id: str, answer: Answer) -> None:
        """Answer an open permission (an option id) or question (accept with
        content, decline, cancel)."""
        session, principal = self._act("Answer", session_id)
        self._require_use(session.container)
        kind = self.runner.answer(session.id, request_id, answer, principal)
        self._emit(
            AgentSessionAnswered(
                user=principal,
                actor=self._acting_account(),
                session_id=session_id,
                request_id=request_id,
                request_kind=kind.value,
            )
        )

    def cancel(self, session_id: str) -> bool:
        """Cancel the running turn (its open permissions answer ``cancelled``);
        False when no turn runs. A process that does not run the runner gives
        ``UNAVAILABLE``, as ``prompt`` does. The audit event is emitted only
        when a turn was cancelled."""
        session, principal, for_another = self._end("Cancel", session_id)
        self.runner._require_loop()  # UNAVAILABLE
        cancelled = self.runner.cancel(session.id, principal)
        if cancelled:
            self._emit(
                AgentSessionCancelled(
                    user=principal,
                    actor=self._acting_account(),
                    session_id=session_id,
                    owner=session.owner if for_another else None,
                )
            )
        return cancelled

    def stop(self, session_id: str) -> Session:
        """Stop the session's agent: its turn is cancelled, its open requests
        close, and its place among the live agents is free when this returns.
        The session is ``stopped``: its sandbox and its files stay, and a
        prompt or a resume loads it again. One whose agent had no agent session
        yet is ``failed``: nothing can load it. An agent that its owner holds
        in a terminal goes on, and an ended session does not change. A process
        that does not run the runner gives ``UNAVAILABLE``, as ``cancel``.
        An administrator who may end the sessions of other people
        (``EndSessions``) ends the terminal too, and reads nothing of the
        session in the answer."""
        session, principal, for_another = self._end("Cancel", session_id)
        self.runner._require_loop()  # UNAVAILABLE
        if session.state in FINAL_STATES:
            return self._seen(session) if for_another else session
        stopped, cancelled = self.runner.stop_agent(
            session, principal, terminal=for_another
        )
        if cancelled or for_another:
            self._emit(
                AgentSessionCancelled(
                    user=principal,
                    actor=self._acting_account(),
                    session_id=session_id,
                    owner=session.owner if for_another else None,
                )
            )
        return self._seen(stopped) if for_another else stopped

    def resume(
        self,
        session_id: str,
        *,
        credential: str | None = None,
        effort: str | None = None,
    ) -> SessionState:
        """On ``stopped``: start the agent and load its session again.
        ``credential``: as at a start (checked before anything is done); None:
        the session's own, else the owner's order. ``effort``: the session's
        from now on (a live agent gets it too); empty: its profile's own, as
        at a start with none; None: no change."""
        with _rights_read():
            session, principal = self._act("Resume", session_id)
        effort = self._effort(effort)
        self._require_use(session.container)
        self.runner.require_agents()
        credential = self.session_credentials.checked(credential)
        if credential is not None:
            profile = session.profile or self.profiles.resolve(
                session.profile_id, session.workspace_id
            )
            self.session_credentials.check_choice(
                credential,
                profile=profile,
                owner=session.owner,
                container=session.container,
                machine_id=session.machine_id,
                context=current_call_context(),
            )
        offered = self._offered(session)
        direct_on = None
        if session.state not in FINAL_STATES:
            direct_on = self._machine_ready(session)
        state = self.runner.resume(session, credential, effort, offered=offered)
        self._emit(
            AgentSessionResumed(
                user=principal,
                actor=self._acting_account(),
                session_id=session.id,
                workspace_id=session.workspace_id,
                profile_id=session.profile_id,
            )
        )
        if direct_on is not None:
            self._audit_direct_start(principal, session, direct_on)
        return state

    def close(self, session_id: str) -> Session:
        """Stop the agent, close the waits, state ``closed``. Can be done again."""
        session, principal, for_another = self._end("CloseSession", session_id)
        if session.state in FINAL_STATES:
            return self._seen(session) if for_another else session
        closed = self.runner.close(session, principal)
        self._close_access_requests(session_id)
        self._release_on_machine(closed)
        self._emit(
            AgentSessionClosed(
                user=principal,
                actor=self._acting_account(),
                session_id=session_id,
                owner=session.owner if for_another else None,
            )
        )
        return self._seen(closed) if for_another else closed

    # -- the stop of all agents, and the sessions of other people ---------------------

    def list_live(self, *, workspace_id: str) -> builtins.list[Session]:
        """The live sessions of the workspace, and those that start again by
        themselves, where the caller may end them (``EndSessions``, checked on
        the container of each), newest first. Never more than an administrator
        sees of one (``Session.seen_by_an_administrator``). One that runs on an
        engine is in the list however many others the workspace had."""
        found = {s.id: s for s in self.store.sessions_in_states(LIVE_STATES)}
        for waiting in self.store.sessions_waiting(
            self.clock.now() + timedelta(days=EVERY_WAIT_DAYS)
        ):
            found.setdefault(waiting.id, waiting)
        rows = [
            session.seen_by_an_administrator()
            for session in found.values()
            if session.workspace_id == workspace_id and self._may_end(session)
        ]
        return sorted(rows, key=lambda s: s.created_at, reverse=True)

    def _stopper(self) -> str:
        """Who stops all agents or allows them again: a person, never an account
        (a module's or an agent's) for no one."""
        self._guard.require("StopAllAgents", "service")
        principal = self._principal("StopAllAgents")
        if self._guard.enforcing and current_call_context().user is None:
            raise PermissionDeniedError(
                CATALOG.qualified("StopAllAgents"),
                self._guard.name("service"),
                message=ONLY_A_PERSON,
            )
        return principal

    def _write_agents_stop(
        self, change: Callable[[AgentsStop], AgentsStop]
    ) -> AgentsStop:
        """``change`` of what is stored, as it is then: a change made meanwhile
        is read, never lost."""
        for _ in range(STOP_WRITES):
            try:
                return self.store.put_agents_stop(change(self.store.get_agents_stop()))
            except StoreConflict:
                continue
        raise ServiceNotRunningError(
            "The stop of all agents is changed by others now: try again"
        )

    def stop_all_agents(self, reason: str = "") -> AgentsStop:
        """Stop every agent of the platform, and start none until
        ``allow_agents_again``. The stop is stored first: from then on no start,
        no prompt and no resume is taken, and an agent that comes up finds it.
        Then each live agent ends, the terminals too, with its turn
        ``interrupted`` and its credentials taken away, and no session starts
        again by itself after a usage limit. An agent of another engine ends at
        that engine's next check. Can be done again."""
        principal = self._stopper()
        reason = reason.strip()[:MAX_STOP_REASON]
        now = self.clock.now()
        ended: list[str] = []
        stored = self._write_agents_stop(
            lambda current: AgentsStop(
                stopped=True,
                by=principal,
                at=now,
                reason=reason,
                version=current.version,
            )
        )
        try:
            self.runner.stop_all(principal, ended)
        except TimeoutError:
            # The stop holds: each agent was told to end, and still does.
            logger.warning(
                "agent_session: all agents are stopped, and one of them takes long "
                "to end"
            )
        finally:
            # Whatever failed since: the agents it ended are in the audit record.
            count = len(ended)
            self._emit(
                AllAgentsStopped(
                    user=principal,
                    actor=self._acting_account(),
                    reason=reason or None,
                    count=count,
                )
            )
            self._record_activity(
                "agent_session.stop_all_agents", {"reason": reason, "ended": count}
            )
        if not ended:
            return stored
        try:
            return self._write_agents_stop(
                lambda current: (
                    replace(current, ended=current.ended + len(ended))
                    if current.stopped
                    else current
                )
            )
        except Exception as exc:  # noqa: BLE001 - the stop itself is stored
            logger.warning(
                "agent_session: how many agents the stop ended was not stored with "
                f"it ({type(exc).__name__})"
            )
            return replace(stored, ended=len(ended))

    def allow_agents_again(self, reason: str = "") -> AgentsStop:
        """A person ends the stop of all agents. Nothing that it ended starts by
        itself: who wants a session again prompts or resumes it."""
        principal = self._stopper()
        reason = reason.strip()[:MAX_STOP_REASON]
        if not self.store.get_agents_stop().stopped:
            return self.store.get_agents_stop()
        now = self.clock.now()
        stored = self._write_agents_stop(
            lambda current: AgentsStop(
                stopped=False,
                by=principal,
                at=now,
                reason=reason,
                version=current.version,
            )
        )
        self._emit(
            AllAgentsAllowedAgain(
                user=principal, actor=self._acting_account(), reason=reason or None
            )
        )
        self._record_activity("agent_session.allow_agents_again", {"reason": reason})
        return stored

    def agents_stop(self) -> AgentsStop:
        """Whether all agents are stopped, as stored now."""
        self._guard.require("GetAgentsStop", "service")
        return self.store.get_agents_stop()

    # -- terminal takeover ------------------------------------------------------------

    def take_over(self, session_id: str, *, cancel_turn: bool = False) -> Session:
        """The owner takes the agent over in its own TUI, on a PTY in the same
        sandbox and on the same ACP session (state ``taken_over``). During a
        turn only with ``cancel_turn`` (else ``TURN_RUNNING``). A profile with
        no ``terminal``, an agent that cannot load its session, or a session
        on a machine: ``TAKEOVER_UNSUPPORTED``."""
        session, principal = self._act("TakeOver", session_id)
        self._require_use(session.container)
        self.runner.require_agents()
        return self.runner.take_over(session, principal, cancel_turn=cancel_turn)

    def give_back(self, session_id: str) -> Session:
        """End the TUI and start the agent again with ``session/load``; the
        TUI's turns become events (``source: terminal``). Not taken over:
        ``NOT_TAKEN_OVER``."""
        session, principal = self._act("TakeOver", session_id)
        self.runner.require_agents()
        return self.runner.give_back(session, principal)

    def attach_terminal(
        self, session_id: str, *, cols: int, rows: int
    ) -> TerminalStream:
        """A terminal stream of the session's TUI for one browser tab (in
        process; over NATS, the same through the primary). Its ``give_back``
        is the caller's ``give_back``, checked again. Never call a stream's
        methods from the runner's own loop."""
        size = TerminalSize(cols, rows)
        session, _principal = self._act("TakeOver", session_id)
        # Each line in the TUI is a model turn: the caller's use is checked.
        self._require_use(session.container)
        tab = self.runner.attach_terminal(session.id, size)
        context = current_call_context()

        def give_back() -> None:
            with use_call_context(context):
                self.give_back(session_id)

        tab.on_give_back = give_back
        return tab

    def list(
        self,
        *,
        workspace_id: str | None = None,
        state: SessionState | None = None,
        repository: str | None = None,
        branch: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> SessionPage:
        """The caller's own sessions, newest first; of one repository and on one
        branch when given (the ones their start named)."""
        page = self.store.list_sessions(
            owner=self._principal("ListSessions"),
            workspace_id=workspace_id,
            state=state,
            repository=repository,
            branch=branch,
            cursor=cursor,
            limit=limit,
        )
        return SessionPage(
            items=self._guard.filter(
                "ListSessions", "session", page.items, lambda s: [s.owner, s.id]
            ),
            cursor=page.cursor,
        )

    def list_all(
        self,
        *,
        workspace_id: str | None = None,
        state: SessionState | None = None,
        repository: str | None = None,
        branch: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> SessionPage:
        """Every user's sessions (platform admin), newest first."""
        page = self.store.list_sessions(
            workspace_id=workspace_id,
            state=state,
            repository=repository,
            branch=branch,
            cursor=cursor,
            limit=limit,
        )
        items = self._guard.filter(
            "ListAllSessions", "session", page.items, lambda s: [s.owner, s.id]
        )
        if items:
            # An administrator read every person's sessions: how many, not which.
            self._emit(
                AllSessionsListed(
                    user=call_subject(),
                    workspace_id=workspace_id,
                    state=state.value if state is not None else None,
                    count=len(items),
                )
            )
        return SessionPage(items=items, cursor=page.cursor)

    def get(self, session_id: str) -> Session:
        """The session. One whose agent this engine brings up again (a resume, or a
        prompt on ``stopped``) reads ``starting``: the store says ``stopped`` until
        the agent is up, and the session has not ended. Only ``get`` does it: ``list``
        and ``list_all`` give the stored state, which their ``state`` filter reads."""
        session = self._check("GetSession", session_id)
        if session.state == SessionState.STOPPED and self.runner.is_live(session.id):
            return session.but(state=SessionState.STARTING)
        return session

    def events(
        self, session_id: str, *, after_seq: int = 0, limit: int = 100
    ) -> builtins.list[SessionEvent]:
        """A page of stored events, in ``seq`` order."""
        self._check("ReadEvents", session_id)
        return self.store.read_events(session_id, after_seq=after_seq, limit=limit)

    def stream(self, session_id: str, *, after_seq: int = 0) -> EventStream:
        """Stored events after ``after_seq``, then live ones (close it after use)."""
        self._check("ReadEvents", session_id)
        return EventStream(
            self.store,
            self.publisher,
            session_id,
            after_seq,
            self.stream_poll_seconds,
            may_read=lambda: self._check("ReadEvents", session_id),
        )

    # -- ABI tools over MCP (in process: the MCP route of the serving engine) --------

    def mcp_session(self, resource: str | None) -> Session:
        """The live session that a session key is bound to (``resource``, from
        the verified key or its token), for the MCP route. The key must be the
        session's current one: a session that is not live (stopped, closed,
        failed), a key replaced or expired, a session of another user, or one
        the caller cannot read is ``McpKeyRefusedError`` (401), with one
        message. A revoked key fails here at once, also while a token bought
        with it is still valid: the session no longer names it. The key
        before a rotation is also taken until its grace ends (``previous``
        on the record), so that a call in flight ends."""
        parsed = parse_mcp_resource(resource)
        if parsed is None:
            raise McpKeyRefusedError()
        session_id, ref = parsed
        try:
            session = self.store.get_session(session_id)
        except StoredSessionNotFound:
            raise McpKeyRefusedError() from None
        key = session.mcp_key
        try:
            principal = self._principal("GetSession")
        except PermissionDeniedError:
            raise McpKeyRefusedError() from None
        if (
            key is None
            or key.accepts(ref, self.clock.now()) is None
            or session.state not in LIVE_STATES
            or session.runner is None
            or (self._guard.enforcing and principal != session.owner)
        ):
            raise McpKeyRefusedError()
        try:
            self._check("GetSession", session_id)
        except (SessionNotFoundError, PermissionDeniedError):
            raise McpKeyRefusedError() from None
        return session

    def ask(
        self,
        session_id: str,
        message: str,
        *,
        choices: builtins.list[str] | None = None,
    ) -> str:
        """A question of the session's agent to its owner (the MCP tool
        ``ask``): the ``question`` event and its wait, as ``elicitation/create``
        writes them; its request id at once. The owner answers with
        ``answer`` (``accept`` with ``{"answer": ...}``, ``decline``,
        ``cancel``); a cancel or the end of the turn answers it ``cancel``.
        Only the owner, during a turn (``NO_TURN``)."""
        session, principal = self._act("AskUser", session_id)
        if session.state in FINAL_STATES:
            raise SessionClosedError(f"Session {session_id} is {session.state.value}")
        message = (message or "").strip()
        if not message or len(message) > QUESTION_CHARS:
            raise InvalidContentError(
                f"A question has 1 to {QUESTION_CHARS} characters"
            )
        if choices is not None and (
            len(choices) > MAX_CHOICES
            or any(
                not isinstance(c, str) or not c.strip() or len(c) > CHOICE_CHARS
                for c in choices
            )
            or len(set(choices)) != len(choices)
        ):
            raise InvalidContentError(
                f"At most {MAX_CHOICES} different choices of 1 to "
                f"{CHOICE_CHARS} characters"
            )
        request_id = self.runner.open_question(
            session.id, {"message": message, "schema": question_schema(choices)}
        )
        # The request and how many choices: never the question's text.
        self._emit(
            AgentSessionQuestionAsked(
                user=principal,
                actor=self._acting_account(),
                session_id=session.id,
                request_id=request_id,
                choice_count=len(choices or ()),
            )
        )
        return request_id

    def withdraw_question(self, session_id: str, request_id: str) -> bool:
        """The asker's call ended before the answer (the MCP tool ``ask``):
        the question ``request_id`` answers ``cancel``, by the service. The
        same right as ``ask`` (``AskUser``); only a question that ``ask``
        opened. False when it is not open any more."""
        session, principal = self._act("AskUser", session_id)
        withdrawn = self.runner.withdraw_question(session.id, request_id)
        if withdrawn:
            self._emit(
                AgentSessionQuestionWithdrawn(
                    user=principal,
                    actor=self._acting_account(),
                    session_id=session.id,
                    request_id=request_id,
                )
            )
        return withdrawn

    # -- profiles -------------------------------------------------------------------

    def list_profiles(self, *, workspace_id: str) -> builtins.list[ProfileView]:
        """The built-in and workspace profiles the caller may list (``ListProfiles``),
        each with ``usable`` (``UseProfile``) and ``model_offered``."""
        return self.profile_ops.list(workspace_id)

    def direct_mode(self, *, workspace_id: str) -> bool:
        """Whether the organisation of the workspace of the call's container
        allows direct mode on enrolled machines (``DirectModeSwitch``). The
        caller may use agent sessions there (as a start: ``UseFeature``); the
        subject is ``ListMachines``'s, which every user holds."""
        workspace, container = self.profile_ops.scope(workspace_id)
        self._require_use(container)
        return self.direct_switch.allows_direct(
            workspace_id=workspace or "", container=container
        )

    def get_profile(
        self, profile_id: str, *, workspace_id: str, stored: bool = False
    ) -> ProfileView:
        """The profile a start uses (``GetProfile``); ``stored``: the
        workspace's stored copy, also one that a built-in profile hides."""
        return self.profile_ops.get(profile_id, workspace_id, stored=stored)

    def create_profile(
        self, profile_id: str, spec: ProfileSpec, *, workspace_id: str
    ) -> AgentProfile:
        """A workspace profile (``CreateProfile``, a Workspace Admin's). Its id is
        never a built-in id (``PROFILE_EXISTS``)."""
        return self.profile_ops.create(profile_id, spec, workspace_id)

    def update_profile(
        self,
        profile_id: str,
        spec: ProfileSpec,
        *,
        workspace_id: str,
        version: int | None = None,
    ) -> AgentProfile:
        """Replace what a workspace profile sets (``UpdateProfile``). A live
        session keeps the copy it started with."""
        return self.profile_ops.update(profile_id, spec, workspace_id, version)

    def delete_profile(
        self, profile_id: str, *, workspace_id: str, version: int | None = None
    ) -> None:
        """Delete a workspace profile (``DeleteProfile``). Its sessions keep
        their copies."""
        self.profile_ops.delete(profile_id, workspace_id, version)

    # -- sandbox policies -------------------------------------------------------------

    def get_sandbox_policy(
        self, *, container: str | None = None
    ) -> SandboxPolicyDocument:
        """The sandbox policy of the call's container (``GetSandboxPolicy``):
        an organisation's (the floor), a workspace's or a project's. Version 0
        with the defaults when none is stored."""
        return self.policy_ops.get(container)

    def update_sandbox_policy(
        self,
        document: SandboxPolicyDocument,
        *,
        container: str | None = None,
        if_version: int | None = None,
    ) -> SandboxPolicyUpdate:
        """Replace the sandbox policy of the call's container
        (``UpdateSandboxPolicy``) at ``if_version`` (the version read), then
        write the composed policy of each of its live sandboxes."""
        return self.policy_ops.update(document, container, if_version)

    def effective_sandbox_policy(
        self, *, container: str | None = None
    ) -> EffectiveSandboxPolicy:
        """What the sandboxes of the call's container get, with the entries
        left out and why (``GetSandboxPolicy``)."""
        return self.policy_ops.effective(container)

    # -- access requests --------------------------------------------------------------

    def answer_access(
        self,
        session_id: str,
        request_id: str,
        *,
        approve: bool,
        scope: str = SCOPE_SANDBOX,
    ) -> AccessRequest:
        """Approve or reject one access request of a session
        (``ApproveAccess`` on the session's container; its owner rejects with
        ``Answer``). ``scope``: ``sandbox`` (a grant of this sandbox),
        ``workspace`` or ``project`` (that level's ``allowed`` list; needs
        ``UpdateSandboxPolicy`` there too). Not pending: 409."""
        self.runner._require_loop()  # UNAVAILABLE: the events need the runner
        return self.access_ops.answer(session_id, request_id, approve, scope)

    def list_access_requests(
        self,
        *,
        container: str | None = None,
        state: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> AccessRequestPage:
        """The access requests of the sandboxes of the call's container,
        newest first (``ApproveAccess``)."""
        return self.access_ops.list(container, state, cursor, limit)

    def _close_access_requests(self, session_id: str) -> None:
        try:
            with as_service_account("engine"):
                self.access_ops.close_session(session_id)
        except Exception as exc:  # noqa: BLE001 - the scan closes them later
            logger.warning(
                f"agent_session {session_id}: access requests not closed "
                f"({type(exc).__name__})"
            )

    def sandbox_policy_reconcile_interval(self) -> int | None:
        """The interval of the reconcile job, or None for no job: none is
        configured, or no backend writes the policies (the writer's
        ``wired`` is False once the engine wired it)."""
        if not self.sandbox_policy_reconcile_seconds:
            return None
        if not getattr(self.policy_ops.writer, "wired", True):
            return None
        return self.sandbox_policy_reconcile_seconds

    def reconcile_sandbox_policies(self) -> dict[str, int]:
        """Write the composed policy of each live sandbox whose policy hash is
        not the composed one (the reconcile job in NATS mode, the runner's
        thread without NATS; on the engine that owns the service)."""
        return self.policy_ops.reconcile()


def _barred(iam: IIAMService, person: str) -> bool:
    """Whether ``person`` is suspended or gone: no group gives them a right."""
    with as_service_account("engine"):
        try:
            record = iam.resolve_user(person) or iam.get_principal(person)
        except IAMNotFoundError:
            return True
    return record.status != "active"
