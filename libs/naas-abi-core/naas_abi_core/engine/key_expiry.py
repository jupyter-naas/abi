"""Warnings about module service keys that expire soon (finding E10 of #904).

A module's key expires in a year (``services/iam/AGENTS.md``, "Service
accounts, keys, tokens and manifests"). When it does, the broker drops the
module: for the built-in IdP (``module/<project>/idp``), that is everyone's
sign-in to Nexus. The serving engine names each module key that expires
within ``WARN_BEFORE``, with its account and how to replace it, at start and
every ``CHECK_EVERY_SECONDS``.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from naas_abi_core import logger
from naas_abi_core.services.iam.IAMService import IAMService

WARN_BEFORE = timedelta(days=30)
CHECK_EVERY_SECONDS = 6 * 3600.0


def warn_expiring_module_keys(
    iam: IAMService, now: datetime | None = None
) -> list[str]:
    """Log a warning for every usable module key expiring within
    ``WARN_BEFORE``; return the messages."""
    now = now or datetime.now(UTC)
    messages = []
    for name, key in iam.expiring_module_keys(WARN_BEFORE, now=now):
        assert key.expires_at is not None
        days = max(0, (key.expires_at - now).days)
        messages.append(
            f"The service key {key.key_id} of {name} expires on "
            f"{key.expires_at:%Y-%m-%d} (in {days} days): the broker then drops "
            f"the module. Replace it with overlap: abi iam key rotate {name} "
            f"{key.key_id} --overlap, deploy the new value (its ABI_SERVICE_KEY; "
            "IDP_SERVICE_KEY for the built-in IdP), then abi iam key revoke "
            f"{name} {key.key_id}"
        )
    for message in messages:
        logger.warning(message)
    return messages


class KeyExpiryWatch:
    """Runs ``check`` at start, then every ``every_seconds``, on its own thread."""

    def __init__(
        self,
        iam: IAMService,
        *,
        every_seconds: float = CHECK_EVERY_SECONDS,
        check: Callable[..., list[str]] = warn_expiring_module_keys,
    ) -> None:
        self.iam, self.every_seconds, self._check = iam, every_seconds, check
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run, name="abi-key-expiry", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._check(self.iam)
            except Exception as exc:  # noqa: BLE001 - a warning, never a failure
                logger.debug(f"Could not check module key expiry: {exc!r}")
            self._stop.wait(self.every_seconds)
