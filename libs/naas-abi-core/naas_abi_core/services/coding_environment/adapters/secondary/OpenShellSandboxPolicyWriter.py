"""The sandbox policy writer of the OpenShell backend (``agent_session``'s
``SandboxPolicyWriter``), on the connection of an ``OpenShellAdapter``.

- ``live_sandboxes(container)``: ABI's sandboxes of an organisation (the
  OpenShell workspaces labelled with its ``abi.org``), of a workspace (its
  OpenShell workspace) or of a project (label ``abi.project``), read from the
  gateway; a sandbox that is being deleted is left out. Their placement comes
  from the raw annotations (``abi.org``, ``abi.workspace``, ``abi.project``),
  the hash of the policy ABI wrote last from ``abi.policy-hash``, and
  ``backend_id`` is the gateway's sandbox id (``metadata.id``), which its OCSF
  records name.
- ``gateway_identities()``: the subject (CN) of ABI's client certificate,
  under which the gateway's records name ABI's own calls.
- ``write(sandbox, policy)``: ``UpdateConfig`` with the whole policy, at the
  sandbox's ``metadata.resource_version`` (compare-and-set), with the new hash
  as an annotation. A sandbox changed meanwhile (``ABORTED``) or gone
  (``NOT_FOUND``) is a ``PolicyWriteConflict``: the service reads it again,
  composes again and writes again.
"""

from __future__ import annotations

from typing import Any

from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    ComposedSandboxPolicy,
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
    ANNOTATION_ORG,
    ANNOTATION_OWNER,
    ANNOTATION_POLICY_HASH,
    ANNOTATION_PROJECT,
    ANNOTATION_WORKSPACE,
    LABEL_MANAGED,
    LABEL_ORG,
    LABEL_PROJECT,
    OpenShellAdapter,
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


class OpenShellSandboxPolicyWriter(SandboxPolicyWriter):
    """See the module docstring. Built by ``OpenShellAdapter.sandbox_policy_writer``."""

    def __init__(self, adapter: OpenShellAdapter) -> None:
        self._adapter = adapter

    @property
    def _client(self) -> OpenShellClient:
        return self._adapter.client

    def base(self) -> PolicyBase:
        return self._adapter.policy_base()

    def bind_source(self, source: SandboxPolicySource) -> None:
        self._adapter.use_sandbox_policy(source)

    def gateway_identities(self) -> tuple[str, ...]:
        subject = self._adapter.operator_subject()
        return (subject,) if subject else ()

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
        try:
            self._client.update_policy(
                workspace,
                name,
                self._adapter.policy_message(policy),
                expected_resource_version=sandbox.resource_version,
                annotations={ANNOTATION_POLICY_HASH: policy.hash},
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
        )
