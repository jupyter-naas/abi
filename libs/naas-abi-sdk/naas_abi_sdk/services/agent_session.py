"""Agent sessions facade: start, prompt, answer, cancel, resume, close, list,
get, events, ``follow`` (the events from a ``seq``, then live ones) and
``add_file`` (a file in the session's sandbox, for a next prompt); and the
agent profiles of a workspace (``list_profiles``, ``get_profile``,
``create_profile``, ``update_profile``, ``delete_profile``); whether the
workspace's organisation allows direct mode on enrolled machines
(``direct_mode``); and the sandbox
policy of the call's container (``get_sandbox_policy``,
``update_sandbox_policy``, ``effective_sandbox_policy``); and the access
requests of the sandboxes (``answer_access``, ``list_access_requests``).

The serving engine runs the agents; every call goes to it over NATS. The
caller is the module (or the user it acts for); a session is personal to it.
``start`` places the session in the call's container, which must be the
workspace it names (``call_context``'s ``container``,
``abi:.../nexus:workspace/<id>``). A profile call reads that workspace too.
"""

from __future__ import annotations

import asyncio
import builtins
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

from google.protobuf.message import DecodeError
from naas_abi_proto.agent_session.v1 import agent_session_pb2 as pb

from naas_abi_sdk.services._codec import decode, message
from naas_abi_sdk.services._streams import open_stream
from naas_abi_sdk.services.errors import (
    ProviderUnavailable,
    ServiceError,
    domain_error,
)
from naas_abi_sdk.services.models import (
    AccessRequestPage,
    AccessRequestRecord,
    AgentProfile,
    AgentSession,
    AgentSessionEvent,
    AgentSessionPage,
    EffectiveSandboxPolicy,
    ProfileSpec,
    ProfileView,
    SandboxPolicyDocument,
)
from naas_abi_sdk.transport import RPCError

TRANSFER_PREFIX = "abi.svc.agent_session.v1.transfer"
FOLLOW = "follow"
ADD_FILE = "add_file"

# Refusals that opening a follow again can outlive: no engine for a moment (a
# handover), no room for a stream, a fault.
_TRANSIENT = frozenset(
    {"UNAVAILABLE", "RESOURCE_EXHAUSTED", "CAPACITY", "DEADLINE_EXCEEDED", "INTERNAL"}
)

_FIRST_DELAY = 0.05
_MAX_DELAY = 2.0
# A transfer up this long, or one that gave an event, ends an outage.
_HEALTHY_SECONDS = 5.0

Content = str | list[dict[str, Any]]


@dataclass
class SandboxPolicyUpdate:
    """A saved sandbox policy, and the live sandboxes whose policy was written
    (``sandboxes_failed``: the engine's reconcile job writes them later;
    ``sandboxes_pending``: still being written when the answer went)."""

    policy: SandboxPolicyDocument
    sandboxes_updated: int = 0
    sandboxes_failed: int = 0
    sandboxes_pending: int = 0


class FollowUnreadable(ServiceError):
    """A follow frame or event this client cannot read, or a gap in the
    ``seq``: raised at once, never retried."""


# The keys of an ACP block, and their fields in a ContentBlock.
_BLOCK_FIELDS = (
    ("text", "text"),
    ("uri", "uri"),
    ("name", "name"),
    ("mimeType", "mime_type"),
    ("size", "size"),
)


def _blocks(content: Content) -> list[dict[str, Any]]:
    """A prompt's blocks: text, and ``resource_link`` blocks that ``add_file``
    gave."""
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [
        {
            "type": str(block.get("type", "text")),
            **{field: block.get(key) for key, field in _BLOCK_FIELDS},
        }
        for block in content
    ]


def _content(block: pb.ContentBlock) -> dict[str, Any]:
    """A ContentBlock as an ACP block."""
    value: dict[str, Any] = {"type": block.type}
    for key, field in _BLOCK_FIELDS:
        if block.HasField(field):
            value[key] = getattr(block, field)
    return value


