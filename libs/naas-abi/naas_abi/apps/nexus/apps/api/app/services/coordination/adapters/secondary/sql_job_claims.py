"""``JobClaimsPort`` on Nexus's ``nexus_job_claims`` table (migration 0081).

A claim is a compare-and-set on the job's row: the update that moves ``last_run_at``
lands only where it is at least a period old, and the first claim of a job is an
insert that only one process can make (its primary key). Each claim is one short
transaction; nothing is held while the job runs. Datetimes are naive UTC.
"""

from __future__ import annotations

import os
import socket
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import UTC
from naas_abi.apps.nexus.apps.api.app.services.coordination.port import JobClaimsPort
from sqlalchemy import Column, DateTime, MetaData, String, Table, insert, select, update
from sqlalchemy.exc import IntegrityError

_METADATA = MetaData()
JOB_CLAIMS = Table(
    "nexus_job_claims",
    _METADATA,
    Column("name", String(255), primary_key=True),
    Column("last_run_at", DateTime, nullable=False),
    Column("holder", String(255)),
)


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def process_name() -> str:
    """Who claimed, for whoever reads the table: the host and the process id."""
    return f"{socket.gethostname()}:{os.getpid()}"[:255]


class SqlJobClaims(JobClaimsPort):
    def __init__(
        self,
        engine: Callable[[], Any],
        *,
        clock: Callable[[], datetime] = _utc_now,
        holder: str | None = None,
    ) -> None:
        self._engine = engine
        self._clock = clock
        self._holder = holder or process_name()

    async def claim(self, name: str, every_seconds: float) -> bool:
        now = self._clock()
        engine = self._engine()
        async with engine.begin() as connection:
            moved = await connection.execute(
                update(JOB_CLAIMS)
                .where(
                    JOB_CLAIMS.c.name == name,
                    JOB_CLAIMS.c.last_run_at <= now - timedelta(seconds=every_seconds),
                )
                .values(last_run_at=now, holder=self._holder)
            )
            if moved.rowcount == 1:
                return True
            found = await connection.execute(
                select(JOB_CLAIMS.c.name).where(JOB_CLAIMS.c.name == name)
            )
            if found.first() is not None:
                return False
        try:
            async with engine.begin() as connection:
                await connection.execute(
                    insert(JOB_CLAIMS).values(name=name, last_run_at=now, holder=self._holder)
                )
        except IntegrityError:
            return False  # another process made the first claim meanwhile
        return True
