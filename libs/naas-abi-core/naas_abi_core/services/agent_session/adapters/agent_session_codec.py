"""Sessions, events and prompts on the wire (``agent_session.v1``), both ways.

Shared by the NATS primary and its client. An event's data, and a question's
answer, travel as one JSON object (UTF-8): JSON keeps integers exact, which
``google.protobuf.Struct`` does not.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC
from typing import Any

from naas_abi_proto.agent_session.v1 import agent_session_pb2 as pb
from naas_abi_proto.vector_store.values import decode_object, encode_object

from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
    AccessRequest,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentInfo,
    AgentSettings,
    AgentsStop,
    AgentValue,
    Answer,
    EventKind,
    Session,
    SessionEvent,
    SessionState,
    SessionUsage,
    StartedFor,
    StopReason,
    TerminalLease,
    UsageWait,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    Login,
    LoginOrder,
    LoginState,
    UsageReading,
    UsageWindow,
)
from naas_abi_core.services.agent_session.MachinePorts import Machine, MachineState
from naas_abi_core.services.agent_session.ProfilePorts import (
    AgentProfile,
    ProfileSpec,
    ProfileView,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    DEFAULT_ACCESS,
    DEFAULT_PORT,
    DEFAULT_PROTOCOL,
    AllowedHost,
    ComposedSandboxPolicy,
    EffectiveSandboxPolicy,
    HostPattern,
    InactiveRule,
    Placement,
    PolicyRule,
    SandboxPolicyDocument,
)

# A follow frame closes once its events reach this size, or this count.
FRAME_BYTES = 512 * 1024
FRAME_EVENTS = 200


# -- sessions ---------------------------------------------------------------------------


def agents_stop_to_pb(stop: AgentsStop) -> pb.AgentsStop:
    message = pb.AgentsStop(
        stopped=stop.stopped, reason=stop.reason, ended=stop.ended, version=stop.version
    )
    if stop.by is not None:
        message.by = stop.by
    if stop.at is not None:
        message.at.FromDatetime(stop.at)
    return message


def pb_to_agents_stop(message: pb.AgentsStop) -> AgentsStop:
    return AgentsStop(
        stopped=message.stopped,
        by=_optional(message, "by"),
        at=message.at.ToDatetime(tzinfo=UTC) if message.HasField("at") else None,
        reason=message.reason,
        ended=message.ended,
        version=message.version,
    )


def session_to_pb(session: Session) -> pb.AgentSession:
    message = pb.AgentSession(
        id=session.id,
        owner=session.owner,
        workspace_id=session.workspace_id,
        profile_id=session.profile_id,
        state=session.state.value,
        title=session.title,
        open_requests=[
            pb.RequestRef(
                request_id=request_id,
                kind=kind,
                taken=request_id in session.taken_requests,
            )
            for request_id, kind in session.open_requests
        ],
        last_seq=session.last_seq,
        version=session.version,
        direct=session.direct,
    )
    message.created_at.FromDatetime(session.created_at)
    message.updated_at.FromDatetime(session.updated_at)
    message.last_activity_at.FromDatetime(session.last_activity_at)
    for name in (
        "container",
        "acp_session_id",
        "mode",
        "current_turn_id",
        "runner",
        "machine_id",
        "environment_id",
        "repository",
        "branch",
        "credential",
    ):
        value = getattr(session, name)
        if value is not None:
            setattr(message, name, value)
    lease = session.lease
    if lease is not None:
        message.lease.holder = lease.holder
        message.lease.since.FromDatetime(lease.since)
        if lease.writer is not None:
            message.lease.writer = lease.writer
        if lease.browser_at is not None:
            message.lease.browser_at.FromDatetime(lease.browser_at)
    if session.usage_wait is not None:
        # Only its time goes over the wire: what it sends then stays in the store.
        message.usage_wait_until.FromDatetime(session.usage_wait.until)
    settings = session.agent_settings
    if settings is not None:
        message.settings.program = settings.program
        value_to_pb(settings.model, message.settings.model)
        value_to_pb(settings.effort, message.settings.effort)
    if session.usage is not None:
        message.usage.SetInParent()
        for name in ("context_used", "context_size", "cost", "currency"):
            value = getattr(session.usage, name)
            if value is not None:
                setattr(message.usage, name, value)
    if session.last_stop_reason is not None:
        message.last_stop_reason = session.last_stop_reason.value
    if session.started_for is not None:
        started_for_to_pb(session.started_for, message.started_for)
    if session.agent is not None:
        message.agent.CopyFrom(
            pb.AgentInfo(
                name=session.agent.name,
                version=session.agent.version,
                protocol_version=session.agent.protocol_version,
                load_session=session.agent.load_session,
            )
        )
    return message


def started_for_to_pb(value: StartedFor, message: pb.StartedFor) -> None:
    message.task_id = value.task_id
    message.stage = value.stage
    message.agent = value.agent


def pb_to_started_for(message: pb.StartedFor) -> StartedFor:
    return StartedFor(task_id=message.task_id, stage=message.stage, agent=message.agent)


def value_to_pb(value: AgentValue, message: pb.AgentValue) -> None:
    for name in ("asked", "used", "option"):
        given = getattr(value, name)
        if given is not None:
            setattr(message, name, given)
    message.refused = value.refused


def pb_to_value(message: pb.AgentValue) -> AgentValue:
    return AgentValue(
        asked=_optional(message, "asked"),
        used=_optional(message, "used"),
        option=_optional(message, "option"),
        refused=message.refused,
    )


def _optional(message: Any, name: str) -> Any:
    return getattr(message, name) if message.HasField(name) else None


def pb_to_session(message: pb.AgentSession) -> Session:
    agent = None
    if message.HasField("agent"):
        agent = AgentInfo(
            name=message.agent.name,
            version=message.agent.version,
            protocol_version=message.agent.protocol_version,
            load_session=message.agent.load_session,
        )
    lease = None
    if message.HasField("lease"):
        lease = TerminalLease(
            holder=message.lease.holder,
            since=message.lease.since.ToDatetime(tzinfo=UTC),
            writer=_optional(message.lease, "writer"),
            browser_at=message.lease.browser_at.ToDatetime(tzinfo=UTC)
            if message.lease.HasField("browser_at")
            else None,
        )
    return Session(
        id=message.id,
        owner=message.owner,
        workspace_id=message.workspace_id,
        profile_id=message.profile_id,
        state=SessionState(message.state),
        created_at=message.created_at.ToDatetime(tzinfo=UTC),
        updated_at=message.updated_at.ToDatetime(tzinfo=UTC),
        last_activity_at=message.last_activity_at.ToDatetime(tzinfo=UTC),
        container=_optional(message, "container"),
        title=message.title,
        acp_session_id=_optional(message, "acp_session_id"),
        agent=agent,
        mode=_optional(message, "mode"),
        current_turn_id=_optional(message, "current_turn_id"),
        open_requests=tuple((r.request_id, r.kind) for r in message.open_requests),
        taken_requests=tuple(r.request_id for r in message.open_requests if r.taken),
        last_seq=message.last_seq,
        runner=_optional(message, "runner"),
        version=message.version,
        machine_id=_optional(message, "machine_id"),
        direct=message.direct,
        environment_id=_optional(message, "environment_id"),
        repository=_optional(message, "repository"),
        branch=_optional(message, "branch"),
        lease=lease,
        credential=_optional(message, "credential"),
        usage_wait=UsageWait(until=message.usage_wait_until.ToDatetime(tzinfo=UTC))
        if message.HasField("usage_wait_until")
        else None,
        settings=AgentSettings(
            program=message.settings.program,
            model=pb_to_value(message.settings.model),
            effort=pb_to_value(message.settings.effort),
        )
        if message.HasField("settings")
        else None,
        usage=SessionUsage(
            context_used=_optional(message.usage, "context_used"),
            context_size=_optional(message.usage, "context_size"),
            cost=_optional(message.usage, "cost"),
            currency=_optional(message.usage, "currency"),
        )
        if message.HasField("usage")
        else None,
        last_stop_reason=StopReason(message.last_stop_reason)
        if message.HasField("last_stop_reason")
        else None,
        started_for=pb_to_started_for(message.started_for)
        if message.HasField("started_for")
        else None,
    )


# -- events -----------------------------------------------------------------------------


def event_to_pb(event: SessionEvent) -> pb.AgentSessionEvent:
    message = pb.AgentSessionEvent(
        session_id=event.session_id,
        seq=event.seq,
        kind=event.kind.value,
        data=encode_object(event.data),
    )
    message.at.FromDatetime(event.at)
    if event.turn_id is not None:
        message.turn_id = event.turn_id
    return message


def pb_to_event(message: pb.AgentSessionEvent) -> SessionEvent:
    return SessionEvent(
        session_id=message.session_id,
        seq=message.seq,
        at=message.at.ToDatetime(tzinfo=UTC),
        kind=EventKind(message.kind),
        data=decode_object(message.data),
        turn_id=_optional(message, "turn_id"),
    )


def decode_frame(frame: bytes) -> tuple[list[SessionEvent], bool]:
    message = pb.FollowFrame.FromString(frame)
    return [pb_to_event(event) for event in message.events], message.end


# -- prompts and answers ---------------------------------------------------------------


def content_to_pb(content: str | list[dict[str, Any]]) -> list[pb.ContentBlock]:
    """A prompt's blocks. The service checks them: text blocks, and links to
    the session's own files."""
    if isinstance(content, str):
        return [pb.ContentBlock(type="text", text=content)]
    blocks = []
    for block in content:
        message = pb.ContentBlock(type=str(block.get("type", "text")))
        for field, key in _BLOCK_STRINGS:
            value = block.get(key)
            if isinstance(value, str):
                setattr(message, field, value)
        size = block.get("size")
        if isinstance(size, int) and not isinstance(size, bool):
            message.size = size
        blocks.append(message)
    return blocks


