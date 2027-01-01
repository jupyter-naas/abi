"""The sandbox policy writer of the OpenShell backend (``agent_session``'s
``SandboxPolicyWriter``), on the connection of an ``OpenShellAdapter``.

- ``live_sandboxes(container)``: ABI's sandboxes of an organisation (the
  OpenShell workspaces labelled with its ``abi.org``), of a workspace (its
  OpenShell workspace) or of a project (label ``abi.project``), read from the
  gateway; a sandbox that is being deleted is left out. Their placement comes
  from the raw annotations (``abi.org``, ``abi.workspace``, ``abi.project``),
  the hash of the policy ABI wrote last from ``abi.policy-hash``, the
  repositories that its git opens from ``abi.git-repositories`` (none: the one of
  its clone, ``abi.repository``), and
  ``backend_id`` is the gateway's sandbox id (``metadata.id``), which its OCSF
  records name.
- ``gateway_identities()``: the subject (CN) of ABI's client certificate,
  under which the gateway's records name ABI's own calls: as an ``Admin``
  when ABI is an mTLS operator, else as a ``User`` (``user:<subject>``).
- ``write(sandbox, policy)``: ``UpdateConfig`` with the whole policy, at the
  sandbox's ``metadata.resource_version`` (compare-and-set), with the new hash
  as an annotation. A sandbox changed meanwhile (``ABORTED``) or gone
  (``NOT_FOUND``) is a ``PolicyWriteConflict``: the service reads it again,
  composes again and writes again.
- Drafts (the rules a sandbox asks for): ``drafts`` reads the pending
  ``PolicyChunk``s (``GetDraftPolicy``), each as a ``DraftChunk`` (the host,
  port, protocol and access of its proposed rule's endpoint, its binaries,
  the binary that tried, and ``too_wide`` for a rule that gives more than
  that: more than one endpoint, port or binary, ``allowed_ips``, no port, or
  any other field that is set: the floor refuses it).
  ``approve_draft`` first limits the chunk's proposed rule to the public
  addresses (``EditDraftChunk``: ``allowed_ips`` = ``PUBLIC_ADDRESSES`` on
  each endpoint; the rule that the approval adds to the sandbox's policy is
  then as limited as the composed one), reads its new ``review_token``, and
  approves it (``ApproveDraftChunk``); ``reject_draft`` rejects one
  (``RejectDraftChunk``). A chunk not pending any more (``NOT_FOUND``,
  ``FAILED_PRECONDITION``, or gone from the pending ones after the edit) is
  ``DraftNotPending``. ``watch_drafts`` follows
  ``WatchSandbox`` with ``follow_events`` from a cursor.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from google.protobuf.unknown_fields import UnknownFieldSet
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    DEFAULT_ACCESS,
    DEFAULT_PORT,
    PUBLIC_ADDRESSES,
    ComposedSandboxPolicy,
    DraftChunk,
    DraftNotPending,
    DraftWatch,
    LiveSandbox,
    Placement,
    PolicyBase,
    PolicyWriteConflict,
    SandboxPolicySource,
    SandboxPolicyWriter,
    holds,
    placement_of,
)
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
    ANNOTATION_GIT_REPOSITORIES,
    ANNOTATION_ORG,
    ANNOTATION_OWNER,
    ANNOTATION_POLICY_HASH,
    ANNOTATION_PROJECT,
    ANNOTATION_WORKSPACE,
    LABEL_MANAGED,
    LABEL_ORG,
    LABEL_PROJECT,
    OpenShellAdapter,
    opened_repositories,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    WorkspaceNotFoundError,
)
from naas_abi_sdk.openshell.client import (
    OpenShellClient,
    OpenShellError,
    label_value,
    short_name,
    stubs,
)

#: Codes of an ``UpdateConfig`` that met another writer, or no sandbox.
_CONFLICT_CODES = frozenset({"ABORTED", "NOT_FOUND"})
#: Codes of a draft answer whose chunk is not pending any more, or is gone.
_NOT_PENDING_CODES = frozenset({"NOT_FOUND", "FAILED_PRECONDITION"})
_ACCESS = {
    "NETWORK_ACCESS_PRESET_READ_ONLY": "read-only",
    "NETWORK_ACCESS_PRESET_READ_WRITE": "read-write",
    "NETWORK_ACCESS_PRESET_FULL": "full",
}
#: The fields of a rule and of its binary that a request shows.
_RULE_FIELDS = frozenset({"name", "endpoints", "binaries"})
_BINARY_FIELDS = frozenset({"path"})
#: The fields of an endpoint that a request shows, or that ``_not_shown``
#: checks by their value. ``advisor_proposed`` gives nothing: it says that the
#: sandbox proposed the rule, and each chunk of a denied host has it.
_ENDPOINT_FIELDS = frozenset(
    {
        "host",
        "port",
        "ports",
        "protocol",
        "access",
        "enforcement",
        "allowed_ips",
        "advisor_proposed",
    }
)
#: The fields of a chunk that this version of ABI knows. An approval approves
#: the chunk, so one that a later gateway adds is refused. The known ones give
#: no more than the rule: the gateway's own notes, times, counts and state.
_CHUNK_FIELDS = frozenset(
    {
        "id",
        "status",
        "rule_name",
        "proposed_rule",
        "rationale",
        "security_notes",
        "confidence",
        "denial_summary_ids",
        "created_time",
        "decided_time",
        "stage",
        "supersedes_chunk_id",
        "hit_count",
        "first_seen_time",
        "last_seen_time",
        "binary",
        "validation_result",
        "rejection_reason",
        "application_error",
        "review_token",
        "current_effective_policy_hash",
        "candidate_effective_policy_hash",
        "current_effective_policy",
        "candidate_effective_policy",
    }
)
#: The protocols that a request shows; "" is a plain TCP connection.
_PROTOCOLS = {"": "tcp", "tcp": "tcp", "rest": "rest"}


def _other_field(message: Any, shown: frozenset[str]) -> str:
    """A field that ``message`` sets and that is not in ``shown``, else "". A
    field that this version of ABI does not know (a later gateway's) too."""
    for field, _value in message.ListFields():
        if field.name not in shown:
            return str(field.name)
    unknown = [str(field.field_number) for field in UnknownFieldSet(message)]
    return f"number {unknown[0]}, unknown to ABI" if unknown else ""


def _enum_name(message: Any, field: str) -> str:
    """The name of an enum field's value, or its number when this version of
    ABI does not know it."""
    value = getattr(message, field)
    known = message.DESCRIPTOR.fields_by_name[field].enum_type.values_by_number
    return str(known[value].name) if value in known else str(value)


def _not_shown(rule: Any) -> str:
    """Why a rule of one endpoint and one binary gives something that the
    request does not show, else ""."""
    parts = [(rule, _RULE_FIELDS)]
    parts += [(b, _BINARY_FIELDS) for b in rule.binaries]
    parts += [(e, _ENDPOINT_FIELDS) for e in rule.endpoints]
    for message, shown in parts:
        other = _other_field(message, shown)
        if other:
            return f"The rule sets a field that the request does not show ({other})"
    for endpoint in rule.endpoints:
        if endpoint.protocol not in _PROTOCOLS:
            return "The rule names a protocol that the request does not show"
        access = _enum_name(endpoint, "access")
        enforcement = _enum_name(endpoint, "enforcement")
        if endpoint.protocol == "rest":
            # A REST rule with no preset, or one that only audits, is not the
            # access that the request shows.
            if access not in _ACCESS:
                return "The rule names no access that the request shows"
            if enforcement != "NETWORK_ENFORCEMENT_MODE_ENFORCE":
                return "The rule does not enforce the access that the request shows"
        else:
            if access not in (
                "NETWORK_ACCESS_PRESET_UNSPECIFIED",
                "NETWORK_ACCESS_PRESET_FULL",
            ):
                return "The rule names an access that the request does not show"
            if enforcement not in (
                "NETWORK_ENFORCEMENT_MODE_UNSPECIFIED",
                "NETWORK_ENFORCEMENT_MODE_ENFORCE",
            ):
                return "The rule does not enforce the access that the request shows"
    return ""


def _port_of(endpoint: Any) -> int:
    """The endpoint's port; 0 when it names none."""
    return int(endpoint.port or (endpoint.ports[0] if len(endpoint.ports) else 0))


def too_wide(chunk: Any) -> str:
    """Why a ``PolicyChunk``'s proposed rule asks for more than the one
    connection of one process that its request shows, else "".
    ``ApproveDraftChunk`` adds the whole rule, and a person sees one host, one
    port, one binary, the protocol and the access. So these are refused:

    - more than one endpoint, port or binary, or another binary than the one
      that tried (or none);
    - addresses (``allowed_ips``) other than the public ones alone
      (``PUBLIC_ADDRESSES``, as ``approve_draft`` limits a rule);
    - port 0 (no port), or one over 65535;
    - a field of the chunk itself that ABI does not know (``_CHUNK_FIELDS``);
    - any other field that is set, on the rule, its binary or its endpoint
      (``_not_shown``): the credentials, TLS, the allow and deny rules, the
      path, MCP, and a field that a later gateway adds.

    The sandbox's own chunks (one denied connection each) have none of them; a
    rule that the agent in the sandbox proposes (the gateway's policy
    advisor), or one that the gateway copies from a rule for the same host,
    can."""
    other = _other_field(chunk, _CHUNK_FIELDS)
    if other:
        return f"The request sets a field that is not shown ({other})"
    rule = chunk.proposed_rule
    if len(rule.endpoints) > 1:
        return "The rule names more than one endpoint"
    if len(rule.binaries) > 1:
        return "The rule names more than one binary"
    paths = {b.path for b in rule.binaries if b.path}
    if chunk.binary and chunk.binary not in paths:
        return "The rule names another binary than the one that tried"
    if len(rule.endpoints):
        endpoint = rule.endpoints[0]
        ports = {int(p) for p in endpoint.ports}
        if endpoint.port or not ports:
            ports.add(int(endpoint.port))
        if len(ports) > 1:
            return "The rule names more than one port"
        if not all(0 < port < 65536 for port in ports):
            return "The rule names no valid port"
        if len(endpoint.allowed_ips) and list(endpoint.allowed_ips) != list(
            PUBLIC_ADDRESSES
        ):
            return "The rule names addresses (allowed_ips)"
    return _not_shown(rule)


def _connection(chunk: DraftChunk) -> tuple[object, ...]:
    """What an approval of a chunk lets through."""
    return (chunk.host, chunk.port, chunk.binaries, chunk.protocol, chunk.access)


def draft_of(chunk: Any) -> DraftChunk:
    """An OpenShell ``PolicyChunk`` as a ``DraftChunk``: its proposed rule's
    endpoint (a rule with none, or one of addresses only, has no host: the
    service refuses it), and ``too_wide`` when the rule asks for more than
    a request shows (the floor refuses it too). The port is the rule's own: 0
    when it names none, never the default one."""
    rule = chunk.proposed_rule
    endpoint = rule.endpoints[0] if len(rule.endpoints) else None
    binaries = tuple(b.path for b in rule.binaries if b.path)
    host, port, protocol, access = "", DEFAULT_PORT, "tcp", "full"
    if endpoint is not None:
        host = endpoint.host
        port = _port_of(endpoint)
        if endpoint.protocol == "rest":
            protocol = "rest"
            access = _ACCESS.get(_enum_name(endpoint, "access"), DEFAULT_ACCESS)
    return DraftChunk(
        id=chunk.id,
        host=host,
        port=port,
        binary=chunk.binary or (binaries[0] if binaries else ""),
        protocol=protocol,
        access=access,
        rule_name=chunk.rule_name or rule.name,
        binaries=binaries,
        status=chunk.status,
        review_token=chunk.review_token,
        hit_count=int(chunk.hit_count),
        too_wide=too_wide(chunk),
    )


class OpenShellSandboxPolicyWriter(SandboxPolicyWriter):
    """See the module docstring. Built by ``OpenShellAdapter.sandbox_policy_writer``."""

    def __init__(self, adapter: OpenShellAdapter) -> None:
        self._adapter = adapter

    @property
    def _client(self) -> OpenShellClient:
        return self._adapter.client

    def base(self, repositories: Sequence[str] = ()) -> PolicyBase:
        return self._adapter.policy_base(repositories)

    def refresh_backend(self) -> int:
        """ABI's provider profiles in each workspace (``refresh_profiles``)."""
        return self._adapter.refresh_profiles()

    def bind_source(self, source: SandboxPolicySource) -> None:
        self._adapter.use_sandbox_policy(source)

    def gateway_identities(self) -> tuple[str, ...]:
        """ABI's identity as the gateway's records name it: the subject of
        its client certificate, an ``Admin`` when it is an mTLS operator, else
        a ``User`` (``user:<subject>``: a gateway with the Docker driver and
        no OIDC)."""
        subject = self._adapter.operator_subject()
        if not subject:
            return ()
        return (subject,) if self._client.is_operator() else (f"user:{subject}",)

    # -- reads ----------------------------------------------------------------------

    def _workspaces(self, where: Placement | None) -> list[str]:

        if where is not None and where.workspace:
            return [short_name("w", where.organization, where.workspace)]
        selector = f"{LABEL_MANAGED}=true"
        if where is not None:
            selector += f",{LABEL_ORG}={label_value(where.organization or '-')}"
        return self._client.workspaces(selector)

    def _live(self, workspace: str, found: Any) -> LiveSandbox | None:

        meta = found.metadata
        if meta.labels.get(LABEL_MANAGED) != "true":
            return None
        phase = stubs()[1].SandboxPhase.Name(found.status.phase)
        if phase == "SANDBOX_PHASE_DELETING" or meta.HasField("deletion_time"):
            return None
        annotations = dict(meta.annotations)
        return LiveSandbox(
            id=f"{workspace}.{meta.name}",
            placement=Placement(
                organization=annotations.get(ANNOTATION_ORG, ""),
                workspace=annotations.get(ANNOTATION_WORKSPACE, ""),
                project=annotations.get(ANNOTATION_PROJECT, ""),
            ),
            owner=annotations.get(ANNOTATION_OWNER, ""),
            policy_hash=annotations.get(ANNOTATION_POLICY_HASH, ""),
            resource_version=int(meta.resource_version),
            backend_id=meta.id,
            repositories=opened_repositories(annotations),
        )

    def live_sandboxes(self, container: str | None) -> list[LiveSandbox]:

        where = placement_of(container) if container is not None else None
        selector = f"{LABEL_MANAGED}=true"
        if where is not None and where.project:
            selector += f",{LABEL_PROJECT}={label_value(where.project)}"
        found: list[LiveSandbox] = []
        for workspace in self._workspaces(where):
            try:
                listed = list(self._client.sandboxes(workspace, selector))
            except OpenShellError as exc:
                if exc.code == "NOT_FOUND":
                    continue  # no sandbox was made in that workspace yet
                raise
            for sandbox in listed:
                live = self._live(workspace, sandbox)
                # The raw annotations decide: a label can be a hash.
                if live is not None and holds(container, live.placement):
                    found.append(live)
        return sorted(found, key=lambda s: s.id)

    def sandbox(self, sandbox_id: str) -> LiveSandbox | None:
        try:
            workspace, name = self._adapter.parse_environment(sandbox_id)
        except WorkspaceNotFoundError:
            return None
        found = self._client.sandbox(workspace, name)
        return self._live(workspace, found) if found is not None else None

    # -- writes ---------------------------------------------------------------------

    def write(self, sandbox: LiveSandbox, policy: ComposedSandboxPolicy) -> LiveSandbox:

        try:
            workspace, name = self._adapter.parse_environment(sandbox.id)
        except WorkspaceNotFoundError:
            raise PolicyWriteConflict(f"Sandbox {sandbox.id} is not ABI's") from None
        annotations = {ANNOTATION_POLICY_HASH: policy.hash}
        if sandbox.repositories:
            # In the same write as the policy: what its git opens now.
            annotations[ANNOTATION_GIT_REPOSITORIES] = ",".join(sandbox.repositories)
        try:
            self._client.update_policy(
                workspace,
                name,
                self._adapter.policy_message(policy),
                expected_resource_version=sandbox.resource_version,
                annotations=annotations,
            )
        except OpenShellError as exc:
            if exc.code in _CONFLICT_CODES:
                raise PolicyWriteConflict(str(exc)) from None
            raise
        return LiveSandbox(
            id=sandbox.id,
            placement=sandbox.placement,
            owner=sandbox.owner,
            policy_hash=policy.hash,
            resource_version=sandbox.resource_version + 1,
            repositories=sandbox.repositories,
        )

    # -- drafts -----------------------------------------------------------------------

    def _names(self, sandbox_id: str) -> tuple[str, str] | None:
        try:
            return self._adapter.parse_environment(sandbox_id)
        except WorkspaceNotFoundError:
            return None

    def drafts(self, sandbox_id: str) -> list[DraftChunk]:
        names = self._names(sandbox_id)
        if names is None:
            return []
        try:
            chunks = self._client.draft_chunks(*names, "pending")
        except OpenShellError as exc:
            if exc.code == "NOT_FOUND":
                return []  # the sandbox is gone
            raise
        return [draft_of(chunk) for chunk in chunks if chunk.status == "pending"]

    def approve_draft(self, sandbox_id: str, chunk: DraftChunk) -> None:
        names = self._names(sandbox_id)
        if names is None:
            raise DraftNotPending(f"Sandbox {sandbox_id} is not ABI's")
        try:
            token = self._limit_to_public(names, chunk)
            self._client.approve_draft(*names, chunk.id, token)
        except OpenShellError as exc:
            if exc.code in _NOT_PENDING_CODES:
                raise DraftNotPending(str(exc)) from None
            raise

    def _limit_to_public(self, names: tuple[str, str], chunk: DraftChunk) -> str:
        """The chunk's proposed rule, limited to the public addresses
        (``EditDraftChunk``); the review token to approve it with. The chunk
        must be the one read (the same review token: else its proposal
        changed, ``DraftNotPending``), and still ask for the same connection
        after the edit. A rule limited already is not edited."""
        found = self._pending(names, chunk.id)
        if found.review_token != chunk.review_token:
            raise DraftNotPending(f"The proposal of chunk {chunk.id} changed")
        rule = type(found.proposed_rule)()
        rule.CopyFrom(found.proposed_rule)
        changed = False
        for endpoint in rule.endpoints:
            if list(endpoint.allowed_ips) != list(PUBLIC_ADDRESSES):
                del endpoint.allowed_ips[:]
                endpoint.allowed_ips.extend(PUBLIC_ADDRESSES)
                changed = True
        if not changed:
            return str(found.review_token)
        self._client.edit_draft(*names, chunk.id, rule)
        edited = self._pending(names, chunk.id)
        if _connection(draft_of(edited)) != _connection(chunk) or too_wide(edited):
            raise DraftNotPending(f"The proposal of chunk {chunk.id} changed")
        return str(edited.review_token)

    def _pending(self, names: tuple[str, str], chunk_id: str) -> Any:
        for found in self._client.draft_chunks(*names, "pending"):
            if found.id == chunk_id:
                return found
        raise DraftNotPending(f"No pending chunk {chunk_id}")

    def reject_draft(self, sandbox_id: str, chunk_id: str, reason: str) -> None:
        names = self._names(sandbox_id)
        if names is None:
            raise DraftNotPending(f"Sandbox {sandbox_id} is not ABI's")
        try:
            self._client.reject_draft(*names, chunk_id, reason)
        except OpenShellError as exc:
            if exc.code in _NOT_PENDING_CODES:
                raise DraftNotPending(str(exc)) from None
            raise

    def watch_drafts(self, sandbox_id: str, after_cursor: str = "") -> DraftWatch:
        names = self._names(sandbox_id)
        if names is None:
            raise ValueError(f"Sandbox {sandbox_id} is not ABI's")
        return self._client.watch_drafts(*names, after_cursor=after_cursor)
