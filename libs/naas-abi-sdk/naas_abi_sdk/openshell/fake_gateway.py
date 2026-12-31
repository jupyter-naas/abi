"""An OpenShell gateway in the test process, for the tests of the OpenShell
client and of what uses it: the engine's sandbox adapter and the node of an
enrolled machine (no Docker; it needs the ``openshell`` extra).

It keeps workspaces, provider profiles, providers and sandboxes in memory,
with the answers a v0.1.10 gateway gives (``ALREADY_EXISTS``, a diagnostic for
a profile imported twice, ``profile_workspace``, readiness of an attached
provider). A process "in a sandbox" is a local process of the test, with the
request's environment and the placeholders of the attached providers; a
``tty`` process gets a pseudo-terminal. A command with the argument
``abi-clone`` is recorded and not run (``clone_exit_code`` is its answer).

Each write of a sandbox moves its ``metadata.resource_version``.
``UpdateConfig`` replaces a sandbox's policy only at the version the caller
read (``expected_resource_version``; 0: no check), else ``ABORTED``; it
refuses a change of the fixed part (files, landlock, process), as the gateway
does, and merges the request's annotations into the sandbox's.
``conflicts`` makes the next ``UpdateConfig`` calls of a sandbox meet another
writer first (its version moves). ``StopSandbox`` stops a sandbox in any
phase; ``StartSandbox`` starts a stopped, suspended or completed one and
refuses every other phase (``FAILED_PRECONDITION``), as the gateway does;
``stop_with_gateway`` puts a sandbox in ``Error``, as a gateway that stopped
and started again shows one whose containers stopped with it.

A sandbox's proxy puts a value in place of a placeholder (``resolve``). It has
a new provider's value once the provider's status is ``READY``.
``UpdateProvider`` answers before the proxy has the new value: with
``late_updates``, the proxy keeps the old value until ``apply_updates``.

Drafts: ``propose`` puts a pending ``PolicyChunk`` in a sandbox's draft (as a
denied connection does) and a ``draft_policy_update`` on its event stream.
``GetDraftPolicy`` lists the chunks; ``ApproveDraftChunk`` takes the chunk's
``review_token`` and adds its rule to the sandbox's policy (its version
moves); ``EditDraftChunk`` replaces a pending chunk's proposed rule (a new
``review_token``); ``RejectDraftChunk`` marks it rejected. ``WatchSandbox`` with
``follow_events`` streams the events after ``resume_after_cursor`` (none:
from now); ``cut_watches`` makes the next watch polls fail (``UNAVAILABLE``),
as a dropped stream does.
"""

from __future__ import annotations

import asyncio
import fcntl
import functools
import hashlib
import itertools
import os
import pty
import secrets
import struct
import tempfile
import termios
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import grpc
from openshell._proto import datamodel_pb2 as d
from openshell._proto import openshell_pb2 as pb
from openshell._proto import openshell_pb2_grpc as pb_grpc
from openshell._proto import sandbox_pb2 as spb

SUBJECT = "abi-test-client"


def _selected(labels: Any, selector: str) -> bool:
    for term in filter(None, selector.split(",")):
        key, _, value = term.partition("=")
        if labels.get(key) != value:
            return False
    return True


def _ws(scope: Any) -> str:
    return scope.workspace or "default"


