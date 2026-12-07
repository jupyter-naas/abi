"""The receiver of OpenShell's OCSF records (OTLP/HTTP logs): it keeps the
decisions and records each one in the activity log, for the sandbox's owner.

HTTP-free: the host (Nexus) gives ``receive`` the request's
``Authorization``, content type, content encoding and body (at most
``max_body_bytes``, which the host enforces while it reads), and sends the
``Answer``. The steps:

1. **Bearer token.** The token is the value of the secret named
   ``token_secret``, read from the secret service as the engine (at most once
   a minute), and compared in constant time. No token, or another one: 401.
   The value is never logged nor put in an error.
2. **Body.** ``application/x-protobuf`` only (415 else), gzip or none (415
   else); over ``max_body_bytes``, after gzip too: 413; not an
   ``ExportLogsServiceRequest``: 400.
3. **Each record** (``OcsfRecords``): a body that is no OCSF record is refused
   (counted in the answer's partial success); a record that is no decision is
   dropped; a decision is marked once by its ``metadata.uid`` in the store
   (create-only: a record that comes twice is recorded once); its sandbox is
   found by the gateway's sandbox id (``SandboxDirectory``), and the event is
   recorded by the engine **on behalf of the sandbox's owner**, or by the
   engine alone when no owner is found.
4. A store that fails: 503, so the exporter sends the batch again; the
   records already marked are not recorded twice.
"""

from __future__ import annotations

import hmac
import threading
import time
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    current_call_context,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import Clock
from naas_abi_core.services.agent_session.sandbox_audit import OcsfRecords, OtlpLogs
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    LiveSandbox,
    SandboxPolicyStore,
    SandboxPolicyWriter,
)

#: The service account that records for the owner, and alone when no owner is found.
ACCOUNT = "engine"
PROTOBUF = "application/x-protobuf"
#: How long the token read from the secret service is used.
TOKEN_SECONDS = 60.0
#: How long a record's mark is kept: the gateway retries a batch for about 40 s.
RECORD_MARK_DAYS = 1
#: How often the receiver forgets the old marks (after a request).
FORGET_SECONDS = 3600.0

# google.rpc.Code
_INVALID_ARGUMENT, _UNAUTHENTICATED, _UNAVAILABLE = 3, 16, 14


@dataclass(frozen=True)
class SandboxAuditSettings:
    """``path``: where the host serves the receiver (the gateway posts to
    ``<path>/v1/logs``); ``token_secret``: the name of the secret that holds
    the bearer token; ``abi_identities``: more gateway subjects that are ABI's
    own (the writer's certificate subject is one already)."""

    path: str
    token_secret: str
    max_body_bytes: int = 4 * 1024 * 1024
    abi_identities: tuple[str, ...] = ()
    sandbox_cache_seconds: float = 300.0
    sandbox_refresh_seconds: float = 10.0

    @property
    def logs_path(self) -> str:
        return self.path.rstrip("/") + "/v1/logs"


@dataclass(frozen=True)
class Answer:
    status: int
    body: bytes
    content_type: str = PROTOBUF


def _error(status: int, code: int, message: str) -> Answer:
    return Answer(status=status, body=OtlpLogs.encode_status(code, message))


def unauthorized() -> Answer:
    """401: no bearer token, or another one."""
    return _error(401, _UNAUTHENTICATED, "Unauthorized")


def too_large() -> Answer:
    """413: a body over ``max_body_bytes``."""
    return _error(413, _INVALID_ARGUMENT, "The body is too large")


class StoreUnavailableError(RuntimeError):
    """The marks could not be written: the batch is answered 503."""


