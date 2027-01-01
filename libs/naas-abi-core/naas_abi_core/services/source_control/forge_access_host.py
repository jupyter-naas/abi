"""Runs ``ForgeAccess`` in the engine that serves: one thread, started and stopped by the
engine with the other work of the lease (``Engine``).

* After an IAM change (made in this process, or by another one: the store's revision
  moves), it waits ``settle_seconds`` for the other writes of the operation, then checks
  what IAM gives less of.
* Every ``sweep_seconds`` it compares each repository of the default forge with IAM, which
  finds what a missed change or a hand on the forge left. Every ``token_sweep_seconds`` the
  sweep reads the git tokens too.
* A pass that could not read or do everything runs again, after 10 s first, then after
  longer waits.

``mode``: ``enforce`` does it, ``report`` only logs what the sweep would do, ``off`` runs
nothing. A default forge where ABI has no user accounts (GitHub, GitLab, local
repositories) has nothing to compare: the thread ends.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal

from naas_abi_core import logger
from naas_abi_core.services.source_control.forge_access import (
    LOWER,
    REMOVE,
    REVOKE,
    TAKE,
    ForgeAccess,
    GitTokenUses,
    Report,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

ENFORCE: Final = "enforce"
REPORT: Final = "report"
OFF: Final = "off"
Mode = Literal["enforce", "report", "off"]

RETRY_SECONDS = (10.0, 30.0, 60.0, 120.0, 300.0)


def _retry(failed: int) -> float:
    """How long to wait after a pass that was not whole, ``failed`` of them before."""
    return RETRY_SECONDS[min(failed, len(RETRY_SECONDS) - 1)]


@dataclass(frozen=True)
class ForgeAccessSettings:
    """``services.source_control.forge_access`` of the engine's configuration."""

    mode: Mode = ENFORCE
    sweep_seconds: float = 300.0
    token_sweep_seconds: float = 900.0
    token_grace_seconds: float = 900.0
    # After the start: the modules load, and Nexus moves its rights, first.
    first_sweep_seconds: float = 60.0
    revision_check_seconds: float = 2.0
    settle_seconds: float = 0.5


class SandboxGitTokens:
    """The git tokens in the sandboxes of the engine's own ``coding_environment``."""

    def __init__(self, service: Any) -> None:
        self._service = service

    def ready(self) -> bool:
        return True

    def held_git_tokens(self) -> Iterable[str]:
        return self._service.held_git_tokens()


