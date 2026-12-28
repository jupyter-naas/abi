"""Paused schedules in the Document Service, where job hosts read them.

One collection per project (``job_pauses_collection(project)``) in each module's
namespace, one document per paused job (its name): what the SDK's ``JobHost`` reads
before running a schedule's tick. Written through the platform document root
(``document_admin``); resuming deletes the document.

A module's namespace is the platform's, whatever workspace is open in Nexus: pauses are
read and written with no call container, as job hosts read them. Made from the
workspace of the request, creating the collection or a pause in it is refused
(``container_mismatch``).

Reads and writes run on the store's own threads, as the run store's do: on the default
executor they queue behind other work (maintenance jobs, triple store calls), and the
Orchestrations overview waits for them.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any, TypeVar

from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import JobPause
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.port import SourceUnavailable
from naas_abi_core.engine.call_context import inside
from naas_abi_core.services.document.DocumentPort import (
    CollectionNotFound,
    CollectionSpec,
    DocumentNotFound,
)

T = TypeVar("T")
# Threads reading and writing pauses: at most this many at once per API process.
THREADS = 4


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _pause(data: dict[str, Any]) -> JobPause:
    """A pause document as the overview shows it (a host's automatic pause says why)."""
    try:
        failures = max(0, int(data.get("failures") or 0))
    except (TypeError, ValueError):
        failures = 0
    return JobPause(
        by=str(data.get("by") or ""),
        at=_text(data.get("at")),
        reason=str(data.get("reason") or ""),
        failures=failures,
        since=_text(data.get("since")),
        probe_at=_text(data.get("probe_at")),
    )


class DocumentJobPauses:
    def __init__(
        self, documents: Callable[[], Any], project: str, *, threads: int = THREADS
    ) -> None:
        from naas_abi_sdk.jobs import job_pauses_collection

        self._documents = documents
        self.collection = job_pauses_collection(project)
        self._executor = ThreadPoolExecutor(max_workers=threads, thread_name_prefix="job-pauses")

    async def _call(self, fn: Callable[..., T], *args: Any) -> T:
        # Like asyncio.to_thread (context variables included), on the store's threads,
        # at the platform (no call container).
        context = contextvars.copy_context()
        return await asyncio.get_running_loop().run_in_executor(
            self._executor, functools.partial(context.run, _at_platform, fn, *args)
        )

    def _view(self, module_id: str) -> Any:
        try:
            return self._documents().for_namespace(module_id)
        except Exception as exc:  # noqa: BLE001 - backend errors make the source unavailable
            raise SourceUnavailable("pauses", f"{type(exc).__name__}: {exc}") from exc

    def _paused(self, module_id: str) -> dict[str, JobPause]:
        view = self._view(module_id)
        try:
            page = view.find(self.collection, limit=1000)
        except CollectionNotFound:
            return {}
        except Exception as exc:  # noqa: BLE001
            raise SourceUnavailable("pauses", f"{type(exc).__name__}: {exc}") from exc
        return {
            doc.id: _pause(doc.data or {}) for doc in page.items if (doc.data or {}).get("paused")
        }

    async def paused(self, module_id: str) -> dict[str, JobPause]:
        return await self._call(self._paused, module_id)

    def _set(self, module_id: str, job: str, paused: bool, by: str) -> None:
        view = self._view(module_id)
        try:
            if paused:
                view.ensure_collection(CollectionSpec(name=self.collection))
                view.put(
                    self.collection,
                    job,
                    {"paused": True, "by": by, "at": datetime.now(UTC).isoformat()},
                )
            else:
                try:
                    view.delete(self.collection, job)
                except (DocumentNotFound, CollectionNotFound):
                    pass
        except Exception as exc:  # noqa: BLE001
            raise SourceUnavailable("pauses", f"{type(exc).__name__}: {exc}") from exc

    async def set_paused(self, module_id: str, job: str, paused: bool, *, by: str) -> None:
        await self._call(self._set, module_id, job, paused, by)


def _at_platform(fn: Callable[..., T], *args: Any) -> T:
    with inside(None):
        return fn(*args)