@dataclass
class FakeState:
    workspaces: dict[str, Any] = field(default_factory=dict)
    members: set[tuple[str, str]] = field(default_factory=set)
    profiles: dict[tuple[str, str], Any] = field(default_factory=dict)
    providers: dict[tuple[str, str], Any] = field(default_factory=dict)
    sandboxes: dict[tuple[str, str], Any] = field(default_factory=dict)
    attached: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    roots: dict[tuple[str, str], str] = field(default_factory=dict)
    clones: list[list[str]] = field(default_factory=list)
    clone_exit_code: int = 0
    fail_ready: bool = False
    fail_next_attach: bool = False
    # profile id -> how many of its next updates meet another writer first.
    profile_conflicts: dict[str, int] = field(default_factory=dict)
    # profile id -> why its updates are refused (``updated: false``).
    refused_profiles: dict[str, str] = field(default_factory=dict)
    # The ids of the profiles that UpdateProviderProfiles changed, in order.
    profile_updates: list[str] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    # The providers whose values ``UpdateProvider`` changed, in order.
    updates: list[str] = field(default_factory=list)
    # True: the sandboxes apply the values of ``UpdateProvider`` only at
    # ``apply_updates``, as those of a real gateway do some seconds later.
    late_updates: bool = False
    # (workspace, provider) -> the values that its sandbox's proxy has now.
    applied: dict[tuple[str, str], dict[str, str]] = field(default_factory=dict)
    # The adapter's roles, as GetCurrentUser gives them: ["operator"] stands
    # for an mTLS operator on a gateway with OIDC.
    roles: list[str] = field(default_factory=list)
    # (workspace, sandbox) of each policy that UpdateConfig wrote, in order.
    policy_updates: list[tuple[str, str]] = field(default_factory=list)
    # sandbox name -> how many of its next UpdateConfig calls meet another
    # writer first.
    conflicts: dict[str, int] = field(default_factory=dict)
    # sandbox names whose UpdateConfig fails (UNAVAILABLE).
    failing_updates: set[str] = field(default_factory=set)
    # (workspace, sandbox) -> its draft's chunks, in order.
    drafts: dict[tuple[str, str], list[Any]] = field(default_factory=dict)
    # (workspace, sandbox) -> its events (cursor, SandboxStreamEvent), in order.
    events: dict[tuple[str, str], list[tuple[str, Any]]] = field(default_factory=dict)
    # ("edit" | "approve" | "reject", sandbox, chunk id) of each draft answer,
    # in order.
    draft_answers: list[tuple[str, str, str]] = field(default_factory=list)
    # How many of the next watch polls fail (UNAVAILABLE): a dropped stream.
    cut_watches: int = 0
    # The open WatchSandbox streams.
    watching: int = 0
    _cursors: Any = field(default_factory=lambda: itertools.count(1))

    def apply(self, workspace: str, provider: str) -> None:
        """The proxy of the provider's sandbox has the provider's values."""
        key = (workspace, provider)
        self.applied[key] = dict(self.providers[key].credentials)

    def apply_updates(self) -> None:
        """The sandboxes apply the values that ``late_updates`` held back."""
        for workspace, provider in list(self.applied):
            self.apply(workspace, provider)

    def placeholders(self, workspace: str, provider: str) -> dict[str, str]:
        """What the processes of a sandbox see for each variable of a provider."""
        found = self.providers[(workspace, provider)]
        profile = self.profiles.get((workspace, found.type))
        stable = {
            var
            for c in (profile.credentials if profile is not None else ())
            if c.stable_placeholder
            for var in c.env_vars
        }
        shown = {}
        for var in found.credentials:
            handle = "v1"
            if var in stable:
                # One opaque handle for the provider's whole life.
                name = f"{workspace}/{provider}/{var}"
                handle = "s" + hashlib.sha256(name.encode()).hexdigest()
            shown[var] = f"openshell:resolve:env:{handle}_{var}"
        return shown

    def resolve(self, workspace: str, sandbox: str, placeholder: str) -> str | None:
        """The value that the sandbox's proxy puts in place of ``placeholder``
        now, or None when no provider that it has applied gives it."""
        for provider in self.attached.get((workspace, sandbox), []):
            values = self.applied.get((workspace, provider), {})
            for var, shown in self.placeholders(workspace, provider).items():
                if shown == placeholder and var in values:
                    return values[var]
        return None

    def stop_with_gateway(self, workspace: str, sandbox: str) -> None:
        """The sandbox in ``Error``, as a gateway shows it after a restart
        when its containers stopped with the gateway."""
        found = self.sandboxes[(workspace, sandbox)]
        found.status.phase = pb.SandboxPhase.Value("SANDBOX_PHASE_ERROR")
        found.metadata.resource_version += 1

    def propose(
        self,
        workspace: str,
        sandbox: str,
        *,
        host: str,
        port: int = 443,
        binary: str = "/usr/bin/curl",
        protocol: str = "rest",
        chunk_id: str = "",
        status: str = "pending",
    ) -> Any:
        """A denied connection of the sandbox: a pending chunk that proposes a
        rule for ``host`` (as OpenShell 0.1.10 writes it), and its
        ``draft_policy_update``. The chunk."""
        key = (workspace, sandbox)
        chunks = self.drafts.setdefault(key, [])
        chunk_id = chunk_id or f"chunk-{len(chunks) + 1}"
        endpoint = spb.NetworkEndpoint(
            host=host,
            port=port,
            ports=[port],
            protocol="" if protocol == "tcp" else protocol,
            advisor_proposed=True,
        )
        if protocol == "rest":
            endpoint.enforcement = spb.NetworkEnforcementMode.Value(
                "NETWORK_ENFORCEMENT_MODE_ENFORCE"
            )
            endpoint.access = spb.NetworkAccessPreset.Value(
                "NETWORK_ACCESS_PRESET_READ_WRITE"
            )
        rule_name = f"allow_{host.replace('.', '_')}_{port}"
        chunk = pb.PolicyChunk(
            id=chunk_id,
            status=status,
            rule_name=rule_name,
            proposed_rule=spb.NetworkPolicyRule(
                name=rule_name,
                endpoints=[endpoint],
                binaries=[spb.NetworkBinary(path=binary)],
            ),
            binary=binary,
            hit_count=1,
            review_token=secrets.token_hex(8),
        )
        chunk.created_time.GetCurrentTime()
        chunks.append(chunk)
        self.event(
            workspace,
            sandbox,
            pb.SandboxStreamEvent(
                draft_policy_update=pb.DraftPolicyUpdate(
                    draft_version=len(chunks),
                    new_chunks=1,
                    total_pending=sum(c.status == "pending" for c in chunks),
                )
            ),
        )
        return chunk

    def event(self, workspace: str, sandbox: str, event: Any) -> str:
        """Put an event on the sandbox's stream; its cursor."""
        cursor = str(next(self._cursors))
        event.cursor = cursor
        self.events.setdefault((workspace, sandbox), []).append((cursor, event))
        return cursor

    def chunk(self, workspace: str, sandbox: str, chunk_id: str) -> Any | None:
        return next(
            (c for c in self.drafts.get((workspace, sandbox), []) if c.id == chunk_id),
            None,
        )