def pb_to_content(blocks: Iterable[pb.ContentBlock]) -> list[dict[str, Any]]:
    content: list[dict[str, Any]] = []
    for block in blocks:
        content.append(block_to_content(block))
    return content


def block_to_content(block: pb.ContentBlock) -> dict[str, Any]:
    value: dict[str, Any] = {"type": block.type}
    for field, key in _BLOCK_STRINGS:
        if block.HasField(field):
            value[key] = getattr(block, field)
    if block.HasField("size"):
        value["size"] = block.size
    return value


# A block's string fields, and their keys in an ACP block.
_BLOCK_STRINGS = (
    ("text", "text"),
    ("uri", "uri"),
    ("name", "name"),
    ("mime_type", "mimeType"),
)


def answer_to_pb(answer: Answer, request: pb.AnswerRequest) -> pb.AnswerRequest:
    if answer.option_id is not None:
        request.option_id = answer.option_id
    if answer.action is not None:
        request.action = answer.action
    if answer.content is not None:
        request.content = encode_object(answer.content)
    return request


def pb_to_answer(request: pb.AnswerRequest) -> Answer:
    return Answer(
        option_id=_optional(request, "option_id"),
        action=_optional(request, "action"),  # type: ignore[arg-type]
        content=decode_object(request.content) if request.HasField("content") else None,
    )


