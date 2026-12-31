"""The `Work` contract, and the `WorkCoordinators` one, on their two bindings: the service in process, and its NATS
client against a real ``nats-server`` (skipped without one; CI's NATS job fails the skip instead)."""

import asyncio
import dataclasses
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.work.tests.nats_support import Served
from naas_abi_core.services.work.tests.work_contract import (  # noqa: F401 - a fixture
    WS,
    WorkContract,
    served,
)
from naas_abi_core.services.work.tests.work_coordinators_contract import (  # noqa: F401 - a fixture
    WorkCoordinatorsContract,
    coordinated,
)
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewTask,
    Work,
    WorkCoordinators,
)
from naas_abi_core.services.work.WorkService import WorkService


class TestWorkInProcess(WorkContract):
    @pytest.fixture
    def work(self, service: WorkService) -> Work:
        return service


class TestWorkOverNATS(WorkContract):
    @pytest.fixture
    def work(self, service: WorkService) -> Iterator[Work]:
        with nats_server() as url:
            remote = Served(service, url)
            try:
                yield remote.client("api")
            finally:
                remote.stop()


class TestWorkCoordinatorsInProcess(WorkCoordinatorsContract):
    @pytest.fixture
    def work(self, service: WorkService) -> WorkCoordinators:
        return service


class TestWorkCoordinatorsOverNATS(WorkCoordinatorsContract):
    @pytest.fixture
    def work(self, service: WorkService) -> Iterator[WorkCoordinators]:
        with nats_server() as url:
            remote = Served(service, url)
            try:
                yield remote.client("api")
            finally:
                remote.stop()


def test_a_page_read_during_a_change_shows_the_task_after_it(served):  # noqa: F811
    """The page waits for the change in progress: none of its parts may keep the task of before that change."""
    with as_service_account("engine"):
        project = served.create_project(WS, NewProject("web"))
        task = served.create_task(project.id, NewTask("One"))
        holding, go = threading.Event(), threading.Event()

        async def change(work):
            board = work.board
            async with board._lock:  # as a move, a split or a rename does
                holding.set()
                await asyncio.to_thread(go.wait, 20.0)
                stored = await board._tasks.get(task.id)
                await board._tasks.save_many([dataclasses.replace(stored, title="Two")])

        def page():
            with as_service_account("engine"):
                return served.get_task(task.id)

        with ThreadPoolExecutor(2) as pool:
            changing = pool.submit(served._in, WS, change)
            assert holding.wait(20.0)
            reading = pool.submit(page)
            with pytest.raises(TimeoutError):
                reading.result(0.5)  # it waits for the change
            go.set()
            changing.result(20.0)
            assert reading.result(20.0).task.title == "Two"
