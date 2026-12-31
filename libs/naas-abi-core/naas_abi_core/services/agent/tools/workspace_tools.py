"""The call of the Documents and Sheets tools to the exec sidecar of their runtime.

No agent has file or terminal tools of a coding workspace: an agent that works in a
clone is an agent session. The sidecar (base URL and bearer secret) comes from the
``coder_workspace_*`` ContextVars, set for a chat turn with an open document or workbook.
With none, the answer is a message, and the tools use git.

Uses stdlib ``urllib`` (not httpx) to avoid adding a dependency to the core.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from naas_abi_core.services.agent.context import (
    coder_workspace_base,
    coder_workspace_secret,
)

_TIMEOUT = 30
_NO_WORKSPACE = "No runtime is connected to this session."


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