# -- machines ---------------------------------------------------------------------------


def machine_to_pb(machine: Machine) -> pb.Machine:
    message = pb.Machine(
        id=machine.id,
        owner=machine.owner,
        name=machine.name,
        account_id=machine.account_id,
        account_name=machine.account_name,
        os=machine.os,
        arch=machine.arch,
        node_version=machine.node_version,
        direct_allowed=machine.direct_allowed,
        state=machine.state.value,
        online=machine.online,
        subject_prefix=machine.subject_prefix,
    )
    message.created_at.FromDatetime(machine.created_at)
    if machine.last_seen_at is not None:
        message.last_seen_at.FromDatetime(machine.last_seen_at)
    if machine.removed_at is not None:
        message.removed_at.FromDatetime(machine.removed_at)
    return message


def pb_to_machine(message: pb.Machine) -> Machine:
    def at(name: str) -> Any:
        if not message.HasField(name):
            return None
        return getattr(message, name).ToDatetime(tzinfo=UTC)

    return Machine(
        id=message.id,
        owner=message.owner,
        name=message.name,
        account_id=message.account_id,
        account_name=message.account_name,
        subject_token=message.subject_prefix.rsplit(".", 1)[-1],
        os=message.os,
        arch=message.arch,
        node_version=message.node_version,
        direct_allowed=message.direct_allowed,
        state=MachineState(message.state),
        online=message.online,
        created_at=message.created_at.ToDatetime(tzinfo=UTC),
        last_seen_at=at("last_seen_at"),
        removed_at=at("removed_at"),
    )


# -- profiles ---------------------------------------------------------------------------


