"""The `Work` contract on its two bindings: the service in process, and its NATS client against a real
``nats-server`` (skipped without one; CI's NATS job fails the skip instead)."""

from collections.abc import Iterator

import pytest

from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.work.tests.nats_support import Served
from naas_abi_core.services.work.tests.work_contract import (  # noqa: F401 - a fixture
    WorkContract,
    served,
)
from naas_abi_core.services.work.WorkPorts import Work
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