class FakeOpenShell(pb_grpc.OpenShellServicer):
    def __init__(self, state: FakeState) -> None:
        self.s = state

    # -- identity and workspaces ---------------------------------------------------

    async def GetCurrentUser(self, request, context):
        return pb.GetCurrentUserResponse(
            subject=SUBJECT, identity_provider="mtls", roles=self.s.roles
        )

    async def CreateWorkspace(self, request, context):
        self.s.calls.append("CreateWorkspace")
        if request.name in self.s.workspaces:
            await context.abort(
                grpc.StatusCode.ALREADY_EXISTS, "workspace already exists"
            )
        workspace = d.Workspace(
            metadata=d.ObjectMeta(name=request.name, labels=request.labels)
        )
        self.s.workspaces[request.name] = workspace
        return pb.CreateWorkspaceResponse(workspace=workspace)

    async def AddWorkspaceMember(self, request, context):
        self.s.calls.append("AddWorkspaceMember")
        key = (_ws(request.workspace_scope), request.principal_subject)
        if key in self.s.members:
            await context.abort(grpc.StatusCode.ALREADY_EXISTS, "member already exists")
        self.s.members.add(key)
        return pb.AddWorkspaceMemberResponse()

    async def ListWorkspaces(self, request, context):
        return pb.ListWorkspacesResponse(
            workspaces=[
                w
                for w in self.s.workspaces.values()
                if _selected(w.metadata.labels, request.label_selector)
            ]
        )

    # -- profiles and providers ------------------------------------------------------

    async def ImportProviderProfiles(self, request, context):
        self.s.calls.append("ImportProviderProfiles")
        ws = _ws(request.workspace_scope)
        diagnostics, imported = [], []
        for item in request.profiles:
            if (ws, item.profile.id) in self.s.profiles:
                diagnostics.append(
                    pb.ProviderProfileDiagnostic(
                        source=item.source,
                        profile_id=item.profile.id,
                        field="id",
                        message=f"custom provider profile '{item.profile.id}' already exists",
                        severity="error",
                    )
                )
            else:
                imported.append(item.profile)
        if diagnostics:
            return pb.ImportProviderProfilesResponse(diagnostics=diagnostics)
        for profile in imported:
            self._hold_profile(ws, profile, 1)
        return pb.ImportProviderProfilesResponse(profiles=imported, imported=True)

    def _hold_profile(self, ws: str, profile: Any, version: int) -> Any:
        """The profile as the gateway keeps it, with what it adds itself."""
        held = pb.ProviderProfile()
        held.CopyFrom(profile)
        if not held.discovery.ByteSize():
            held.ClearField("discovery")
        held.resource_version = version
        held.source, held.scope = "user", "workspace"
        self.s.profiles[(ws, profile.id)] = held
        return held

    async def UpdateProviderProfiles(self, request, context):
        """As OpenShell 0.1.10: no version is ``updated: false``, an old one
        ``ABORTED``."""
        self.s.calls.append("UpdateProviderProfiles")
        ws = _ws(request.workspace_scope)
        held = self.s.profiles.get((ws, request.id))
        if held is None:
            await context.abort(grpc.StatusCode.NOT_FOUND, "provider profile not found")
        if self.s.profile_conflicts.get(request.id, 0) > 0:
            self.s.profile_conflicts[request.id] -= 1
            held.resource_version += 1
        field_name, why = "", self.s.refused_profiles.get(request.id, "")
        if not why and not request.expected_resource_version:
            field_name = "resource_version"
            why = (
                "custom provider profile update requires a non-zero resource_version; "
                "export the current profile before editing it"
            )
        if why:
            return pb.UpdateProviderProfilesResponse(
                diagnostics=[
                    pb.ProviderProfileDiagnostic(
                        source=request.profile.source,
                        profile_id=request.id,
                        field=field_name,
                        message=why,
                        severity="error",
                    )
                ]
            )
        if request.expected_resource_version != held.resource_version:
            await context.abort(
                grpc.StatusCode.ABORTED,
                "provider profile was modified concurrently (current "
                f"resource_version: {held.resource_version})",
            )
        held = self._hold_profile(
            ws, request.profile.profile, held.resource_version + 1
        )
        self.s.profile_updates.append(request.id)
        return pb.UpdateProviderProfilesResponse(profile=held, updated=True)

    async def GetProviderProfile(self, request, context):
        self.s.calls.append("GetProviderProfile")
        found = self.s.profiles.get((_ws(request.workspace_scope), request.id))
        if found is None:
            await context.abort(grpc.StatusCode.NOT_FOUND, "provider profile not found")
        return pb.ProviderProfileResponse(profile=found)

    async def CreateProvider(self, request, context):
        ws = _ws(request.workspace_scope)
        provider = request.provider
        if (provider.profile_workspace or "") != ws or (
            ws,
            provider.type,
        ) not in self.s.profiles:
            await context.abort(
                grpc.StatusCode.INVALID_ARGUMENT,
                f"provider profile '{provider.type}' was not found in the requested scope",
            )
        if (ws, provider.metadata.name) in self.s.providers:
            await context.abort(
                grpc.StatusCode.ALREADY_EXISTS, "provider already exists"
            )
        self.s.providers[(ws, provider.metadata.name)] = provider
        # The answer of a gateway never holds a credential's value.
        shown = d.Provider()
        shown.CopyFrom(provider)
        shown.ClearField("credentials")
        return pb.ProviderResponse(provider=shown)

    async def UpdateProvider(self, request, context):
        ws = _ws(request.workspace_scope)
        key = (ws, request.provider.metadata.name)
        found = self.s.providers.get(key)
        if found is None:
            await context.abort(grpc.StatusCode.NOT_FOUND, "provider not found")
        if request.provider.type and request.provider.type != found.type:
            await context.abort(
                grpc.StatusCode.INVALID_ARGUMENT, "a provider's type does not change"
            )
        for name, value in request.provider.credentials.items():
            found.credentials[name] = value
        if key in self.s.applied and not self.s.late_updates:
            self.s.apply(*key)
        self.s.updates.append(request.provider.metadata.name)
        shown = d.Provider()
        shown.CopyFrom(found)
        shown.ClearField("credentials")
        return pb.ProviderResponse(provider=shown)

    async def ListProviders(self, request, context):
        ws = _ws(request.workspace_scope)
        found = []
        for (w, _name), provider in self.s.providers.items():
            if w == ws and _selected(provider.metadata.labels, request.label_selector):
                shown = d.Provider()
                shown.CopyFrom(provider)
                shown.ClearField("credentials")
                found.append(shown)
        return pb.ListProvidersResponse(providers=found)

    async def DeleteProvider(self, request, context):
        key = (_ws(request.workspace_scope), request.name)
        if key not in self.s.providers:
            if request.allow_missing:
                return pb.DeleteProviderResponse(
                    outcome=pb.DeletionOutcome.Value("DELETION_OUTCOME_ALREADY_ABSENT")
                )
            await context.abort(grpc.StatusCode.NOT_FOUND, "provider not found")
        del self.s.providers[key]
        self.s.applied.pop(key, None)
        for names in self.s.attached.values():
            if request.name in names:
                names.remove(request.name)
        return pb.DeleteProviderResponse(
            outcome=pb.DeletionOutcome.Value("DELETION_OUTCOME_COMPLETED")
        )

    async def AttachSandboxProvider(self, request, context):
        ws = _ws(request.workspace_scope)
        if (ws, request.provider) not in self.s.providers:
            await context.abort(
                grpc.StatusCode.FAILED_PRECONDITION,
                f"provider '{request.provider}' not found",
            )
        if (ws, request.sandbox) not in self.s.sandboxes:
            await context.abort(grpc.StatusCode.NOT_FOUND, "sandbox not found")
        if self.s.fail_next_attach:
            self.s.fail_next_attach = False
            await context.abort(grpc.StatusCode.UNAVAILABLE, "supervisor disconnected")
        self.s.attached.setdefault((ws, request.sandbox), []).append(request.provider)
        return pb.AttachSandboxProviderResponse(attached=True)

    async def DetachSandboxProvider(self, request, context):
        ws = _ws(request.workspace_scope)
        names = self.s.attached.get((ws, request.sandbox), [])
        if request.provider in names:
            names.remove(request.provider)
            self.s.applied.pop((ws, request.provider), None)
        return pb.DetachSandboxProviderResponse()

    async def GetSandboxProviderStatus(self, request, context):
        ws = _ws(request.workspace_scope)
        names = self.s.attached.get((ws, request.sandbox), [])
        state = "READY" if request.provider in names else "FAILED"
        if state == "READY" and (ws, request.provider) not in self.s.applied:
            self.s.apply(ws, request.provider)
        return pb.GetSandboxProviderStatusResponse(
            status=pb.ProviderReadinessStatus(
                state=pb.ProviderReadinessState.Value(
                    f"PROVIDER_READINESS_STATE_{state}"
                )
            )
        )

    # -- sandboxes ------------------------------------------------------------------------

    async def CreateSandbox(self, request, context):
        ws = _ws(request.workspace_scope)
        if ws not in self.s.workspaces:
            await context.abort(grpc.StatusCode.NOT_FOUND, "workspace not found")
        if len(request.name) > 19:
            await context.abort(
                grpc.StatusCode.INVALID_ARGUMENT, "name exceeds maximum length"
            )
        if (ws, request.name) in self.s.sandboxes:
            await context.abort(
                grpc.StatusCode.ALREADY_EXISTS,
                f"sandbox '{request.name}' already exists",
            )
        for provider in request.spec.providers:
            if (ws, provider) not in self.s.providers:
                await context.abort(
                    grpc.StatusCode.FAILED_PRECONDITION, "provider not found"
                )
        phase = "SANDBOX_PHASE_ERROR" if self.s.fail_ready else "SANDBOX_PHASE_READY"
        sandbox = pb.Sandbox(
            metadata=d.ObjectMeta(
                id=f"id-{request.name}",
                name=request.name,
                workspace=ws,
                labels=request.labels,
                annotations=request.annotations,
                resource_version=1,
            ),
            spec=request.spec,
            status=pb.SandboxStatus(phase=pb.SandboxPhase.Value(phase)),
        )
        sandbox.metadata.created_time.GetCurrentTime()
        self.s.sandboxes[(ws, request.name)] = sandbox
        self.s.attached[(ws, request.name)] = list(request.spec.providers)
        for provider in request.spec.providers:
            self.s.apply(ws, provider)
        self.s.roots[(ws, request.name)] = tempfile.mkdtemp(prefix="fake-openshell-")
        return pb.SandboxResponse(sandbox=sandbox)

    async def GetSandbox(self, request, context):
        found = self.s.sandboxes.get((_ws(request.workspace_scope), request.name))
        if found is None:
            await context.abort(grpc.StatusCode.NOT_FOUND, "sandbox not found")
        return pb.SandboxResponse(sandbox=found)

    async def ListSandboxes(self, request, context):
        ws = _ws(request.workspace_scope)
        return pb.ListSandboxesResponse(
            sandboxes=[
                s
                for (w, _n), s in self.s.sandboxes.items()
                if w == ws and _selected(s.metadata.labels, request.label_selector)
            ]
        )

    async def DeleteSandbox(self, request, context):
        key = (_ws(request.workspace_scope), request.name)
        if key not in self.s.sandboxes:
            if request.allow_missing:
                return pb.DeleteSandboxResponse(
                    outcome=pb.DeletionOutcome.Value("DELETION_OUTCOME_ALREADY_ABSENT")
                )
            await context.abort(grpc.StatusCode.NOT_FOUND, "sandbox not found")
        del self.s.sandboxes[key]
        self.s.attached.pop(key, None)
        return pb.DeleteSandboxResponse(
            outcome=pb.DeletionOutcome.Value("DELETION_OUTCOME_ACCEPTED")
        )

    async def StopSandbox(self, request, context):
        found = self.s.sandboxes.get((_ws(request.workspace_scope), request.name))
        if found is None:
            await context.abort(grpc.StatusCode.NOT_FOUND, "sandbox not found")
        self.s.calls.append("StopSandbox")
        found.status.phase = pb.SandboxPhase.Value("SANDBOX_PHASE_STOPPED")
        found.metadata.resource_version += 1
        return pb.SandboxResponse(sandbox=found)

    async def StartSandbox(self, request, context):
        found = self.s.sandboxes.get((_ws(request.workspace_scope), request.name))
        if found is None:
            await context.abort(grpc.StatusCode.NOT_FOUND, "sandbox not found")
        self.s.calls.append("StartSandbox")
        phase = pb.SandboxPhase.Name(found.status.phase)
        if phase not in (
            "SANDBOX_PHASE_STOPPED",
            "SANDBOX_PHASE_SUSPENDED",
            "SANDBOX_PHASE_COMPLETED",
        ):
            name = phase.removeprefix("SANDBOX_PHASE_").capitalize()
            await context.abort(
                grpc.StatusCode.FAILED_PRECONDITION,
                "sandbox must be Stopped, Suspended, Completed, or a failed "
                f"main-process Error to start (current phase: {name}); stop the "
                "sandbox before retrying start",
            )
        ready = "SANDBOX_PHASE_ERROR" if self.s.fail_ready else "SANDBOX_PHASE_READY"
        found.status.phase = pb.SandboxPhase.Value(ready)
        found.metadata.resource_version += 1
        return pb.SandboxResponse(sandbox=found)

    async def UpdateConfig(self, request, context):
        key = (_ws(request.workspace_scope), request.sandbox)
        found = self.s.sandboxes.get(key)
        if not request.sandbox or found is None:
            await context.abort(grpc.StatusCode.NOT_FOUND, "sandbox not found")
        if request.sandbox in self.s.failing_updates:
            await context.abort(grpc.StatusCode.UNAVAILABLE, "gateway unavailable")
        if self.s.conflicts.get(request.sandbox, 0) > 0:
            self.s.conflicts[request.sandbox] -= 1
            found.metadata.resource_version += 1
        expected = request.expected_resource_version
        if expected and expected != found.metadata.resource_version:
            await context.abort(
                grpc.StatusCode.ABORTED,
                "RESOURCE_VERSION_CONFLICT: the sandbox changed",
            )
        old, new = found.spec.policy, request.policy
        for part in ("filesystem", "landlock", "process"):
            if getattr(old, part) != getattr(new, part):
                await context.abort(
                    grpc.StatusCode.FAILED_PRECONDITION,
                    f"policy field {part} cannot change on a live sandbox",
                )
        for name in new.network_policies:
            if name.startswith("_provider_"):
                await context.abort(
                    grpc.StatusCode.INVALID_ARGUMENT,
                    f"rule name {name} is reserved",
                )
        found.spec.policy.CopyFrom(new)
        for k, v in request.annotations.items():
            found.metadata.annotations[k] = v
        found.metadata.resource_version += 1
        self.s.policy_updates.append(key)
        digest = hashlib.sha256(new.SerializeToString(deterministic=True)).hexdigest()
        return pb.UpdateConfigResponse(
            version=len(self.s.policy_updates), policy_hash=digest
        )

    # -- drafts ---------------------------------------------------------------------------

    async def GetDraftPolicy(self, request, context):
        key = (_ws(request.workspace_scope), request.sandbox)
        if key not in self.s.sandboxes:
            await context.abort(grpc.StatusCode.NOT_FOUND, "sandbox not found")
        chunks = self.s.drafts.get(key, [])
        return pb.GetDraftPolicyResponse(
            chunks=[
                c
                for c in chunks
                if not request.status_filter or c.status == request.status_filter
            ],
            draft_version=len(chunks),
        )

    async def ApproveDraftChunk(self, request, context):
        ws = _ws(request.workspace_scope)
        found = self.s.sandboxes.get((ws, request.sandbox))
        chunk = self.s.chunk(ws, request.sandbox, request.chunk_id)
        if found is None or chunk is None:
            await context.abort(grpc.StatusCode.NOT_FOUND, "chunk not found")
        if chunk.status != "pending":
            await context.abort(
                grpc.StatusCode.FAILED_PRECONDITION, f"chunk is {chunk.status}"
            )
        if request.review_token != chunk.review_token:
            await context.abort(
                grpc.StatusCode.FAILED_PRECONDITION, "review token does not match"
            )
        chunk.status = "approved"
        chunk.decided_time.GetCurrentTime()
        found.spec.policy.network_policies[chunk.rule_name].CopyFrom(
            chunk.proposed_rule
        )
        found.metadata.resource_version += 1
        self.s.draft_answers.append(("approve", request.sandbox, chunk.id))
        digest = hashlib.sha256(
            found.spec.policy.SerializeToString(deterministic=True)
        ).hexdigest()
        return pb.ApproveDraftChunkResponse(
            policy_version=found.metadata.resource_version, policy_hash=digest
        )

    async def EditDraftChunk(self, request, context):
        ws = _ws(request.workspace_scope)
        chunk = self.s.chunk(ws, request.sandbox, request.chunk_id)
        if (ws, request.sandbox) not in self.s.sandboxes or chunk is None:
            await context.abort(grpc.StatusCode.NOT_FOUND, "chunk not found")
        if chunk.status != "pending":
            await context.abort(
                grpc.StatusCode.FAILED_PRECONDITION, f"chunk is {chunk.status}"
            )
        chunk.proposed_rule.CopyFrom(request.proposed_rule)
        chunk.review_token = secrets.token_hex(8)
        self.s.draft_answers.append(("edit", request.sandbox, chunk.id))
        return pb.EditDraftChunkResponse()

    async def RejectDraftChunk(self, request, context):
        ws = _ws(request.workspace_scope)
        chunk = self.s.chunk(ws, request.sandbox, request.chunk_id)
        if (ws, request.sandbox) not in self.s.sandboxes or chunk is None:
            await context.abort(grpc.StatusCode.NOT_FOUND, "chunk not found")
        if chunk.status != "pending":
            await context.abort(
                grpc.StatusCode.FAILED_PRECONDITION, f"chunk is {chunk.status}"
            )
        chunk.status = "rejected"
        chunk.rejection_reason = request.reason
        chunk.decided_time.GetCurrentTime()
        self.s.draft_answers.append(("reject", request.sandbox, chunk.id))
        return pb.RejectDraftChunkResponse()

    async def WatchSandbox(self, request, context):
        key = (_ws(request.workspace_scope), request.sandbox)
        if key not in self.s.sandboxes:
            await context.abort(grpc.StatusCode.NOT_FOUND, "sandbox not found")
        events = self.s.events.setdefault(key, [])
        after = request.resume_after_cursor
        if after:
            start = next(
                (i + 1 for i, (cursor, _e) in enumerate(events) if cursor == after),
                0,
            )
        else:
            start = len(events)  # from now
        self.s.watching += 1
        try:
            while True:
                if self.s.cut_watches > 0:
                    self.s.cut_watches -= 1
                    await context.abort(grpc.StatusCode.UNAVAILABLE, "stream dropped")
                while start < len(events):
                    yield events[start][1]
                    start += 1
                if key not in self.s.sandboxes:
                    return
                await asyncio.sleep(0.02)
        finally:
            self.s.watching -= 1

    async def GetSandboxLogs(self, request, context):
        return pb.GetSandboxLogsResponse(
            logs=[pb.SandboxLogLine(level="INFO", target="supervisor", message="ready")]
        )

    # -- processes -----------------------------------------------------------------------

    def _environment(self, ws: str, sandbox: str, request: Any) -> dict[str, str]:
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": self.s.roots[(ws, sandbox)],
        }
        for name in self.s.attached.get((ws, sandbox), []):
            env.update(self.s.placeholders(ws, name))
        env.update(request.environment)
        return env

    async def ExecSandbox(self, request, context):
        ws = _ws(request.workspace_scope)
        if (ws, request.sandbox) not in self.s.sandboxes:
            await context.abort(grpc.StatusCode.NOT_FOUND, "sandbox not found")
        argv = list(request.command)
        if "abi-clone" in argv:
            self.s.clones.append(argv)
            yield pb.ExecSandboxEvent(
                exit=pb.ExecSandboxExit(exit_code=self.s.clone_exit_code)
            )
            return
        process = await asyncio.create_subprocess_exec(
            *argv,
            env=self._environment(ws, request.sandbox, request),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await process.communicate()
        if out:
            yield pb.ExecSandboxEvent(stdout=pb.ExecSandboxStdout(data=out))
        if err:
            yield pb.ExecSandboxEvent(stderr=pb.ExecSandboxStderr(data=err))
        yield pb.ExecSandboxEvent(
            exit=pb.ExecSandboxExit(exit_code=process.returncode or 0)
        )

    async def ExecSandboxInteractive(self, request_iterator, context):
        first = await request_iterator.__anext__()
        start = first.start
        ws = _ws(start.workspace_scope)
        if (ws, start.sandbox) not in self.s.sandboxes:
            await context.abort(grpc.StatusCode.NOT_FOUND, "sandbox not found")
        env = self._environment(ws, start.sandbox, start)
        cwd = self.s.roots[(ws, start.sandbox)]
        events: asyncio.Queue[Any] = asyncio.Queue()
        loop = asyncio.get_running_loop()
        master = None
        if start.tty:
            master, slave = pty.openpty()
            fcntl.ioctl(
                slave,
                termios.TIOCSWINSZ,
                struct.pack("HHHH", start.rows, start.cols, 0, 0),
            )
            process = await asyncio.create_subprocess_exec(
                *start.command,
                env=env,
                cwd=cwd,
                stdin=slave,
                stdout=slave,
                stderr=slave,
                start_new_session=True,
                # The PTY as its controlling terminal: a resize sends SIGWINCH.
                preexec_fn=functools.partial(fcntl.ioctl, 0, termios.TIOCSCTTY, 0),
            )
            os.close(slave)

            def pump_tty() -> None:
                while True:
                    try:
                        data = os.read(master, 4096)
                    except OSError:
                        data = b""
                    if not data:
                        return
                    loop.call_soon_threadsafe(events.put_nowait, ("stdout", data))

            readers = [loop.run_in_executor(None, pump_tty)]
        else:
            process = await asyncio.create_subprocess_exec(
                *start.command,
                env=env,
                cwd=cwd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )

            async def pump(stream: Any, kind: str) -> None:
                while data := await stream.read(4096):
                    await events.put((kind, data))

            readers = [
                asyncio.ensure_future(pump(process.stdout, "stdout")),
                asyncio.ensure_future(pump(process.stderr, "stderr")),
            ]

        async def feed() -> None:
            async for item in request_iterator:
                kind = item.WhichOneof("payload")
                if kind == "stdin":
                    if master is not None:
                        os.write(master, item.stdin)
                    else:
                        process.stdin.write(item.stdin)
                        await process.stdin.drain()
                elif kind == "resize" and master is not None:
                    fcntl.ioctl(
                        master,
                        termios.TIOCSWINSZ,
                        struct.pack("HHHH", item.resize.rows, item.resize.cols, 0, 0),
                    )
            if master is None and process.stdin is not None:
                process.stdin.close()

        feeder = asyncio.ensure_future(feed())
        waiter = asyncio.ensure_future(process.wait())
        try:
            while True:
                getter = asyncio.ensure_future(events.get())
                done, _ = await asyncio.wait(
                    {getter, waiter}, return_when=asyncio.FIRST_COMPLETED
                )
                if getter in done:
                    kind, data = getter.result()
                    if kind == "stdout":
                        yield pb.ExecSandboxEvent(
                            stdout=pb.ExecSandboxStdout(data=data)
                        )
                    else:
                        yield pb.ExecSandboxEvent(
                            stderr=pb.ExecSandboxStderr(data=data)
                        )
                    continue
                getter.cancel()
                if master is None:
                    await asyncio.gather(*readers)
                else:
                    await asyncio.sleep(0.1)
                while not events.empty():
                    kind, data = events.get_nowait()
                    yield pb.ExecSandboxEvent(stdout=pb.ExecSandboxStdout(data=data))
                yield pb.ExecSandboxEvent(
                    exit=pb.ExecSandboxExit(exit_code=process.returncode)
                )
                return
        finally:
            # A dropped stream stops the process's group, as the gateway does.
            feeder.cancel()
            if process.returncode is None:
                try:
                    os.killpg(process.pid, 9)
                except ProcessLookupError:
                    pass
            if master is not None:
                try:
                    os.close(master)
                except OSError:
                    pass


@contextmanager
def fake_gateway(state: FakeState | None = None) -> Iterator[tuple[str, FakeState]]:
    """A running fake gateway: its address and its state."""
    state = state or FakeState()
    ready = threading.Event()
    holder: dict[str, Any] = {}

    def serve() -> None:
        loop = asyncio.new_event_loop()
        holder["loop"] = loop

        async def main() -> None:
            server = grpc.aio.server()
            pb_grpc.add_OpenShellServicer_to_server(FakeOpenShell(state), server)
            holder["port"] = server.add_insecure_port("127.0.0.1:0")
            await server.start()
            stopping = asyncio.Event()
            holder["stopping"] = stopping
            ready.set()
            await stopping.wait()
            await server.stop(0)

        loop.run_until_complete(main())

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    ready.wait(10)
    try:
        yield f"127.0.0.1:{holder['port']}", state
    finally:
        holder["loop"].call_soon_threadsafe(holder["stopping"].set)
        thread.join(10)
