"""What the generic test sets of the ports share: a session and its placements."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.agent_session.AgentSessionPorts import Session, SessionState

T0 = datetime(2026, 12, 31, 9, 0, tzinfo=UTC)
ORGANIZATION = "abi:nexus:organization/org-1"
WORKSPACE = f"{ORGANIZATION}/nexus:workspace/ws-1"
PROJECT = f"{WORKSPACE}/work:project/p-1"


def a_session(session_id: str = "s-1", owner: str = "alice", **fields: Any) -> Session:
    given: dict[str, Any] = {
        "id": session_id,
        "owner": owner,
        "workspace_id": "ws-1",
        "profile_id": "fake",
        "state": SessionState.RUNNING,
        "created_at": T0,
        "updated_at": T0,
        "last_activity_at": T0,
        "container": WORKSPACE,
    }
    return Session(**{**given, **fields})