def spec_to_pb(spec: ProfileSpec) -> pb.ProfileSpec:
    message = pb.ProfileSpec(
        name=spec.name,
        description=spec.description,
        program=spec.program,
        model=spec.model,
        tools=list(spec.tools),
        prompt=spec.prompt,
        runs=spec.runs,
    )
    if spec.mode is not None:
        message.mode = spec.mode
    if spec.effort is not None:
        message.effort = spec.effort
    message.secrets.update(spec.secrets)
    message.env.update(spec.env)
    return message


def pb_to_spec_input(message: pb.ProfileSpec) -> dict[str, Any]:
    """The request fields of a spec, for ``spec_from_input`` (which checks them)."""
    return {
        "name": message.name,
        "description": message.description,
        "program": message.program,
        "model": message.model,
        "tools": list(message.tools),
        "prompt": message.prompt,
        "mode": _optional(message, "mode"),
        "runs": message.runs or "sandbox",
        "secrets": dict(message.secrets),
        "env": dict(message.env),
        "effort": _optional(message, "effort"),
    }


def pb_to_spec(message: pb.ProfileSpec) -> ProfileSpec:
    data = pb_to_spec_input(message)
    return ProfileSpec(
        name=data["name"],
        description=data["description"],
        program=data["program"],
        model=data["model"],
        tools=tuple(data["tools"]),
        prompt=data["prompt"],
        mode=data["mode"],
        runs=data["runs"],
        secrets=data["secrets"],
        env=data["env"],
        effort=data["effort"],
    )


def profile_to_pb(profile: AgentProfile) -> pb.AgentProfile:
    message = pb.AgentProfile(
        id=profile.id,
        spec=spec_to_pb(profile.spec),
        builtin=profile.builtin,
        version=profile.version,
    )
    for name in ("workspace_id", "container", "created_by"):
        value = getattr(profile, name)
        if value is not None:
            setattr(message, name, value)
    for name in ("created_at", "updated_at"):
        value = getattr(profile, name)
        if value is not None:
            getattr(message, name).FromDatetime(value)
    return message


def pb_to_profile(message: pb.AgentProfile) -> AgentProfile:
    def at(name: str) -> Any:
        if not message.HasField(name):
            return None
        return getattr(message, name).ToDatetime(tzinfo=UTC)

    return AgentProfile(
        id=message.id,
        spec=pb_to_spec(message.spec),
        builtin=message.builtin,
        workspace_id=_optional(message, "workspace_id"),
        container=_optional(message, "container"),
        version=message.version,
        created_by=_optional(message, "created_by"),
        created_at=at("created_at"),
        updated_at=at("updated_at"),
    )


def view_to_pb(view: ProfileView) -> pb.ProfileView:
    return pb.ProfileView(
        profile=profile_to_pb(view.profile),
        usable=view.usable,
        model_offered=view.model_offered,
        terminal=view.terminal,
        logins=list(view.logins),
        login_only=view.login_only,
    )


def pb_to_view(message: pb.ProfileView) -> ProfileView:
    return ProfileView(
        profile=pb_to_profile(message.profile),
        usable=message.usable,
        model_offered=message.model_offered,
        terminal=message.terminal,
        logins=tuple(message.logins),
        login_only=message.login_only,
    )


# -- sandbox policies ---------------------------------------------------------------------


def allowed_to_pb(entry: AllowedHost) -> pb.AllowedHost:
    return pb.AllowedHost(
        host=entry.host,
        port=entry.port,
        binaries=list(entry.binaries),
        protocol=entry.protocol,
        access=entry.access,
        note=entry.note,
    )


def pb_to_allowed(message: pb.AllowedHost) -> AllowedHost:
    protocol = message.protocol or DEFAULT_PROTOCOL
    access = message.access or ("full" if protocol == "tcp" else DEFAULT_ACCESS)
    return AllowedHost(
        host=message.host,
        port=message.port or DEFAULT_PORT,
        binaries=tuple(message.binaries),
        protocol=protocol,
        access=access,
        note=message.note,
    )


def pattern_to_pb(entry: HostPattern) -> pb.HostPattern:
    message = pb.HostPattern(host=entry.host)
    if entry.port is not None:
        message.port = entry.port
    return message


def pb_to_pattern(message: pb.HostPattern) -> HostPattern:
    return HostPattern(
        host=message.host, port=message.port if message.HasField("port") else None
    )


