"""Session hooks for the work routes' tests."""

# ABI_REQUIRE_NATS_SERVER=1 (CI) fails the tests over nats-server instead of skipping them.
from naas_abi_core.engine.nats_test_server import (  # noqa: F401
    pytest_runtest_makereport,
)
