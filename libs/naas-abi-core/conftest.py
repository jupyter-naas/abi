"""Session hooks for every naas-abi-core test."""

from collections.abc import Iterator

import pytest

# ABI_REQUIRE_NATS_SERVER=1 (CI) fails broker tests instead of skipping them.
from naas_abi_core.engine.nats_test_server import (  # noqa: F401
    pytest_runtest_makereport,
)


@pytest.fixture(autouse=True)
def _platform_project() -> Iterator[None]:
    """``modules.platform_project`` is process-wide and an engine load sets it:
    every test starts from, and leaves, the default."""
    from naas_abi_core.services.iam import modules

    modules.set_platform_project("default")
    yield
    modules.set_platform_project("default")