def sandbox_policy_to_pb(document: SandboxPolicyDocument) -> pb.SandboxPolicyDocument:
    message = pb.SandboxPolicyDocument(
        container=document.container,
        allowed=[allowed_to_pb(e) for e in document.allowed],
        blocked=[pattern_to_pb(e) for e in document.blocked],
        may_allow=[pattern_to_pb(e) for e in document.may_allow],
        access_requests=document.access_requests,
        direct_on_machines=document.direct_on_machines,
        version=document.version,
    )
    if document.updated_by:
        message.updated_by = document.updated_by
    if document.updated_at is not None:
        message.updated_at.FromDatetime(document.updated_at)
    return message


def pb_to_sandbox_policy(message: pb.SandboxPolicyDocument) -> SandboxPolicyDocument:
    return SandboxPolicyDocument(
        container=message.container,
        allowed=tuple(pb_to_allowed(e) for e in message.allowed),
        blocked=tuple(pb_to_pattern(e) for e in message.blocked),
        may_allow=tuple(pb_to_pattern(e) for e in message.may_allow),
        access_requests=message.access_requests
        if message.HasField("access_requests")
        else True,
        direct_on_machines=message.direct_on_machines,
        version=message.version,
        updated_by=_optional(message, "updated_by") or "",
        updated_at=message.updated_at.ToDatetime(tzinfo=UTC)
        if message.HasField("updated_at")
        else None,
    )


def rule_to_pb(rule: PolicyRule) -> pb.SandboxPolicyRule:
    return pb.SandboxPolicyRule(
        name=rule.name,
        host=rule.host,
        port=rule.port,
        binaries=list(rule.binaries),
        protocol=rule.protocol,
        access=rule.access,
        source=rule.source,
        note=rule.note,
    )


def pb_to_rule(message: pb.SandboxPolicyRule) -> PolicyRule:
    return PolicyRule(
        name=message.name,
        host=message.host,
        port=message.port,
        binaries=tuple(message.binaries),
        protocol=message.protocol,
        access=message.access,
        source=message.source,
        note=message.note,
    )


def effective_to_pb(effective: EffectiveSandboxPolicy) -> pb.EffectiveSandboxPolicy:
    return pb.EffectiveSandboxPolicy(
        container=effective.container,
        rules=[rule_to_pb(r) for r in effective.policy.rules],
        inactive=[
            pb.InactiveSandboxPolicyRule(
                rule=rule_to_pb(i.rule), reason=i.reason, detail=i.detail
            )
            for i in effective.policy.inactive
        ],
        hash=effective.policy.hash,
    )


def pb_to_effective(message: pb.EffectiveSandboxPolicy) -> EffectiveSandboxPolicy:
    return EffectiveSandboxPolicy(
        container=message.container,
        policy=ComposedSandboxPolicy(
            rules=tuple(pb_to_rule(r) for r in message.rules),
            inactive=tuple(
                InactiveRule(rule=pb_to_rule(i.rule), reason=i.reason, detail=i.detail)
                for i in message.inactive
            ),
            hash=message.hash,
        ),
    )


# -- access requests --------------------------------------------------------------------


def access_request_to_pb(request: AccessRequest) -> pb.AccessRequestRecord:
    rule = request.rule
    message = pb.AccessRequestRecord(
        id=request.id,
        session_id=request.session_id,
        sandbox_id=request.sandbox_id,
        container=request.container,
        organization=request.placement.organization,
        workspace=request.placement.workspace,
        project=request.placement.project,
        host=request.host,
        port=request.port,
        binary=request.binary,
        protocol=request.protocol,
        access=request.access,
        rule=pb.SandboxPolicyRule(
            name=str(rule.get("name") or ""),
            host=str(rule.get("host") or ""),
            port=int(rule.get("port") or 0),
            binaries=[str(b) for b in rule.get("binaries") or ()],
            protocol=str(rule.get("protocol") or ""),
            access=str(rule.get("access") or ""),
        ),
        state=request.state,
        reason=request.reason,
        owner=request.owner,
    )
    if request.decided_by:
        message.decided_by = request.decided_by
    if request.scope:
        message.scope = request.scope
    for name in ("created_at", "updated_at", "decided_at"):
        value = getattr(request, name)
        if value is not None:
            getattr(message, name).FromDatetime(value)
    return message


