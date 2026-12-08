"""The API's readiness (``GET /readyz``, #1796).

Ready once the start-up (the engine load, the modules' start hooks) is done. In
``ABI_PROCESS_MODE=api`` also only while the serving engine answers on NATS: the
API reaches every kernel service through it. Its answer is kept ``ttl`` seconds,
so a load balancer polling often does not turn into NATS traffic.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any


class Readiness:
    def __init__(
        self,
        mode: str,
        probe: Callable[[], Any] | None = None,
        *,
        ttl: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.mode = mode
        self._probe = probe
        self._ttl = ttl
        self._clock = clock
        self._lock = threading.Lock()
        self._answer: tuple[float, bool] | None = None

    def _engine_answers(self) -> bool:
        if self._probe is None:
            return True
        now = self._clock()
        with self._lock:
            if self._answer is not None and now - self._answer[0] < self._ttl:
                return self._answer[1]
        try:
            self._probe()
            answers = True
        except Exception:  # noqa: BLE001 - not ready is the answer
            answers = False
        with self._lock:
            self._answer = (now, answers)
        return answers

    def check(self, *, started: bool) -> tuple[int, dict[str, str]]:
        """``(status code, body)`` for ``/readyz``."""
        if not started:
            return 503, {"status": "starting", "mode": self.mode}
        if not self._engine_answers():
            return 503, {"status": "engine unreachable", "mode": self.mode}
        return 200, {"status": "ready", "mode": self.mode}
