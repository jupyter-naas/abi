from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.schedules.adapters.contracts.cron_contract import (
    CronRulesContract,
)
from naas_abi_core.services.work.schedules.adapters.secondary.native_cron import (
    NativeCron,
    parse,
)
from naas_abi_core.services.work.schedules.domain.models import InvalidSchedule


class TestNativeCron(CronRulesContract):
    @pytest.fixture
    def cron(self):
        return NativeCron()


def test_an_expression_is_read_once():
    parse.cache_clear()

    parse("0 8 * * 1")
    parse("0 8 * * 1")

    assert parse.cache_info().hits == 1


def test_a_very_long_expression_is_refused_before_it_is_read():
    with pytest.raises(InvalidSchedule, match="at most 200"):
        NativeCron().check("1," * 200 + "1 * * * *", "UTC")


def test_a_latest_search_that_goes_back_a_long_way_finds_a_rare_due_time():
    cron = NativeCron()
    after, until = datetime(2020, 1, 1, tzinfo=UTC), datetime(2026, 10, 18, tzinfo=UTC)

    assert cron.latest("0 0 29 2 *", "UTC", after, until) == datetime(
        2024, 2, 29, tzinfo=UTC
    )