def pb_to_access_request(message: pb.AccessRequestRecord) -> AccessRequest:
    def at(name: str) -> Any:
        if not message.HasField(name):
            return None
        return getattr(message, name).ToDatetime(tzinfo=UTC)

    rule = message.rule
    return AccessRequest(
        id=message.id,
        chunk_id="",
        sandbox_id=message.sandbox_id,
        session_id=message.session_id,
        owner=message.owner,
        container=message.container,
        placement=Placement(
            organization=message.organization,
            workspace=message.workspace,
            project=message.project,
        ),
        host=message.host,
        port=message.port,
        binary=message.binary,
        protocol=message.protocol,
        access=message.access,
        rule={
            "name": rule.name,
            "host": rule.host,
            "port": rule.port,
            "protocol": rule.protocol,
            "access": rule.access,
            "binaries": list(rule.binaries),
        },
        state=message.state,
        reason=message.reason,
        decided_by=_optional(message, "decided_by") or "",
        scope=_optional(message, "scope") or "",
        created_at=at("created_at"),
        updated_at=at("updated_at"),
        decided_at=at("decided_at"),
    )


# -- own logins: metadata only (no message carries a token) -------------------------


def reading_to_pb(reading: UsageReading) -> pb.UsageReading:
    message = pb.UsageReading()
    message.read_at.FromDatetime(reading.read_at)
    for window in reading.windows:
        item = message.windows.add(name=window.name, utilization=window.utilization)
        if window.resets_at is not None:
            item.resets_at.FromDatetime(window.resets_at)
    if reading.extra_usage is not None:
        message.extra_usage = reading.extra_usage
    return message


def pb_to_reading(message: pb.UsageReading) -> UsageReading:
    return UsageReading(
        read_at=message.read_at.ToDatetime(tzinfo=UTC),
        windows=tuple(
            UsageWindow(
                name=w.name,
                utilization=w.utilization,
                resets_at=w.resets_at.ToDatetime(tzinfo=UTC)
                if w.HasField("resets_at")
                else None,
            )
            for w in message.windows
        ),
        extra_usage=message.extra_usage if message.HasField("extra_usage") else None,
    )


def login_to_pb(login: Login) -> pb.Login:
    message = pb.Login(
        id=login.id,
        owner=login.owner,
        kind=login.kind,
        name=login.name,
        state=login.state.value,
        acknowledgement_version=login.acknowledgement_version,
        key_id=login.key_id,
        usage_available=login.usage_available,
    )
    message.created_at.FromDatetime(login.created_at)
    message.updated_at.FromDatetime(login.updated_at)
    message.token_set_at.FromDatetime(login.token_set_at)
    message.acknowledged_at.FromDatetime(login.acknowledged_at)
    if login.out_until is not None:
        message.out_until.FromDatetime(login.out_until)
    if login.reading is not None:
        message.reading.CopyFrom(reading_to_pb(login.reading))
    if login.usage_checked_at is not None:
        message.usage_checked_at.FromDatetime(login.usage_checked_at)
    return message


def pb_to_login(message: pb.Login) -> Login:
    def at(name: str) -> Any:
        if not message.HasField(name):
            return None
        return getattr(message, name).ToDatetime(tzinfo=UTC)

    return Login(
        id=message.id,
        owner=message.owner,
        kind=message.kind,
        name=message.name,
        state=LoginState(message.state),
        created_at=message.created_at.ToDatetime(tzinfo=UTC),
        updated_at=message.updated_at.ToDatetime(tzinfo=UTC),
        token_set_at=message.token_set_at.ToDatetime(tzinfo=UTC),
        acknowledged_at=message.acknowledged_at.ToDatetime(tzinfo=UTC),
        acknowledgement_version=message.acknowledgement_version,
        key_id=message.key_id,
        out_until=at("out_until"),
        reading=pb_to_reading(message.reading) if message.HasField("reading") else None,
        usage_available=message.usage_available,
        usage_checked_at=at("usage_checked_at"),
    )


def order_to_pb(kind: str, entries: Iterable[str]) -> pb.LoginOrder:
    return pb.LoginOrder(kind=kind, entries=list(entries))


def pb_to_order(owner: str, message: pb.LoginOrder) -> LoginOrder:
    return LoginOrder(owner=owner, kind=message.kind, entries=tuple(message.entries))
