"""The sandboxes of the engine's ``coding_environment``: its backend's writer.

At ``wire_services`` it takes the writer of the coding environment's backend
(``CodingEnvironmentService.sandbox_policy_writer``: the OpenShell adapter's,
on the same gateway connection) and gives it the policy service as its source
(``bind_source``), so a new sandbox gets the composed policy and a start
writes it again. With no coding environment, or a backend that writes no
policy (the NATS client of another engine, Coder, a local directory), there
are no sandboxes to write: a save stores the document and updates none. The
wiring then logs a warning once, and the engine hosts no reconcile job
(``wired`` is False).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from naas_abi_core import logger
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    ComposedSandboxPolicy,
    DraftChunk,
    DraftNotPending,
    DraftWatch,
    LiveSandbox,
    PolicyBase,
    PolicyWriteConflict,
    SandboxPolicySource,
    SandboxPolicyWriter,
)


class SandboxPolicyWriterCodingEnvironmentAdapter(SandboxPolicyWriter):
    def __init__(self) -> None:
        self._writer: SandboxPolicyWriter | None = None
        self._source: SandboxPolicySource | None = None
        self._wired_once = False

    def wire_services(self, services: Any) -> None:
        self._wired_once = True
        if not services.coding_environment_available():
            self._unwired("this engine has no coding environment")
            return
        try:
            writer = services.coding_environment.sandbox_policy_writer()
        except Exception as exc:  # noqa: BLE001 - no writer: nothing is written
            self._unwired(f"its writer failed ({type(exc).__name__})")
            return
        if writer is None:
            self._unwired(
                "the coding environment's backend writes no policy (another "
                "engine's, or not OpenShell)"
            )
            return
        self._writer = writer
        if self._source is not None:
            writer.bind_source(self._source)

    @staticmethod
    def _unwired(why: str) -> None:
        logger.warning(
            f"agent_session: sandbox policies are stored but not enforced: {why}. "
            "Run agent_session on the engine that runs coding_environment with "
            "OpenShell, or set services.agent_session.sandbox_policy.writer to none"
        )

    @property
    def wired(self) -> bool:
        """Whether a backend writes the policies: True before the engine
        wires this adapter, then whether the wiring found a writer."""
        return self._writer is not None or not self._wired_once

    def base(self, repositories: Sequence[str] = ()) -> PolicyBase:
        if self._writer is None:
            return PolicyBase()
        return self._writer.base(repositories)

    def live_sandboxes(self, container: str | None) -> list[LiveSandbox]:
        return (
            self._writer.live_sandboxes(container) if self._writer is not None else []
        )

    def sandbox(self, sandbox_id: str) -> LiveSandbox | None:
        return self._writer.sandbox(sandbox_id) if self._writer is not None else None

    def write(self, sandbox: LiveSandbox, policy: ComposedSandboxPolicy) -> LiveSandbox:
        if self._writer is None:
            raise PolicyWriteConflict(f"No backend holds sandbox {sandbox.id}")
        return self._writer.write(sandbox, policy)

    def bind_source(self, source: SandboxPolicySource) -> None:
        self._source = source
        if self._writer is not None:
            self._writer.bind_source(source)

    def refresh_backend(self) -> int:
        return self._writer.refresh_backend() if self._writer is not None else 0

    def drafts(self, sandbox_id: str) -> list[DraftChunk]:
        return self._writer.drafts(sandbox_id) if self._writer is not None else []

    def approve_draft(self, sandbox_id: str, chunk: DraftChunk) -> None:
        if self._writer is None:
            raise DraftNotPending(f"No backend holds sandbox {sandbox_id}")
        self._writer.approve_draft(sandbox_id, chunk)

    def reject_draft(self, sandbox_id: str, chunk_id: str, reason: str) -> None:
        if self._writer is None:
            raise DraftNotPending(f"No backend holds sandbox {sandbox_id}")
        self._writer.reject_draft(sandbox_id, chunk_id, reason)

    def watch_drafts(self, sandbox_id: str, after_cursor: str = "") -> DraftWatch:
        if self._writer is None:
            raise ValueError(f"No backend holds sandbox {sandbox_id}")
        return self._writer.watch_drafts(sandbox_id, after_cursor)

    def gateway_identities(self) -> tuple[str, ...]:
        return self._writer.gateway_identities() if self._writer is not None else ()
