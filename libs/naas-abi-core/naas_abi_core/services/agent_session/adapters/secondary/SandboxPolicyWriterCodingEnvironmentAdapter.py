"""The sandboxes of the engine's ``coding_environment``: its backend's writer.

At ``wire_services`` it takes the writer of the coding environment's backend
(``CodingEnvironmentService.sandbox_policy_writer``: the OpenShell adapter's,
on the same gateway connection) and gives it the policy service as its source
(``bind_source``), so a new sandbox gets the composed policy and a start
writes it again. With no coding environment, or a backend that writes no
policy (the NATS client of another engine, Coder, a local directory), there
are no sandboxes to write: a save stores the document and updates none.
"""

from __future__ import annotations

from typing import Any

from naas_abi_core import logger
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    ComposedSandboxPolicy,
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

    def wire_services(self, services: Any) -> None:
        if not services.coding_environment_available():
            return
        try:
            writer = services.coding_environment.sandbox_policy_writer()
        except Exception as exc:  # noqa: BLE001 - no writer: nothing is written
            logger.warning(
                f"agent_session: the coding environment gives no sandbox policy "
                f"writer ({type(exc).__name__})"
            )
            return
        self._writer = writer
        if writer is not None and self._source is not None:
            writer.bind_source(self._source)

    @property
    def wired(self) -> bool:
        """Whether a backend writes the policies."""
        return self._writer is not None

    def base(self) -> PolicyBase:
        return self._writer.base() if self._writer is not None else PolicyBase()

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