def _filter(
    workspace_id: str | None, state: str | None, cursor: str | None, limit: int
) -> pb.SessionFilter:
    return message(
        pb.SessionFilter,
        {
            "workspace_id": workspace_id,
            "state": state,
            "cursor": cursor,
            "limit": limit,
        },
    )


class AgentSessionService:
    """``client``: the engine's ``AgentSessionClient`` (``ABIClient.agent_session``)."""

    def __init__(self, client: Any) -> None:
        self._client = client

    async def _call(self, operation: str, request: Any) -> Any:
        try:
            return await getattr(self._client, operation)(request)
        except RPCError as exc:
            raise domain_error(exc) from exc

    async def start(
        self,
        *,
        workspace_id: str,
        profile_id: str,
        title: str | None = None,
        prompt: Content | None = None,
        machine_id: str | None = None,
        direct: bool = False,
        repository: str | None = None,
        branch: str | None = None,
    ) -> AgentSession:
        """The session, state ``starting``, at once; the agent starts on the
        serving engine, then takes ``prompt`` if given.

        ``machine_id``: run the agent on that enrolled machine of the caller
        (``MACHINE_OFFLINE`` when its node is away; not found when it is not
        the caller's). ``direct``: ask to run there directly as the user; the
        agent runs in the machine's sandbox unless the organisation and the
        machine's node allow it too. The session's ``direct`` is its real
        mode. ``repository`` (``<owner>/<name>`` of the platform's forge) is
        cloned into the session's sandbox, on ``branch`` when given (checked
        out, or made)."""
        request = message(
            pb.StartRequest,
            {
                "workspace_id": workspace_id,
                "profile_id": profile_id,
                "title": title,
                "prompt": _blocks(prompt) if prompt else [],
                "machine_id": machine_id,
                "direct": direct,
                "repository": repository,
                "branch": branch,
            },
        )
        return decode((await self._call("start", request)).session)

    async def prompt(self, session_id: str, content: Content) -> str:
        """Start a turn; its id at once (``TURN_RUNNING`` while one runs)."""
        request = message(
            pb.PromptRequest, {"session_id": session_id, "content": _blocks(content)}
        )
        return (await self._call("prompt", request)).turn_id

    async def answer(
        self,
        session_id: str,
        request_id: str,
        *,
        option_id: str | None = None,
        action: str | None = None,
        content: dict[str, Any] | None = None,
    ) -> None:
        """A permission: ``option_id``, one of the options offered. A question:
        ``action`` (``accept`` with ``content``, ``decline``, ``cancel``)."""
        request = message(
            pb.AnswerRequest,
            {
                "session_id": session_id,
                "request_id": request_id,
                "option_id": option_id,
                "action": action,
                "content": content,
            },
        )
        await self._call("answer", request)

    async def cancel(self, session_id: str) -> bool:
        """Cancel the running turn; False when no turn runs."""
        request = pb.CancelRequest(session_id=session_id)
        return (await self._call("cancel", request)).cancelled

    async def resume(self, session_id: str) -> str:
        """Start a stopped session's agent again; the session's state."""
        request = pb.ResumeRequest(session_id=session_id)
        return (await self._call("resume", request)).state

    async def close(self, session_id: str) -> AgentSession:
        request = pb.CloseRequest(session_id=session_id)
        return decode((await self._call("close", request)).session)

    async def add_file(
        self,
        session_id: str,
        *,
        name: str,
        data: bytes,
        content_type: str | None = None,
    ) -> dict[str, Any]:
        """Write ``data`` into the session's sandbox, in its paste folder, with
        a clean ``name``; the ACP ``resource_link`` block of the file. Give it
        in a next prompt's content: the agent reads the file with its own
        tools. A file has at most the engine's ``max_file_bytes`` (25 MB by
        default): more is refused before any byte is sent. Not sent again: an
        engine lost after the upload's start may have written the file."""
        metadata = pb.AddFile(
            session_id=session_id,
            name=name,
            content_type=content_type or "",
            size=len(data),
        )
        first: bytes | None = None
        async with open_stream(
            self._client,
            TRANSFER_PREFIX,
            ADD_FILE,
            metadata.SerializeToString(),
            upload=[data],
        ) as frames:
            if frames is None:
                raise ProviderUnavailable(
                    "UNAVAILABLE", "No engine serves agent sessions"
                )
            async for frame in frames:
                first = frame
                break
        if first is None:
            raise ServiceError(
                "FILE_WRITE_FAILED",
                "The engine gave no link back: the file may be written",
            )
        try:
            return _content(pb.ContentBlock.FromString(first))
        except DecodeError as exc:
            raise ServiceError(
                "FILE_WRITE_FAILED", f"An unreadable link: {exc}"
            ) from exc

    async def list(
        self,
        *,
        workspace_id: str | None = None,
        state: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> AgentSessionPage:
        """The caller's own sessions, newest first."""
        request = pb.ListRequest(filter=_filter(workspace_id, state, cursor, limit))
        return _page(await self._call("list", request))

    async def list_all(
        self,
        *,
        workspace_id: str | None = None,
        state: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> AgentSessionPage:
        """Every user's sessions (a platform admin), newest first."""
        request = pb.ListAllRequest(filter=_filter(workspace_id, state, cursor, limit))
        return _page(await self._call("list_all", request))

    async def get(self, session_id: str) -> AgentSession:
        request = pb.GetRequest(session_id=session_id)
        return decode((await self._call("get", request)).session)

    async def events(
        self, session_id: str, *, after_seq: int = 0, limit: int = 100
    ) -> builtins.list[AgentSessionEvent]:
        """A page of stored events after ``after_seq``, in ``seq`` order."""
        request = pb.EventsRequest(
            session_id=session_id, after_seq=after_seq, limit=limit
        )
        return [decode(e) for e in (await self._call("events", request)).events]

    # -- profiles ---------------------------------------------------------------

    async def list_profiles(self, *, workspace_id: str) -> builtins.list[ProfileView]:
        """The built-in and workspace profiles the caller may list, each with
        ``usable`` (the caller may start with it) and ``model_offered``."""
        request = pb.ListProfilesRequest(workspace_id=workspace_id)
        return [decode(v) for v in (await self._call("list_profiles", request)).items]

    async def direct_mode(self, *, workspace_id: str) -> bool:
        """Whether the organisation of the workspace allows direct mode on
        its people's enrolled machines (its sandbox policy's
        ``direct_on_machines``). A start checks it again, with the machine's
        node and the start's ``direct``."""
        request = pb.DirectModeRequest(workspace_id=workspace_id)
        return (await self._call("direct_mode", request)).organisation_allows

    async def get_profile(
        self, profile_id: str, *, workspace_id: str, stored: bool = False
    ) -> ProfileView:
        """``stored``: the workspace's stored profile, also one that a built-in
        profile with the same id hides (what ``update_profile`` changes)."""
        request = pb.GetProfileRequest(
            workspace_id=workspace_id, profile_id=profile_id, stored=stored
        )
        return decode((await self._call("get_profile", request)).profile)

    async def create_profile(
        self,
        profile_id: str,
        spec: ProfileSpec | dict[str, Any],
        *,
        workspace_id: str,
    ) -> AgentProfile:
        """A workspace profile (a workspace admin). ``spec`` names a program of
        the engine configuration and a model the workspace offers; its
        ``secrets`` map slots to secret names, never values."""
        request = pb.CreateProfileRequest(
            workspace_id=workspace_id,
            profile_id=profile_id,
            spec=message(pb.ProfileSpec, spec),
        )
        return decode((await self._call("create_profile", request)).profile)

    async def update_profile(
        self,
        profile_id: str,
        spec: ProfileSpec | dict[str, Any],
        *,
        workspace_id: str,
        version: int | None = None,
    ) -> AgentProfile:
        """Replace what the profile sets; at ``version`` (``PROFILE_CONFLICT``
        when it changed since), or at the current one."""
        request = pb.UpdateProfileRequest(
            workspace_id=workspace_id,
            profile_id=profile_id,
            spec=message(pb.ProfileSpec, spec),
        )
        if version is not None:
            request.version = version
        return decode((await self._call("update_profile", request)).profile)

    async def delete_profile(
        self, profile_id: str, *, workspace_id: str, version: int | None = None
    ) -> None:
        request = pb.DeleteProfileRequest(
            workspace_id=workspace_id, profile_id=profile_id
        )
        if version is not None:
            request.version = version
        await self._call("delete_profile", request)

    # -- sandbox policies ---------------------------------------------------------
    # The policy of the call's container (an organisation, a workspace, a
    # project): make the call inside it (``call_context``'s ``container``).

    async def get_sandbox_policy(self) -> SandboxPolicyDocument:
        """The container's document (``version`` 0: none stored yet)."""
        request = pb.GetSandboxPolicyRequest()
        return decode((await self._call("get_sandbox_policy", request)).policy)

    async def update_sandbox_policy(
        self,
        policy: SandboxPolicyDocument | dict[str, Any],
        *,
        if_version: int | None = None,
    ) -> SandboxPolicyUpdate:
        """Replace the container's document, at ``if_version`` (the version
        read; ``SANDBOX_POLICY_CONFLICT`` when it changed since) or at the
        current one. Each live sandbox of the container gets the new policy."""
        request = pb.UpdateSandboxPolicyRequest(
            policy=message(pb.SandboxPolicyDocument, policy)
        )
        if if_version is not None:
            request.if_version = if_version
        response = await self._call("update_sandbox_policy", request)
        return SandboxPolicyUpdate(
            policy=decode(response.policy),
            sandboxes_updated=response.sandboxes_updated,
            sandboxes_failed=response.sandboxes_failed,
            sandboxes_pending=response.sandboxes_pending,
        )

    async def effective_sandbox_policy(self) -> EffectiveSandboxPolicy:
        """What the container's sandboxes get, with the entries left out and
        why."""
        request = pb.EffectiveSandboxPolicyRequest()
        return decode((await self._call("effective_sandbox_policy", request)).effective)

    # -- access requests ----------------------------------------------------------
    # A connection that a session's sandbox denies: the session shows it as an
    # ``access_request`` event, and an approver answers it.

    async def answer_access(
        self,
        session_id: str,
        request_id: str,
        *,
        approve: bool,
        scope: str = "sandbox",
    ) -> AccessRequestRecord:
        """Approve or reject one access request of a session. ``scope`` of an
        approval: ``sandbox`` (this sandbox only), ``workspace`` or
        ``project`` (that level's allowed list). Needs ``ApproveAccess`` on
        the session's container; the session's owner may reject without it.
        ``ACCESS_REQUEST_NOT_OPEN`` when it is answered or closed already."""
        request = pb.AnswerAccessRequest(
            session_id=session_id, request_id=request_id, approve=approve, scope=scope
        )
        return decode((await self._call("answer_access", request)).request)

    async def list_access_requests(
        self,
        *,
        state: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> AccessRequestPage:
        """The access requests of the sandboxes of the call's container,
        newest first (``ApproveAccess``). ``state``: ``pending``,
        ``approved``, ``rejected``, ``refused`` or ``closed``."""
        request = pb.ListAccessRequestsRequest(limit=limit)
        if state is not None:
            request.state = state
        if cursor is not None:
            request.cursor = cursor
        response = await self._call("list_access_requests", request)
        return AccessRequestPage(
            items=[decode(r) for r in response.items],
            cursor=response.cursor if response.HasField("cursor") else None,
        )

    async def follow(
        self,
        session_id: str,
        *,
        after_seq: int = 0,
        reconnect_seconds: float = 60.0,
    ) -> AsyncIterator[AgentSessionEvent]:
        """The session's events after ``after_seq``: stored, then live, with no
        gap and no duplicate, until the session is closed or failed.

        A follow ends when its engine drains (a deploy): it is opened again at
        once from the last ``seq`` received, on the next serving engine.
        Failures make an outage: an open or a follow that fails, or a follow
        that ends short with no event. Each is followed by a backoff (0.05 s,
        doubled, at most 2 s); after ``reconnect_seconds`` of one outage,
        ``ProviderUnavailable``. A follow that gives an event, or stays up 5 s,
        ends the outage. A refusal at the open (``NotFound``,
        ``PermissionDenied``), and a frame or an event this client cannot
        read, or a gap (``FollowUnreadable``), are raised at once, after the
        readable events before it.
        """
        last = max(0, after_seq)
        outage = _Outage(reconnect_seconds)
        while True:
            metadata = pb.Follow(session_id=session_id, after_seq=last)
            opened_at: float | None = None
            got = 0
            failure: Exception | None = None
            try:
                async with open_stream(
                    self._client, TRANSFER_PREFIX, FOLLOW, metadata.SerializeToString()
                ) as frames:
                    if frames is None:
                        raise ProviderUnavailable(
                            "UNAVAILABLE", "No engine serves agent sessions"
                        )
                    opened_at = time.monotonic()
                    async for frame in frames:
                        batch = _frame(frame)
                        for raw in batch.events:
                            if raw.seq <= last:
                                continue  # received before a reopen
                            # The events before an unreadable one are given first.
                            event = _event(raw, last)
                            last = raw.seq
                            got += 1
                            yield event
                        if batch.end:
                            return
            except FollowUnreadable:
                raise
            except Exception as exc:
                if (
                    opened_at is None
                    and isinstance(exc, ServiceError)
                    and exc.code not in _TRANSIENT
                ):
                    raise  # refused: NotFound, PermissionDenied...
                failure = exc
            try:
                if opened_at is None:
                    wait = outage.failed()
                else:
                    wait = outage.transfer_ended(
                        got=got,
                        up_seconds=time.monotonic() - opened_at,
                        failed=failure is not None,
                    )
            except _GiveUp:
                raise ProviderUnavailable(
                    "UNAVAILABLE", "No engine serves agent sessions"
                ) from failure
            if wait:
                await asyncio.sleep(wait)


class _GiveUp(Exception):
    pass


class _Outage:
    """The failures of one outage of a follow: the backoff, and the give-up
    timer. An outage ends when a transfer gives an event or stays up for
    ``_HEALTHY_SECONDS``: a later failure starts a new one."""

    def __init__(
        self, give_up_seconds: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.give_up_seconds, self.clock = give_up_seconds, clock
        self.since: float | None = None
        self.delay = _FIRST_DELAY

    def over(self) -> None:
        self.since, self.delay = None, _FIRST_DELAY

    def failed(self) -> float:
        """The wait before the next try; ``_GiveUp`` after ``give_up_seconds``."""
        now = self.clock()
        if self.since is None:
            self.since = now
        if now - self.since >= self.give_up_seconds:
            raise _GiveUp()
        delay, self.delay = self.delay, min(self.delay * 2, _MAX_DELAY)
        return delay

    def transfer_ended(self, *, got: int, up_seconds: float, failed: bool) -> float:
        """The wait before the follow opens again (0: at once). A transfer that
        failed, or ended short with no event, is a failure of the outage."""
        healthy = got > 0 or up_seconds >= _HEALTHY_SECONDS
        if healthy:
            self.over()
        if failed or not healthy:
            return self.failed()
        return 0.0


def _frame(frame: bytes) -> pb.FollowFrame:
    try:
        return pb.FollowFrame.FromString(frame)
    except DecodeError as exc:
        raise FollowUnreadable(
            "UNREADABLE_FOLLOW", f"An unreadable follow frame: {exc}"
        ) from exc


def _event(raw: pb.AgentSessionEvent, last: int) -> AgentSessionEvent:
    """The event after ``last``; ``FollowUnreadable`` for a gap or an event
    this client cannot read."""
    if raw.seq != last + 1:
        raise FollowUnreadable(
            "UNREADABLE_FOLLOW", f"The follow skipped to seq {raw.seq}"
        )
    try:
        return decode(raw)
    except ValueError as exc:
        raise FollowUnreadable(
            "UNREADABLE_FOLLOW", f"An unreadable event (seq {raw.seq}): {exc}"
        ) from exc


def _page(response: Any) -> AgentSessionPage:
    return AgentSessionPage(
        items=[decode(s) for s in response.items],
        cursor=response.cursor if response.HasField("cursor") else None,
    )
