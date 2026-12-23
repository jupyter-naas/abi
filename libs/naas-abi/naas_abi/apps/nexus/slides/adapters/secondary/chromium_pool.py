"""``SealedBrowserPort`` on a warm pool of headless Chromium (Playwright).

Each worker is a thread that owns one Playwright instance and one sealed browser
(``browser.launch``), launched once and kept warm; every job gets a fresh sealed
context (``browser.sealed_context``), closed after it, so no deck sees another's page.
Playwright's sync API stays on the thread that started it, which is why the browsers
live on their own threads: callers on any thread (a FastAPI worker thread, an agent
tool) submit a job and wait for its result.

    pool = ChromiumPool(size=2)
    pool.start()                                   # optional: the first job starts it
    facts = pool.evaluate(html, "() => document.title")
    pool.close()

A worker whose browser died (a crash, an out-of-memory kill) launches a new one and
runs the job again, once. Without Chromium, every job raises ``BrowserUnavailable``.
"""

from __future__ import annotations

import logging
import os
import queue
import threading
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any, TypeVar

from naas_abi.apps.nexus.slides.browser import (
    BROWSER_USER,
    BrowserUnavailable,
    browser_user,
    launch,
    open_document,
    sandboxed,
    sealed_context,
)
from naas_abi.apps.nexus.slides.port import SealedBrowserPort

logger = logging.getLogger(__name__)

T = TypeVar("T")
WORKERS_ENV = "SLIDES_RENDER_WORKERS"
DEFAULT_WORKERS = 2
# How long a caller waits for one job, launch included.
DEFAULT_TIMEOUT = 60.0

_Job = tuple[Callable[[Any], Any], "Future[Any]"]


class ChromiumPool(SealedBrowserPort):
    def __init__(
        self, size: int = DEFAULT_WORKERS, *, timeout: float = DEFAULT_TIMEOUT
    ):
        self.size = max(1, int(size))
        self.timeout = timeout
        self._jobs: queue.Queue[_Job | None] = queue.Queue()
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        self._unavailable: BrowserUnavailable | None = None

    # -- lifecycle ------------------------------------------------------------------------

    @property
    def started(self) -> bool:
        return any(thread.is_alive() for thread in self._threads)

    def start(self, *, wait: bool = True) -> None:
        """Launch the workers' browsers. ``wait``: until each is up, and raise
        ``BrowserUnavailable`` when none could launch."""
        with self._lock:
            if self.started:
                return
            self._unavailable = None
            ready: list[Future[bool]] = []
            self._threads = []
            for index in range(self.size):
                launched: Future[bool] = Future()
                thread = threading.Thread(
                    target=self._work,
                    args=(launched,),
                    name=f"slides-chromium-{index}",
                    daemon=True,
                )
                thread.start()
                self._threads.append(thread)
                ready.append(launched)
        if not wait:
            return
        errors = []
        for launched in ready:
            try:
                launched.result(timeout=self.timeout)
            except BrowserUnavailable as error:
                errors.append(error)
        if len(errors) == len(ready):
            self._unavailable = errors[0]
            raise errors[0]
        user = browser_user()
        if not sandboxed():
            logger.warning(
                "Slides render check: Chromium runs without its sandbox (the process "
                "is root with no user %s to run it as, or SLIDES_CHROMIUM_SANDBOX=0); "
                "pages stay sealed",
                BROWSER_USER,
            )
        elif user is not None:
            # In its sandbox unless the launch logged otherwise (browser.launch).
            logger.info("Slides render check: Chromium runs as the user %s", user)

    def close(self) -> None:
        with self._lock:
            threads, self._threads = self._threads, []
            for _ in threads:
                self._jobs.put(None)
        for thread in threads:
            thread.join(timeout=10)

    def _work(self, launched: Future[bool]) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as error:
            launched.set_exception(
                BrowserUnavailable(f"playwright is not installed: {error}")
            )
            return
        try:
            playwright = sync_playwright().start()
        except Exception as error:  # noqa: BLE001 - reported to the caller
            launched.set_exception(BrowserUnavailable(str(error).splitlines()[0]))
            return
        browser = None
        try:
            try:
                browser = launch(playwright)
            except BrowserUnavailable as error:
                launched.set_exception(error)
                return
            launched.set_result(True)
            while True:
                job = self._jobs.get()
                if job is None:
                    return
                task, future = job
                if not future.set_running_or_notify_cancel():
                    continue
                try:
                    future.set_result(task(browser))
                except Exception as error:  # noqa: BLE001 - handed to the caller
                    if browser.is_connected():
                        future.set_exception(error)
                        continue
                    logger.warning("Slides render check: Chromium died, relaunching")
                    try:
                        browser = launch(playwright)
                        future.set_result(task(browser))
                    except Exception as again:  # noqa: BLE001
                        future.set_exception(again)
        finally:
            if browser is not None:
                try:
                    browser.close()
                except Exception:  # noqa: BLE001,S110 - closing a dead browser
                    pass
            playwright.stop()

    # -- jobs -----------------------------------------------------------------------------

    def _submit(self, task: Callable[[Any], T]) -> T:
        if not self.started:
            self.start()
        if self._unavailable is not None:
            raise self._unavailable
        future: Future[T] = Future()
        self._jobs.put((task, future))
        return future.result(timeout=self.timeout)

    def evaluate(self, html: str, script: str, arg: Any = None) -> Any:
        def task(browser: Any) -> Any:
            context = sealed_context(browser, document=html)
            try:
                return open_document(context).evaluate(script, arg)
            finally:
                context.close()

        return self._submit(task)

    def run(self, task: Callable[[Any], T]) -> T:
        def job(browser: Any) -> T:
            context = sealed_context(browser)
            try:
                return task(context.new_page())
            finally:
                context.close()

        return self._submit(job)


_DEFAULT: ChromiumPool | None = None
_DEFAULT_LOCK = threading.Lock()


def default_pool() -> ChromiumPool:
    """The process's pool (``SLIDES_RENDER_WORKERS`` browsers, 2 by default), started
    on its first job; the Nexus API warms it at start and closes it at shutdown."""
    global _DEFAULT
    with _DEFAULT_LOCK:
        if _DEFAULT is None:
            try:
                size = int(os.environ.get(WORKERS_ENV, "") or DEFAULT_WORKERS)
            except ValueError:
                size = DEFAULT_WORKERS
            _DEFAULT = ChromiumPool(size)
        return _DEFAULT
