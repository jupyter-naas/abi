"""The jobs in Nexus's ``file_archive_jobs`` table (migration 0080).

Each method opens a connection, runs one statement or two in one transaction and
gives the connection back: nothing is held while the worker reads or writes
storage. A worker claims a job with a conditional update (``transition``), so
two API processes never build the same one.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import fields as dataclass_fields
from datetime import datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.models import FileArchiveJobModel
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.port import (
    EXPIRED,
    FINISHED,
    IN_FLIGHT,
    PENDING,
    RUNNING,
    ArchiveJob,
    ArchiveJobStorePort,
)
from sqlalchemy import delete, func, insert, or_, select, update

_T = FileArchiveJobModel.__table__
_FIELDS = tuple(field.name for field in dataclass_fields(ArchiveJob))
_DATETIMES = ("created_at", "updated_at", "started_at", "finished_at", "expires_at")
# What ``transition`` may set besides the status.
_SETTABLE = frozenset(
    {
        "file_count",
        "total_bytes",
        "done_files",
        "done_bytes",
        "archive_bytes",
        "error_code",
        "started_at",
        "finished_at",
        "expires_at",
    }
)


def _naive(value: Any) -> datetime | None:
    """Rows are written as naive UTC; SQLite may hand them back as strings."""
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.replace(tzinfo=None) if value.tzinfo else value


def _job(row: Any) -> ArchiveJob:
    values = {name: getattr(row, name) for name in _FIELDS}
    for name in _DATETIMES:
        values[name] = _naive(values[name])
    return ArchiveJob(**values)


class SqlArchiveJobStore(ArchiveJobStorePort):
    def __init__(self, engine: Callable[[], Any]) -> None:
        # A callable: the app's AsyncEngine is created lazily at startup.
        self._engine = engine

    async def create(self, job: ArchiveJob) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(insert(_T).values({name: getattr(job, name) for name in _FIELDS}))

    async def get(self, job_id: str) -> ArchiveJob | None:
        async with self._engine().connect() as conn:
            row = (await conn.execute(select(_T).where(_T.c.id == job_id))).first()
        return _job(row) if row is not None else None

    async def list_for_user(self, user_id: str, *, now: datetime) -> list[ArchiveJob]:
        query = (
            select(_T)
            .where(
                _T.c.user_id == user_id,
                _T.c.status != EXPIRED,
                or_(_T.c.expires_at.is_(None), _T.c.expires_at > now),
            )
            .order_by(_T.c.created_at.desc(), _T.c.id.desc())
            .limit(100)
        )
        async with self._engine().connect() as conn:
            rows = (await conn.execute(query)).all()
        return [_job(row) for row in rows]

    async def count_in_flight(self, user_id: str) -> int:
        query = select(func.count()).where(_T.c.user_id == user_id, _T.c.status.in_(IN_FLIGHT))
        async with self._engine().connect() as conn:
            return int((await conn.execute(query)).scalar_one())

    async def next_pending(self) -> ArchiveJob | None:
        query = (
            select(_T)
            .where(_T.c.status == PENDING)
            .order_by(_T.c.created_at.asc(), _T.c.id.asc())
            .limit(1)
        )
        async with self._engine().connect() as conn:
            row = (await conn.execute(query)).first()
        return _job(row) if row is not None else None

    async def transition(
        self,
        job_id: str,
        from_statuses: tuple[str, ...],
        to_status: str,
        *,
        now: datetime,
        **fields: object,
    ) -> ArchiveJob | None:
        unknown = set(fields) - _SETTABLE
        if unknown:
            raise ValueError(f"Not a field a transition sets: {sorted(unknown)}")
        statement = (
            update(_T)
            .where(_T.c.id == job_id, _T.c.status.in_(from_statuses))
            .values(status=to_status, updated_at=now, **fields)
        )
        async with self._engine().begin() as conn:
            changed = (await conn.execute(statement)).rowcount
            if not changed:
                return None
            row = (await conn.execute(select(_T).where(_T.c.id == job_id))).first()
        return _job(row) if row is not None else None

    async def report_progress(
        self,
        job_id: str,
        *,
        done_files: int,
        done_bytes: int,
        now: datetime,
        file_count: int | None = None,
        total_bytes: int | None = None,
    ) -> bool:
        values: dict[str, object] = {
            "done_files": done_files,
            "done_bytes": done_bytes,
            "updated_at": now,
        }
        if file_count is not None:
            values["file_count"] = file_count
        if total_bytes is not None:
            values["total_bytes"] = total_bytes
        statement = update(_T).where(_T.c.id == job_id, _T.c.status == RUNNING).values(**values)
        async with self._engine().begin() as conn:
            return bool((await conn.execute(statement)).rowcount)

    async def delete(self, job_id: str) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(delete(_T).where(_T.c.id == job_id))

    async def finished_until(self, now: datetime) -> list[ArchiveJob]:
        query = select(_T).where(
            _T.c.status.in_(FINISHED), _T.c.expires_at.is_not(None), _T.c.expires_at <= now
        )
        async with self._engine().connect() as conn:
            rows = (await conn.execute(query)).all()
        return [_job(row) for row in rows]

    async def running_idle_since(self, before: datetime) -> list[ArchiveJob]:
        query = select(_T).where(_T.c.status == RUNNING, _T.c.updated_at < before)
        async with self._engine().connect() as conn:
            rows = (await conn.execute(query)).all()
        return [_job(row) for row in rows]

    async def delete_expired_before(self, before: datetime) -> int:
        statement = delete(_T).where(_T.c.status == EXPIRED, _T.c.expires_at < before)
        async with self._engine().begin() as conn:
            return int((await conn.execute(statement)).rowcount or 0)