class SandboxDirectory:
    """The sandboxes of the gateway by its own sandbox id, from the writer's
    list (their labels and annotations): a small cache, listed again after
    ``cache_seconds``, or on a miss when the last list is older than
    ``refresh_seconds``."""

    def __init__(
        self,
        writer: SandboxPolicyWriter,
        *,
        cache_seconds: float = 300.0,
        refresh_seconds: float = 10.0,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._writer = writer
        self._cache_seconds = cache_seconds
        self._refresh_seconds = refresh_seconds
        self._monotonic = monotonic
        self._by_backend: dict[str, LiveSandbox] = {}
        self._listed_at: float | None = None
        self._listed_ok = False
        self._lock = threading.Lock()

    def _list(self, now: float) -> None:
        try:
            sandboxes = self._writer.live_sandboxes(None)
        except Exception as exc:  # noqa: BLE001 - the records go on, ownerless
            logger.warning(
                f"agent_session: the sandboxes were not listed for their records "
                f"({type(exc).__name__})"
            )
            self._listed_at = now
            self._listed_ok = False
            return
        self._by_backend = {s.backend_id: s for s in sandboxes if s.backend_id}
        self._listed_at = now
        self._listed_ok = True

    def _age(self) -> float | None:
        return None if self._listed_at is None else self._monotonic() - self._listed_at

    def _list_if_older(self, seconds: float) -> None:
        age = self._age()
        if age is None or age >= seconds:
            self._list(self._monotonic())

    def find(self, uid: str, name: str = "", workspace: str = "") -> LiveSandbox | None:
        """By the gateway's sandbox id, else by the gateway's workspace and
        sandbox name (``<workspace>.<name>`` is the environment id)."""
        if not uid and not (name and workspace):
            return None

        def match() -> LiveSandbox | None:
            if uid and uid in self._by_backend:
                return self._by_backend[uid]
            if name and workspace:
                wanted = f"{workspace}.{name}"
                for sandbox in self._by_backend.values():
                    if sandbox.id == wanted:
                        return sandbox
            return None

        with self._lock:
            self._list_if_older(self._cache_seconds)
            found = match()
            if found is None:
                # A sandbox made since the last list: list again, not too often.
                self._list_if_older(self._refresh_seconds)
                found = match()
            return found

    def gone(self, uid: str) -> bool:
        """Whether the gateway has no live sandbox ``uid`` (deleted, or being
        deleted), by a list at most ``refresh_seconds`` old. A list that
        failed: False (not known)."""
        with self._lock:
            self._list_if_older(self._refresh_seconds)
            return self._listed_ok and uid not in self._by_backend


class SandboxAuditReceiver:
    """See the module docstring."""

    def __init__(
        self,
        settings: SandboxAuditSettings,
        *,
        writer: SandboxPolicyWriter,
        store: SandboxPolicyStore,
        clock: Clock,
        activity_log: Callable[[], Any | None],
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self._writer = writer
        self._store = store
        self._clock = clock
        self._activity_log = activity_log
        self._monotonic = monotonic
        self.directory = SandboxDirectory(
            writer,
            cache_seconds=settings.sandbox_cache_seconds,
            refresh_seconds=settings.sandbox_refresh_seconds,
            monotonic=monotonic,
        )
        self._secret: Callable[[str], str | None] | None = None
        self._token: str | None = None
        self._token_at: float | None = None
        self._token_lock = threading.Lock()
        self._identities: tuple[str, ...] | None = None
        self._forgot_at: float | None = None

    @property
    def max_body_bytes(self) -> int:
        return self.settings.max_body_bytes

    @property
    def logs_path(self) -> str:
        return self.settings.logs_path

    # -- the token ----------------------------------------------------------------------

    def use_secrets(self, reader: Callable[[str], str | None]) -> None:
        """Where the token is read, by the secret's name (the engine wires
        the secret service)."""
        self._secret = reader
        self._token_at = None

    def _current_token(self) -> str | None:
        with self._token_lock:
            now = self._monotonic()
            if self._token_at is not None and now - self._token_at < TOKEN_SECONDS:
                return self._token
            token: str | None = None
            if self._secret is None:
                logger.warning(
                    "agent_session: the OCSF receiver has no secret service: every "
                    "request is refused"
                )
            else:
                try:
                    value = self._secret(self.settings.token_secret)
                    token = value.strip() if isinstance(value, str) else None
                except Exception as exc:  # noqa: BLE001 - refused: no token
                    logger.warning(
                        f"agent_session: the OCSF receiver's token secret "
                        f"{self.settings.token_secret} was not read ({type(exc).__name__})"
                    )
                if not token:
                    logger.warning(
                        f"agent_session: the OCSF receiver's token secret "
                        f"{self.settings.token_secret} is empty or missing: every "
                        "request is refused"
                    )
                    token = None
            self._token, self._token_at = token, now
            return token

    def authorized(self, authorization: str | None) -> bool:
        """``Authorization: Bearer <the token>``, compared in constant time."""
        token = self._current_token()
        if not token or not authorization:
            return False
        scheme, _, given = authorization.strip().partition(" ")
        if scheme.lower() != "bearer":
            return False
        return hmac.compare_digest(given.strip().encode("utf-8"), token.encode("utf-8"))

    # -- a request ----------------------------------------------------------------------

    def receive(
        self,
        *,
        authorization: str | None,
        content_type: str | None,
        content_encoding: str | None,
        body: bytes,
    ) -> Answer:
        """The answer to one ``POST <path>/v1/logs``."""
        if not self.authorized(authorization):
            return unauthorized()
        if len(body) > self.max_body_bytes:
            return too_large()
        kind = (content_type or "").split(";", 1)[0].strip().lower()
        if kind != PROTOBUF:
            return _error(415, _INVALID_ARGUMENT, "Only application/x-protobuf")
        encoding = (content_encoding or "").strip().lower()
        if encoding == "gzip":
            inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
            try:
                payload = inflater.decompress(body, self.max_body_bytes + 1)
            except zlib.error:
                return _error(400, _INVALID_ARGUMENT, "The body is not gzip")
            if len(payload) > self.max_body_bytes or inflater.unconsumed_tail:
                return too_large()
        elif encoding in ("", "identity"):
            payload = body
        else:
            return _error(415, _INVALID_ARGUMENT, "Only gzip or no encoding")
        try:
            records = OtlpLogs.decode(payload)
        except OtlpLogs.InvalidPayloadError as exc:
            return _error(400, _INVALID_ARGUMENT, str(exc))
        try:
            rejected, message = self.export(records)
        except StoreUnavailableError as exc:
            return _error(503, _UNAVAILABLE, str(exc))
        return Answer(status=200, body=OtlpLogs.encode_response(rejected, message))

    # -- the records --------------------------------------------------------------------

    def abi_identities(self) -> tuple[str, ...]:
        """The configured ones and the writer's (its certificate's subject),
        read once."""
        if self._identities is None:
            try:
                found = tuple(self._writer.gateway_identities())
            except Exception as exc:  # noqa: BLE001 - only the configured ones
                logger.warning(
                    f"agent_session: ABI's gateway identity was not read ({type(exc).__name__})"
                )
                found = ()
            identities = tuple(dict.fromkeys((*self.settings.abi_identities, *found)))
            if not identities:
                logger.warning(
                    "agent_session: ABI's gateway identity is not known: the "
                    "gateway's records of ABI's own calls are recorded as changes "
                    "outside ABI. Set ocsf_receiver.abi_identities"
                )
            self._identities = identities
        return self._identities

    def export(self, records: Iterable[OtlpLogs.LogRecord]) -> tuple[int, str]:
        """Handle the records of one request: the refused ones and why."""
        rejected, why = 0, ""
        kept = dropped = duplicates = 0
        for log_record in records:
            if (
                log_record.event_name == OtlpLogs.GAP_EVENT
                or OtlpLogs.GAP_DROPPED in log_record.attributes
            ):
                self._gap(log_record)
                continue
            if log_record.body is None:
                rejected, why = rejected + 1, "A log record has no text body"
                continue
            try:
                record = OcsfRecords.parse(log_record.body, log_record.attributes)
            except OcsfRecords.InvalidRecordError as exc:
                rejected, why = rejected + 1, str(exc)
                continue
            decision = OcsfRecords.classify(
                record,
                abi_identities=self.abi_identities(),
                sandbox_gone=self.directory.gone,
            )
            if decision.event_type is None:
                dropped += 1
                continue
            if not self._first(record.uid):
                duplicates += 1
                continue
            self._record(
                record, decision.event_type, OcsfRecords.attributes(record, decision)
            )
            kept += 1
        logger.debug(
            f"agent_session: OCSF records: {kept} recorded, {dropped} dropped, "
            f"{duplicates} again, {rejected} refused"
        )
        if rejected:
            why = f"{rejected} log records refused: {why}"
        self._forget_old_marks()
        return rejected, why

    def _forget_old_marks(self) -> None:
        """At most once an hour: forget the marks older than a day."""
        now = self._monotonic()
        if self._forgot_at is not None and now - self._forgot_at < FORGET_SECONDS:
            return
        self._forgot_at = now
        try:
            forgotten = self.forget_marks()
        except Exception as exc:  # noqa: BLE001 - the next hour tries again
            logger.warning(
                f"agent_session: old OCSF record marks were not forgotten ({type(exc).__name__})"
            )
            return
        if forgotten:
            logger.debug(f"agent_session: {forgotten} old OCSF record marks forgotten")

    def _first(self, key: str) -> bool:
        try:
            return self._store.first_record(key, self._clock.now())
        except Exception as exc:
            logger.warning(
                f"agent_session: an OCSF record was not marked ({type(exc).__name__}): "
                "the batch is refused, to come again"
            )
            raise StoreUnavailableError("The receiver's store is unavailable") from exc

    def _record(
        self,
        record: OcsfRecords.OcsfRecord,
        event_type: str,
        attributes: dict[str, Any],
    ) -> None:
        sandbox = self.directory.find(
            record.sandbox_uid, record.sandbox_name, record.gateway_workspace
        )
        if sandbox is not None:
            attributes.update(
                organization=sandbox.placement.organization,
                workspace=sandbox.placement.workspace,
                project=sandbox.placement.project,
                sandbox=sandbox.id,
                sandbox_uid=sandbox.backend_id,
            )
        else:
            attributes.update(
                sandbox_uid=record.sandbox_uid, sandbox_name=record.sandbox_name
            )
        owner = sandbox.owner if sandbox is not None else ""
        attributes["owner_found"] = bool(owner)
        self._log(
            event_type,
            attributes,
            owner=owner,
            at=_time(record.data.get("time")),
            correlation=_text(record.data.get("metadata"), "correlation_uid"),
        )

    def _gap(self, log_record: OtlpLogs.LogRecord) -> None:
        """OpenShell lost records before this batch: recorded once by the engine."""
        dropped = log_record.attributes.get(OtlpLogs.GAP_DROPPED)
        since = log_record.attributes.get(OtlpLogs.GAP_SINCE)
        logger.warning(
            f"agent_session: the OpenShell gateway lost {dropped} OCSF records"
        )
        if not self._first(f"gap:{since}:{dropped}"):
            return
        self._log(
            OcsfRecords.AUDIT_GAP,
            {"dropped": dropped, "since_unix_ms": since},
            owner="",
            at=None,
            correlation=None,
        )

    def _log(
        self,
        event_type: str,
        attributes: dict[str, Any],
        *,
        owner: str,
        at: datetime | None,
        correlation: str | None,
    ) -> None:
        log = self._activity_log()
        if log is None:
            return
        from naas_abi_core.services.activity_log.ActivityLogPort import ActivityEvent

        event = ActivityEvent(
            actor_id=owner or ACCOUNT,
            event_type=event_type,
            attributes=attributes,
            correlation_id=correlation or None,
            timestamp=at or datetime.now(UTC),
        )
        if owner:
            # The engine on behalf of the owner, as Nexus records for the
            # signed-in user: the event goes to the owner's log.
            context = CallContext(
                principal=service_account(ACCOUNT),
                on_behalf_of=user(owner),
                trace_id=current_call_context().trace_id,
            )
            with use_call_context(context):
                log.record(event)
        else:
            with as_service_account(ACCOUNT):
                log.record(event)

    def forget_marks(self) -> int:
        """Forget the record marks older than a day (the reconcile run)."""
        before = self._clock.now() - timedelta(days=RECORD_MARK_DAYS)
        return self._store.forget_records(before)


def _text(value: Any, key: str) -> str | None:
    found = value.get(key) if isinstance(value, dict) else None
    return str(found)[:300] if isinstance(found, str) and found else None


def _time(value: Any) -> datetime | None:
    """An OCSF ``time`` (ms since the epoch), when it is a plausible one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        at = datetime.fromtimestamp(value / 1000, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None
    if at.year < 2020 or at > datetime.now(UTC) + timedelta(days=1):
        return None
    return at
