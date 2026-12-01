"""The workspace feed: a page of the caller's runs, its cursor where the next one starts."""

from __future__ import annotations

import asyncio
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.orchestrations.service import (
    OrchestrationsService,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import JobRun, RunsPage, RunTrigger
from naas_abi.apps.nexus.apps.api.app.services.workflows.adapters.secondary.in_memory import (
    InMemoryRunOwners,
)


def _run(job: str, seq: int, started: str | None) -> JobRun:
    return JobRun(
        "acme.jobs",
        job,
        f"{job}:{seq}",
        "SUCCEEDED" if started else "QUEUED",
        trigger=RunTrigger("manual"),
        fired_at="2026-10-02T10:00:00+00:00",
        started_at=started,
    )


class _Pages:
    """The platform feed, one page per call."""

    def __init__(self, *pages: RunsPage) -> None:
        self.pages = list(pages)
        self.cursors: list[Any] = []

    async def runs(self, **filters: Any) -> RunsPage:
        self.cursors.append(filters["before"])
        self.filters = filters
        return self.pages.pop(0)


def test_a_page_cut_goes_on_from_the_last_run_that_started() -> None:
    mine = {"acme.jobs/nightly"}
    feed = _Pages(
        RunsPage(
            (
                _run("nightly", 3, "2026-10-02T12:00:00+00:00"),
                _run("other", 1, "2026-10-02T11:30:00+00:00"),
            ),
            "2026-10-02T11:30:00+00:00",
        ),
        RunsPage(
            (
                _run("nightly", 2, "2026-10-02T11:00:00+00:00"),
                _run("nightly", 9, None),
                _run("nightly", 8, None),
            ),
            "2026-10-02T11:00:00+00:00",
        ),
    )
    service = OrchestrationsService(feed, InMemoryRunOwners())

    page = asyncio.run(service.runs(mine, limit=3))

    assert [r.run_id for r in page.runs] == ["nightly:3", "nightly:2", "nightly:9"]
    # The last run kept has not started: the next page goes on from the last one that did.
    assert page.next == "2026-10-02T11:00:00+00:00"


def test_the_ticks_that_had_nothing_to_do_are_read_when_asked() -> None:
    feed = _Pages(RunsPage((_run("nightly", 1, "2026-10-02T12:00:00+00:00"),), None))
    service = OrchestrationsService(feed, InMemoryRunOwners())

    asyncio.run(service.runs({"acme.jobs/nightly"}, include_skipped=True))

    assert feed.filters["include_skipped"] is True
