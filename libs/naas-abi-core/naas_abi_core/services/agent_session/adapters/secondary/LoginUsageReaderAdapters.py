"""A login's usage, read from its vendor with its token.

``LoginUsageReaderAnthropicAdapter``: ``GET https://api.anthropic.com/api/oauth/usage``
with ``Authorization: Bearer <token>`` and ``anthropic-beta: oauth-2025-04-20``.
No redirect is followed (a redirect must not carry the header), a 12 s
timeout, at most 1 MiB of the answer read, and only the known fields: the
windows ``five_hour``, ``seven_day``, ``seven_day_opus``, ``seven_day_sonnet``
(``utilization`` in percent, ``resets_at``) and ``extra_usage.is_enabled``.

- HTTP 200: ``ok``, with the reading.
- HTTP 403 whose error says the token lacks the ``user:profile`` scope (a
  ``claude setup-token`` token has the inference scope only): ``no_scope``.
  The token works; it cannot read its usage.
- HTTP 401, or another 403: ``rejected``.
- Anything else (no answer, a redirect, another status, an answer that cannot
  be read): ``unavailable``.

Nothing here logs, raises or returns the token; a log line names the status
or the error type only.

``LoginUsageReaderStaticAdapter``: a fake for tests and development.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx

from naas_abi_core import logger
from naas_abi_core.services.agent_session.LoginPorts import (
    CLAUDE_CODE_TOKEN,
    LoginToken,
    LoginUsageReader,
    UsageReading,
    UsageResult,
    UsageStatus,
    UsageWindow,
)

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
OAUTH_BETA = "oauth-2025-04-20"
TIMEOUT_SECONDS = 12.0
MAX_ANSWER_BYTES = 1024 * 1024
WINDOWS = ("five_hour", "seven_day", "seven_day_opus", "seven_day_sonnet")
# The scope a token needs to read its usage.
PROFILE_SCOPE = "user:profile"


def _now() -> datetime:
    return datetime.now(UTC)


def _time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def parse_reading(body: Any, read_at: datetime) -> UsageReading | None:
    """The known fields of an answer, or None when it is not an object."""
    if not isinstance(body, dict):
        return None
    windows = []
    for name in WINDOWS:
        window = body.get(name)
        if not isinstance(window, dict):
            continue
        utilization = window.get("utilization")
        if isinstance(utilization, bool) or not isinstance(utilization, int | float):
            continue
        windows.append(
            UsageWindow(
                name=name,
                utilization=float(utilization),
                resets_at=_time(window.get("resets_at")),
            )
        )
    extra = body.get("extra_usage")
    enabled = extra.get("is_enabled") if isinstance(extra, dict) else None
    return UsageReading(
        read_at=read_at,
        windows=tuple(windows),
        extra_usage=enabled if isinstance(enabled, bool) else None,
    )


def _lacks_profile_scope(body: bytes) -> bool:
    try:
        error = json.loads(body).get("error") or {}
    except (ValueError, AttributeError):
        return False
    message = error.get("message") if isinstance(error, dict) else None
    return isinstance(message, str) and PROFILE_SCOPE in message


class LoginUsageReaderAnthropicAdapter(LoginUsageReader):
    def __init__(
        self,
        *,
        url: str = USAGE_URL,
        timeout_seconds: float = TIMEOUT_SECONDS,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        """``transport``: an httpx transport (a mock one in tests)."""
        self._url = url
        self._timeout = timeout_seconds
        self._transport = transport
        self._clock = clock

    def read(self, kind: str, token: LoginToken) -> UsageResult:
        if kind != CLAUDE_CODE_TOKEN:
            return UsageResult(UsageStatus.UNAVAILABLE)
        try:
            with (
                httpx.Client(
                    follow_redirects=False,
                    timeout=self._timeout,
                    transport=self._transport,
                ) as client,
                client.stream(
                    "GET",
                    self._url,
                    headers={
                        "Authorization": "Bearer " + token.reveal(),
                        "anthropic-beta": OAUTH_BETA,
                        "Accept": "application/json",
                        "User-Agent": "naas-abi",
                    },
                ) as answer,
            ):
                status = answer.status_code
                body = self._read_body(answer)
        except Exception as exc:  # noqa: BLE001 - no answer: unavailable
            logger.warning(
                f"agent_session: a login's usage could not be read ({type(exc).__name__})"
            )
            return UsageResult(UsageStatus.UNAVAILABLE)
        if status == 200:
            if body is None:
                return UsageResult(UsageStatus.UNAVAILABLE)
            try:
                reading = parse_reading(json.loads(body), self._clock())
            except ValueError:
                reading = None
            if reading is None:
                logger.warning("agent_session: a login's usage answer is not readable")
                return UsageResult(UsageStatus.UNAVAILABLE)
            return UsageResult(UsageStatus.OK, reading)
        if status == 403 and body is not None and _lacks_profile_scope(body):
            return UsageResult(UsageStatus.NO_SCOPE)
        if status in (401, 403):
            return UsageResult(UsageStatus.REJECTED)
        logger.warning(f"agent_session: a login's usage read got HTTP {status}")
        return UsageResult(UsageStatus.UNAVAILABLE)

    @staticmethod
    def _read_body(answer: httpx.Response) -> bytes | None:
        """At most ``MAX_ANSWER_BYTES`` (decoded); None past it."""
        chunks: list[bytes] = []
        size = 0
        for chunk in answer.iter_bytes():
            size += len(chunk)
            if size > MAX_ANSWER_BYTES:
                return None
            chunks.append(chunk)
        return b"".join(chunks)


class LoginUsageReaderStaticAdapter(LoginUsageReader):
    """One answer for every token (tests, development): ``status`` and the
    reading of an ``ok`` answer. ``calls`` counts the vendor calls by kind."""

    def __init__(
        self,
        status: UsageStatus = UsageStatus.OK,
        *,
        windows: tuple[UsageWindow, ...] = (
            UsageWindow("five_hour", 12.0),
            UsageWindow("seven_day", 34.0),
        ),
        extra_usage: bool | None = False,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        self.status = status
        self.windows = windows
        self.extra_usage = extra_usage
        self._clock = clock
        self.calls: list[str] = []
        self._lock = threading.Lock()

    def read(self, kind: str, token: LoginToken) -> UsageResult:
        with self._lock:
            self.calls.append(kind)
        if self.status != UsageStatus.OK:
            return UsageResult(self.status)
        return UsageResult(
            UsageStatus.OK,
            UsageReading(
                read_at=self._clock(),
                windows=self.windows,
                extra_usage=self.extra_usage,
            ),
        )
