"""Abi tools for Nexus Code sandboxes (Slides-parity).

When a repo is open and a local sandbox sidecar is bound, tools read/write the
live checkout. Otherwise they return a clear unavailable message.
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool, tool
from naas_abi_core.services.agent.confirmation import (
    clear_unconfirmed_writes,
    needs_confirmation,
    with_unconfirmed_writes,
)
from naas_abi_core.services.agent.context import (
    coder_workspace_base,
    coding_active_branch,
    coding_active_repo,
    coding_harness_base,
)
from naas_abi_core.services.agent.tools.workspace_tools import (
    REQUIRES_WORKSPACE_KEY,
    write_needs_asking,
    written_unasked,
)
from naas_abi_core.services.agent.tools.workspace_tools import _call as _sidecar_call
from naas_abi_core.services.coding_environment.adapters.secondary.OpencodeHarnessClient import (
    run_task as run_harness_task,
)

_NO_SANDBOX = (
    "No coding sandbox is connected to this session. Open a repository in Code "
    "and wait for the sandbox runtime to become ready."
)
_NO_HARNESS = (
    "No coding harness is connected. Open a repository in Code and wait for the "
    "sandbox runtime (OpenCode) to become ready."
)


def _harness_model() -> str | None:
    try:
        from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
            EngineConfiguration,
        )

        configuration = EngineConfiguration.load_configuration()
        adapter_cfg = (
            configuration.services.coding_environment.coding_environment_adapter
        )
        if adapter_cfg.adapter != "local_directory" or not adapter_cfg.config:
            return None
        model = adapter_cfg.config.get("opencode_model")
        return str(model) if model else None
    except (ImportError, AttributeError, ValueError, OSError):
        return None


def _coding_context() -> dict[str, str | None]:
    return {
        "repo_id": coding_active_repo.get(),
        "branch": coding_active_branch.get(),
        "sidecar_bound": bool(coder_workspace_base.get()),
        "harness_bound": bool(coding_harness_base.get()),
    }


def coding_tools() -> list[BaseTool]:
    @tool(return_direct=False)
    def read_coding_file(path: str) -> dict[str, Any]:
        """Read a UTF-8 text file from the open coding sandbox checkout."""
        result = _sidecar_call("read_file", {"path": path})
        result["coding_context"] = _coding_context()
        return result

    @tool(return_direct=False)
    @needs_confirmation(
        lambda path, content: f"Write {len(content or '')} characters to {path}",
        when=lambda path, content: write_needs_asking(path),
    )
    def write_coding_file(path: str, content: str) -> dict[str, Any]:
        """Create or overwrite a file in the open coding sandbox checkout."""
        result = written_unasked(
            path, _sidecar_call("write_file", {"path": path, "content": content})
        )
        result["coding_context"] = _coding_context()
        return result

    @tool(return_direct=False)
    def list_coding_dir(path: str = ".") -> dict[str, Any]:
        """List files and directories under ``path`` in the coding sandbox."""
        result = _sidecar_call("list_dir", {"path": path})
        result["coding_context"] = _coding_context()
        return result

    @tool(return_direct=False)
    @needs_confirmation(
        lambda command, cwd: with_unconfirmed_writes(
            f"Run in the coding sandbox ({cwd}): {command}"
        )
    )
    def run_in_coding_sandbox(command: str, cwd: str = ".") -> dict[str, Any]:
        """Run a shell command in the coding sandbox checkout. The user approves
        each command in the chat before it runs."""
        clear_unconfirmed_writes()
        result = _sidecar_call(
            "run_terminal", {"command": command, "cwd": cwd, "timeout_s": 120}
        )
        result["coding_context"] = _coding_context()
        return result

    @tool(return_direct=False)
    @needs_confirmation(
        lambda message, session_id: with_unconfirmed_writes(
            f"Let the coding agent work in the sandbox: {message}"
        )
    )
    def run_coding_harness_task(message: str, session_id: str = "") -> dict[str, Any]:
        """Delegate a multi-step coding task to the managed OpenCode harness.
        The user approves the task in the chat before it starts; approved, the
        harness edits files and runs commands in the sandbox for it."""
        base = coding_harness_base.get()
        if not base:
            return {"error": _NO_HARNESS, "coding_context": _coding_context()}
        clear_unconfirmed_writes()
        result = run_harness_task(
            base,
            message,
            model=_harness_model(),
            session_id=session_id or None,
        )
        result["coding_context"] = _coding_context()
        return result

    sidecar_tools = [
        read_coding_file,
        write_coding_file,
        list_coding_dir,
        run_in_coding_sandbox,
    ]
    # Like the default workspace tools, these need the sidecar: the model only
    # sees them when one is bound, else Abi lists "Workspace Files" with
    # list_coding_dir instead of handing off to Files.
    for sidecar_tool in sidecar_tools:
        sidecar_tool.metadata = {
            **(sidecar_tool.metadata or {}),
            REQUIRES_WORKSPACE_KEY: True,
        }
    return [*sidecar_tools, run_coding_harness_task]
