"""Paused schedules in the Document Service, where job hosts read them.

One collection per project (``job_pauses_collection(project)``) in each module's
namespace, one document per paused job (its name): what the SDK's ``JobHost`` reads
before running a schedule's tick. Written through the platform document root
(``document_admin``); resuming deletes the document.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.sysadmin.port import SourceUnavailable
from naas_abi_core.services.document.DocumentPort import (
    CollectionNotFound,
    CollectionSpec,
    DocumentNotFound,
)


class DocumentJobPauses:
    def __init__(self, documents: Callable[[], Any], project: str) -> None:
        from naas_abi_sdk.jobs import job_pauses_collection

        self._documents = documents
        self.collection = job_pauses_collection(project)

    def _view(self, module_id: str) -> Any:
        try:
            return self._documents().for_namespace(module_id)
        except Exception as exc:  # noqa: BLE001 - backend errors make the source unavailable
            raise SourceUnavailable("pauses", f"{type(exc).__name__}: {exc}") from exc

    def _paused(self, module_id: str) -> set[str]:
        view = self._view(module_id)
        try:
            page = view.find(self.collection, limit=1000)
        except CollectionNotFound:
            return set()
        except Exception as exc:  # noqa: BLE001
            raise SourceUnavailable("pauses", f"{type(exc).__name__}: {exc}") from exc
        return {doc.id for doc in page.items if (doc.data or {}).get("paused")}

    async def paused(self, module_id: str) -> set[str]:
        return await asyncio.to_thread(self._paused, module_id)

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
        await asyncio.to_thread(self._set, module_id, job, paused, by)
