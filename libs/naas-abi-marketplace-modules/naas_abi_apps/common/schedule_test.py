"""Configured cron expressions as NATS schedules take them."""

from __future__ import annotations

import pytest
from naas_abi_apps.common.schedule import nats_cron
from naas_abi_sdk.jobs import Cron


@pytest.mark.parametrize(
    ("configured", "nats"),
    [
        ("0 5 * * *", "0 0 5 * * *"),
        ("*/15 9-17 * * 1-5", "0 */15 9-17 * * 1-5"),
        ("@daily", "@daily"),
        # croniter puts the seconds last, NATS first
        ("0 * * * * 30", "30 0 * * * *"),
    ],
)
def test_a_configured_cron_becomes_a_nats_schedule(configured, nats):
    assert nats_cron(configured) == nats
    assert Cron(nats_cron(configured)).spec == nats


@pytest.mark.parametrize("bad", ["", "0 5 * *", "0 0 5 * * * *"])
def test_an_expression_of_another_length_is_refused(bad):
    with pytest.raises(ValueError, match="5 or 6 fields"):
        nats_cron(bad)
