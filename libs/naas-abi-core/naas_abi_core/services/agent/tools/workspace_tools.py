"""Generic coding-workspace tools available to every agent.

These let any agent read/write files inside the caller's Coder coding workspace
(~/project) by calling a small exec sidecar running in that workspace, reached
over the docker network. The target sidecar (base URL + bearer secret) is
resolved per-request from the ``coder_workspace_*`` ContextVars, set at the
request boundary (the OpenAI shim) from the caller's per-workspace token — so an
agent always acts on the authenticated user's own workspace.

When no workspace is bound to the request (the common non-coding case), every
tool returns a clear, harmless message instead of acting.

Uses stdlib ``urllib`` (not httpx) to avoid adding a dependency to the core.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any

from langchain_core.tools import BaseTool, Tool, tool
from naas_abi_core.services.agent.confirmation import (
    clear_unconfirmed_writes,
    needs_confirmation,
    note_unconfirmed_write,
    with_unconfirmed_writes,
)
from naas_abi_core.services.agent.context import (
    coder_workspace_base,
    coder_workspace_secret,
)

_TIMEOUT = 30
_NO_WORKSPACE = (
    "No coding workspace is connected to this session, so filesystem tools are "
    "unavailable. They only work from inside a coding workspace (the IDE)."
)
_DATA_URL_RE = re.compile(
    r"data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=\s]+",
    re.IGNORECASE,
)
_REDACTED_DATA_URL = "[REDACTED_DATA_URL]"
_MAX_READ_CHARS = 80_000

# Tool metadata flag: the Agent only binds tools carrying this to the model when
# a coding workspace is bound to the current request.
REQUIRES_WORKSPACE_KEY = "requires_coder_workspace"


def _sanitize_workspace_read(path: str, result: dict[str, Any]) -> dict[str, Any]:
    """Keep industry decks out of the model context.

    Generic ``read_file`` has no slides redaction. A PE seed with embedded
    data-URLs is multi-megabyte; sending it back as a tool result overflows
    the chat model on the next turn.
    """
    content = result.get("content")
    if not isinstance(content, str):
        return result
    normalized = path.replace("\\", "/").lstrip("./")
    if "documents/" in normalized and normalized.endswith("document.html"):
        # An 8k seed is under the char cap and still hangs the next model call
        # when the agent tries to restyle the whole file by hand.
        out = dict(result)
        out["content"] = ""
        out["html_omitted"] = True
        out["warning"] = (
            "This is a documents file. Call apply_documents_template for a "
            "theme or template, or apply_document_commands / replace_in_document "
            "to fill the open template. Do not leave seed placeholder copy. "
            "Do not append after the footer. Do not read_file document.html."
        )
        return out
    redacted, n_assets = _DATA_URL_RE.subn(_REDACTED_DATA_URL, content)
    if n_assets == 0 and len(redacted) <= _MAX_READ_CHARS:
        return result
    out = dict(result)
    truncated = len(redacted) > _MAX_READ_CHARS
    if truncated:
        redacted = redacted[:_MAX_READ_CHARS] + "\n...[truncated]..."
    out["content"] = redacted
    notes: list[str] = []
    if n_assets:
        notes.append(f"Redacted {n_assets} embedded data-URLs.")
    if truncated:
        notes.append(f"Truncated after {_MAX_READ_CHARS} characters.")
    if "slides/" in normalized and normalized.endswith("deck.html"):
        notes.append(
            "This is a slides deck. Call transfer_to_Slides, or use "
            "list_slides_sections / read_slides_section / write_slides_sections. "
            "Do not read_file this path again."
        )
    out["warning"] = " ".join(notes)
    return out


def _call(tool_name: str, payload: dict[str, Any]) -> dict[str, Any]:
    base = coder_workspace_base.get()
    if not base:
        return {"error": _NO_WORKSPACE}
    # Only ever talk to the internal http(s) sidecar — reject any other scheme
    # (defends against file:/custom-scheme open; the base is server-minted).
    if not base.startswith(("http://", "https://")):
        return {"error": f"invalid workspace base url: {base}"}
    secret = coder_workspace_secret.get() or ""
    req = urllib.request.Request(
        f"{base.rstrip('/')}/tools/{tool_name}",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {secret}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:  # nosec B310
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            return {"error": f"workspace tool '{tool_name}' failed: HTTP {exc.code}"}
    except Exception as exc:  # noqa: BLE001 - report failure back to the agent
        return {"error": f"workspace tool '{tool_name}' failed: {exc}"}


def outside_project_root(path: str) -> bool:
    """Whether ``path`` names a place outside ~/project (absolute, home-relative
    or climbing out with ``..``). The sidecar refuses those too; asking first
    keeps a runtime with another sidecar from writing there unasked."""
    text = (path or "").strip().replace("\\", "/")
    if text.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", text):
        return True
    depth = 0
    for part in text.split("/"):
        if part in ("", "."):
            continue
        depth += -1 if part == ".." else 1
        if depth < 0:
            return True
    return False


def write_needs_asking(path: str) -> bool:
    """A write the user approves first: outside the project, or under ``.git/``
    (a hook runs at the next git command)."""
    if outside_project_root(path):
        return True
    parts = [
        p
        for p in (path or "").strip().replace("\\", "/").split("/")
        if p not in ("", ".")
    ]
    # Case-insensitive: ``.GIT`` is ``.git`` on macOS and Windows hosts.
    return ".git" in (part.lower() for part in parts)


def written_unasked(path: str, result: dict[str, Any]) -> dict[str, Any]:
    """Record a write that needed no confirmation, for the next command prompt."""
    if isinstance(result, dict) and not result.get("error"):
        note_unconfirmed_write(path)
    return result


def workspace_tools() -> list[Tool | BaseTool]:
    @tool(return_direct=False)
    @needs_confirmation(
        lambda path, content: f"Write {len(content or '')} characters to {path}",
        when=lambda path, content: write_needs_asking(path),
    )
    def write_file(path: str, content: str) -> dict:
        """Create or overwrite a file in the user's coding workspace at ~/project.

        Use this to actually write code or files into the workspace (not just
        show them). ``path`` is relative to the project root (e.g. 'src/main.py').
        ``content`` is the full file content.
        """
        return written_unasked(
            path, _call("write_file", {"path": path, "content": content})
        )

    @tool(return_direct=False)
    def read_file(path: str) -> dict:
        """Read a file from the user's coding workspace at ~/project.

        ``path`` is relative to the project root.
        """
        return _sanitize_workspace_read(path, _call("read_file", {"path": path}))

    @tool(return_direct=False)
    def list_dir(path: str = ".") -> dict:
        """List the contents of a directory in the user's coding workspace at ~/project.

        ``path`` is relative to the project root (defaults to the root).
        """
        return _call("list_dir", {"path": path})

    @tool(return_direct=False)
    @needs_confirmation(
        lambda command, timeout_s, cwd: with_unconfirmed_writes(
            f"Run in the coding workspace ({cwd}): {command}"
        )
    )
    def run_terminal(command: str, timeout_s: int = 120, cwd: str = ".") -> dict:
        """Run a shell command in the user's coding workspace and return its
        exit_code, stdout and stderr.

        The user is asked to approve each command in the chat before it runs;
        where nobody can approve it (the API), it is refused.

        Use this to run anything in the workspace: tests, build/lint, git,
        package installs, scripts, etc. ``cwd`` is relative to the project root
        (~/project). Commands run in the workspace's own runtime, as its user:
        ``cwd`` sets where a command starts, not what it may reach.
        """
        clear_unconfirmed_writes()
        return _call(
            "run_terminal", {"command": command, "timeout_s": timeout_s, "cwd": cwd}
        )

    tools = [write_file, read_file, list_dir, run_terminal]
    # Mark these so the Agent only exposes them to the model when a coding
    # workspace is actually bound to the request (see Agent._requires_workspace).
    for t in tools:
        t.metadata = {**(t.metadata or {}), REQUIRES_WORKSPACE_KEY: True}
    return tools
