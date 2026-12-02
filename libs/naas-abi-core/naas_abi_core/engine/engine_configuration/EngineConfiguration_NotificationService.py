"""Configuration of the notification service. Every field has a default, so a
deployment needs none:

services:
  notification:
    store: "document"            # or "memory" (one process, tests)
    email_delay_minutes: 15      # email if still unread after this delay
    retention_days: 90           # remove read or closed items after this
    push_ttl_seconds: 86400      # how long a push service keeps an undelivered push
    push_hosts: [...]            # the push services endpoints may be on
    vapid_subject: null          # the VAPID contact; default the web app's URL
"""

from __future__ import annotations

from datetime import timedelta
from typing import Literal

from naas_abi_core.services.notification.webpush import DEFAULT_PUSH_HOSTS
from pydantic import BaseModel, ConfigDict, Field


class NotificationServiceConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store: Literal["document", "memory"] = "document"
    email_delay_minutes: int = Field(default=15, ge=0, le=7 * 24 * 60)
    retention_days: int = Field(default=90, ge=1)
    push_ttl_seconds: int = Field(default=24 * 3600, ge=0, le=28 * 24 * 3600)
    push_hosts: list[str] = Field(default_factory=lambda: list(DEFAULT_PUSH_HOSTS))
    vapid_subject: str | None = None

    def load(self):
        from naas_abi_core.services.notification.NotificationService import (
            NotificationService,
        )

        if self.store == "document":
            from naas_abi_core.services.notification.adapters.secondary.NotificationDocumentStore import (
                NotificationDocumentStore,
            )

            store = NotificationDocumentStore()
        else:
            from naas_abi_core.services.notification.adapters.secondary.NotificationMemoryStore import (
                NotificationMemoryStore,
            )

            store = NotificationMemoryStore()
        return NotificationService(
            store,  # type: ignore[arg-type]
            email_delay=timedelta(minutes=self.email_delay_minutes),
            retention=timedelta(days=self.retention_days),
            push_ttl_seconds=self.push_ttl_seconds,
            push_hosts=tuple(self.push_hosts),
            vapid_subject=self.vapid_subject,
        )

    def local_storage(self, *, document: str | None = None) -> str | None:
        if self.store == "document":
            return f"the document service: {document}" if document else None
        return "memory, in this process"
