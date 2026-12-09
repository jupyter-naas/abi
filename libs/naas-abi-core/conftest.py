"""Session hooks for every naas-abi-core test."""

import pytest

# ABI_REQUIRE_NATS_SERVER=1 (CI) fails broker tests instead of skipping them.
from naas_abi_core.engine.nats_test_server import (  # noqa: F401
    pytest_runtest_makereport,
)
from naas_abi_core.services.iam import action_log


@pytest.fixture(autouse=True)
def _no_action_log_between_tests():
    """An engine a test starts turns IAM's action log on for the process: it
    stops with the test, so no other test's calls reach that engine's events."""
    yield
    action_log.close(timeout=0)
