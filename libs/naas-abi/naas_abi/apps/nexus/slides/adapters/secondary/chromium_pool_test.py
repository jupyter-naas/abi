"""The warm Chromium pool: jobs from many threads, a fresh sealed page each, and a
browser that dies is launched again. Skipped without Chromium, unless
SLIDES_REQUIRE_CHROMIUM is set (CI)."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from typing import Any

import pytest
from naas_abi.apps.nexus.slides.adapters.secondary.chromium_pool import ChromiumPool
from naas_abi.apps.nexus.slides.browser import BrowserUnavailable
from naas_abi.apps.nexus.slides.tests.render_support import chromium_pool

DOC = "<!DOCTYPE html><html><head><title>{}</title></head><body></body></html>"


@pytest.fixture
def pool() -> Iterator[Any]:
    yield from chromium_pool()


def test_jobs_from_many_threads_each_get_their_own_page(pool: ChromiumPool) -> None:
    results: dict[int, str] = {}

    def job(n: int) -> None:
        results[n] = pool.evaluate(DOC.format(n), "() => document.title")

    threads = [threading.Thread(target=job, args=(n,)) for n in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == {n: str(n) for n in range(6)}


def test_a_page_leaves_nothing_to_the_next(pool: ChromiumPool) -> None:
    pool.run(lambda page: page.evaluate("() => { window.y = 2; }"))
    assert pool.run(lambda page: page.evaluate("() => window.y === undefined"))


def test_a_browser_that_died_is_launched_again(pool: ChromiumPool) -> None:
    calls = []

    def crash_once(page: Any) -> str:
        calls.append(1)
        if len(calls) == 1:
            page.context.browser.close()
            raise RuntimeError("the browser died")
        return "alive"

    assert pool.run(crash_once) == "alive"
    assert pool.evaluate(DOC.format("after"), "() => document.title") == "after"


def test_without_chromium_every_job_raises(monkeypatch) -> None:
    monkeypatch.setenv("SLIDES_CHROMIUM", "/nonexistent/chromium")
    pool = ChromiumPool(size=1, timeout=30)
    try:
        with pytest.raises(BrowserUnavailable):
            pool.evaluate(DOC.format("x"), "() => 1")
        with pytest.raises(BrowserUnavailable):
            pool.run(lambda page: 1)
    finally:
        pool.close()