class ForgeAccessHost:
    def __init__(
        self,
        source_control: SourceControlService,
        iam: Any,
        settings: ForgeAccessSettings,
        uses: Mapping[str, GitTokenUses],
    ) -> None:
        self.settings = settings
        self.access = ForgeAccess(
            source_control, iam, grace_seconds=settings.token_grace_seconds
        )
        for name, held in uses.items():
            self.access.add_uses(name, held)
        self._iam = iam
        self._changed = threading.Event()
        self._thread: threading.Thread | None = None
        self._revision: int | None = None

    def add_uses(self, name: str, uses: GitTokenUses) -> None:
        self.access.add_uses(name, uses)

    def start(self) -> None:
        if self.settings.mode == OFF or self._thread is not None:
            return
        self._iam.add_change_listener(self._on_change)
        self._thread = threading.Thread(
            target=self._run, name="abi-forge-access", daemon=True
        )
        self._thread.start()

    def halt(self) -> None:
        """No other call that takes something away starts. Returns at once."""
        self.access.stopped.set()
        self._changed.set()

    def stop(self, timeout: float = 5.0) -> None:
        """``halt``, and wait for the call to the forge that is running."""
        self.halt()
        self._iam.remove_change_listener(self._on_change)
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
            if thread.is_alive():
                logger.warning(
                    "Forge access: a call to the forge still runs at the stop"
                )

    def _on_change(self, _revision: int) -> None:
        """IAM's listener: called on the thread that wrote."""
        self._changed.set()

    def _run(self) -> None:
        try:
            self._loop()
        except NotImplementedError as exc:
            logger.info(f"Forge access: nothing to compare with IAM ({exc})")
            self._iam.remove_change_listener(self._on_change)

    def _loop(self) -> None:
        settings, stopped = self.settings, self.access.stopped
        report_only = settings.mode == REPORT
        next_sweep = next_tokens = time.monotonic() + settings.first_sweep_seconds
        next_check = 0.0
        swept, pending, failed = False, False, 0
        while not stopped.is_set():
            now = time.monotonic()
            if now >= next_sweep:
                pending = False
                # A sweep sees what was written before it.
                self._changed.clear()
                self._moved()
                tokens = now >= next_tokens
                report = self._pass(tokens=tokens, dry_run=report_only)
                ended = time.monotonic()
                swept = True
                if report.complete:
                    failed, wait = 0, settings.sweep_seconds
                    if tokens:
                        next_tokens = now + settings.token_sweep_seconds
                else:
                    wait = min(settings.sweep_seconds, _retry(failed))
                    failed += 1
                # Never more than half of the time: a large forge takes long to read.
                next_sweep = ended + max(wait, ended - now)
                next_check = ended + (ended - now)
            elif pending and now >= next_check:
                # The other writes of the same operation come first.
                stopped.wait(settings.settle_seconds)
                pending = False
                self._changed.clear()
                begun = time.monotonic()
                report = self._pass(check=True)
                ended = time.monotonic()
                next_check = ended + (ended - begun)
                if not report.complete:
                    next_sweep = min(next_sweep, ended + _retry(0))
            else:
                until = min(next_sweep, next_check) if pending else next_sweep
                self._changed.wait(
                    min(settings.revision_check_seconds, max(until - now, 0.01))
                )
                written = self._changed.is_set()
                self._changed.clear()
                # Before the first sweep, and with a report only, a sweep is enough.
                if (self._moved() or written) and swept and not report_only:
                    pending = True

    def _moved(self) -> bool:
        """Whether another process wrote to IAM. An unreadable revision says nothing."""
        try:
            revision = self._iam.store.revision()
        except Exception as exc:  # noqa: BLE001 - asked again at the next turn
            logger.warning(
                f"Forge access: IAM revision unreadable ({type(exc).__name__})"
            )
            return False
        moved = revision != self._revision
        self._revision = revision
        return moved

    def _pass(
        self, *, check: bool = False, tokens: bool = False, dry_run: bool = False
    ) -> Report:
        try:
            report = (
                self.access.check()
                if check
                else self.access.sweep(tokens=tokens, dry_run=dry_run)
            )
        except NotImplementedError:
            raise
        except Exception as exc:  # noqa: BLE001 - the thread goes on
            logger.exception("Forge access: a pass failed")
            return Report(failures=[type(exc).__name__])
        self._log(report)
        return report

    def _log(self, report: Report) -> None:
        if report.dry_run:
            for change in report.changes:
                logger.info(f"Forge access, report only: {change}")
        counts = report.counts()
        if report.changes:
            logger.info(
                f"Forge access{' (report only)' if report.dry_run else ''}: "
                f"{counts[REMOVE]} access(es) removed, {counts[LOWER]} lowered, "
                f"{counts[REVOKE]} git token(s) revoked, "
                f"{counts[TAKE]} repository(ies) taken from their owner"
            )
        if report.failures:
            logger.warning(
                f"Forge access: {len(report.failures)} thing(s) not decided, tried "
                f"again later: {'; '.join(report.failures[:5])}"
            )
        if report.owned:
            logger.warning(
                f"Forge access: {len(report.owned)} person(s) with no right in IAM own a "
                "repository that others use, an administrator must change its owner: "
                f"{'; '.join(report.owned[:5])}"
            )
        if report.undecided:
            logger.info(
                f"Forge access: {len(report.undecided)} access(es) kept, because a group "
                "of the identity provider may give the right"
            )
