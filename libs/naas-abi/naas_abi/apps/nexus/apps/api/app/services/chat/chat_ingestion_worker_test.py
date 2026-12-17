"""A queued chat ingestion job runs for the user who uploaded the file."""

from __future__ import annotations

import asyncio

from naas_abi.apps.nexus.apps.api.app.services.chat import chat_ingestion_worker
from naas_abi_core.engine.call_context import ANONYMOUS, current_call_context, service_account, user


def test_a_job_runs_as_api_on_behalf_of_its_uploader(monkeypatch):
    seen = []

    async def process(payload):
        seen.append(current_call_context())

    monkeypatch.setattr(chat_ingestion_worker, "process_chat_ingestion_job", process)
    asyncio.run(chat_ingestion_worker._as_uploader({"user_id": "u-42"}))

    (context,) = seen
    assert context.principal == service_account("api")
    assert context.on_behalf_of == user("u-42")


def test_a_job_naming_no_user_runs_as_nobody_and_still_reaches_its_handling(monkeypatch):
    """Not a KeyError before the job's own error handling, which would leave
    it queued; not api alone, which would widen the job."""
    seen = []

    async def process(payload):
        seen.append(current_call_context())

    monkeypatch.setattr(chat_ingestion_worker, "process_chat_ingestion_job", process)
    asyncio.run(chat_ingestion_worker._as_uploader({"job_id": "j-1"}))

    (context,) = seen
    assert context.principal == ANONYMOUS.principal
    assert context.on_behalf_of is None


# -- #904 C8: a job's status is its uploader's alone -------------------------------------------


class _Db:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def commit(self) -> None:
        return None


def _job_world(monkeypatch):
    """One job of ``owner`` in ``ws-1``; every status written and every event emitted."""
    from naas_abi.apps.nexus.apps.api.app.services.chat.chat_ingestion_jobs import (
        ChatIngestionJobRecord,
    )

    statuses: list[dict] = []
    to_users: list[tuple[str, str, dict]] = []
    to_workspaces: list[tuple[str, str, dict]] = []

    class Jobs:
        def __init__(self, db):
            pass

        async def update_status(self, job_id, status, **fields):
            statuses.append({"status": status, **fields})
            return ChatIngestionJobRecord(
                id=job_id,
                conversation_id="conv-1",
                workspace_id="ws-1",
                user_id="owner",
                source_type="my_drive",
                source_path="naas_abi/my-drive/owner/a.pdf",
                embedding_model="m",
                embedding_dimension=3,
                status=status,
                progress=fields.get("progress"),
                cache_hit=None,
                file_sha256=None,
                collection_name=None,
                chunks_count=None,
                error_code=fields.get("error_code"),
                error_message=fields.get("error_message"),
                attempt=1,
                max_attempts=3,
                created_at=None,
                updated_at=None,
                started_at=None,
                finished_at=None,
            )

    class Socket:
        async def emit_to_user(self, user_id, event, data):
            to_users.append((user_id, event, data))

        async def broadcast_to_workspace(self, workspace_id, event, data):
            to_workspaces.append((workspace_id, event, data))

    monkeypatch.setattr(chat_ingestion_worker, "AsyncSessionLocal", _Db)
    monkeypatch.setattr(chat_ingestion_worker, "ChatIngestionJobService", Jobs)
    monkeypatch.setattr(chat_ingestion_worker, "WebSocketService", Socket)
    return statuses, to_users, to_workspaces


def test_ingestion_events_go_to_the_uploader_alone_without_the_error_text(monkeypatch):
    """The other members of the workspace (viewers too) receive nothing of
    someone's job; the uploader is not shown the exception (an internal
    address), which stays in the server log."""
    import naas_abi

    statuses, to_users, to_workspaces = _job_world(monkeypatch)

    def unavailable():
        raise RuntimeError("could not reach postgres://internal-db.svc:5432/nexus")

    monkeypatch.setattr(naas_abi.ABIModule, "get_instance", staticmethod(unavailable))

    asyncio.run(
        chat_ingestion_worker.process_chat_ingestion_job(
            {"job_id": "j-1", "user_id": "owner", "workspace_id": "ws-1"}
        )
    )

    assert to_workspaces == []
    assert [user for user, _, _ in to_users] == ["owner", "owner"]
    assert {event for _, event, _ in to_users} == {"chat.ingestion.status"}
    failed = to_users[-1][2]
    assert failed["status"] == "failed"
    assert "internal-db" not in repr(to_users)
    assert "internal-db" not in repr(statuses)
    assert failed["error"]
