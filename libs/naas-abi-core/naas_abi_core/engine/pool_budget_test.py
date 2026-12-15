"""The PostgreSQL pools of a deployment, summed per process, against a budget (#1797)."""

import logging

import pytest
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    EngineConfiguration,
)
from naas_abi_core.engine.engine_configuration.EngineConfiguration_IAMService import (
    IAMStoreConfiguration,
)
from naas_abi_core.engine.pool_budget import (
    MAX_CONNECTIONS_ENV,
    PoolShare,
    kernel_pool_shares,
    max_connections_budget,
    report_pool_budget,
)


def _services(block: str):
    return EngineConfiguration.from_yaml_content(f"""
api: {{}}
global_config:
  ai_mode: local
modules: []
services:
  secret:
    secret_adapters: []
{block}
""").services


POSTGRES = """
  iam:
    store:
      adapter: postgres
      dsn: postgresql://u:p@db/iam
  document:
    document_adapter:
      adapter: postgresql
      config:
        dsn: postgresql://u:p@db/docs
        pool_max_size: 8
  event:
    event_adapter:
      adapter: postgresql
      config:
        dsn: postgresql://u:p@db/events
"""


class TestPoolShare:
    def test_a_pool_opens_size_plus_overflow_per_process(self):
        share = PoolShare("nexus", 5, 5, 4)
        assert share.per_process == 10
        assert share.connections == 40
        assert share.describe() == "nexus (5+5) x 4 = 40"


class TestIAMStorePool:
    def test_one_process_keeps_the_pool_of_before(self):
        # pool_size 5, and SQLAlchemy's overflow of 10.
        assert IAMStoreConfiguration().pool_limits(1) == (5, 10)

    def test_each_of_several_workers_takes_a_smaller_overflow(self):
        assert IAMStoreConfiguration().pool_limits(4) == (5, 5)

    def test_what_is_configured_is_kept(self):
        store = IAMStoreConfiguration(pool_size=8, max_overflow=2)
        assert store.pool_limits(1) == (8, 2)
        assert store.pool_limits(4) == (8, 2)

    def test_the_overflow_reaches_the_engine(self, monkeypatch):
        seen: dict = {}

        class Store:
            def __init__(self, dsn, schema, **options):
                seen.update(options)

        import naas_abi_core.services.iam.adapters.secondary.IAMStorePostgreSQL as module

        monkeypatch.setattr(module, "IAMStorePostgreSQL", Store)
        monkeypatch.setenv("ABI_API_WORKERS", "3")
        IAMStoreConfiguration(adapter="postgres", dsn="postgresql://x/y").load()
        assert (seen["pool_size"], seen["max_overflow"]) == (5, 5)

        monkeypatch.delenv("ABI_API_WORKERS")
        IAMStoreConfiguration(adapter="postgres", dsn="postgresql://x/y").load()
        assert (seen["pool_size"], seen["max_overflow"]) == (5, 10)


class TestIAMStorePoolFromTheEnvironment:
    def test_the_environment_wins_and_counts_as_set(self):
        store = IAMStoreConfiguration(pool_size=8, max_overflow=2)
        environ = {"ABI_IAM_POOL_SIZE": "3", "ABI_IAM_MAX_OVERFLOW": "0"}
        assert store.pool_limits(1, environ) == (3, 0)
        # Set explicitly: kept for each of several workers.
        assert IAMStoreConfiguration().pool_limits(4, environ) == (3, 0)

    def test_empty_or_missing_values_are_not_set(self):
        environ = {"ABI_IAM_POOL_SIZE": "", "ABI_IAM_MAX_OVERFLOW": " "}
        assert IAMStoreConfiguration().pool_limits(1, environ) == (5, 10)
        assert IAMStoreConfiguration().pool_limits(4, {}) == (5, 5)

    def test_only_one_of_the_two(self):
        assert IAMStoreConfiguration().pool_limits(
            4, {"ABI_IAM_MAX_OVERFLOW": "1"}
        ) == (5, 1)

    def test_without_environ_the_configuration_alone_counts(self):
        assert IAMStoreConfiguration(max_overflow=2).pool_limits(1) == (5, 2)

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("ABI_IAM_POOL_SIZE", "0"),
            ("ABI_IAM_POOL_SIZE", "51"),
            ("ABI_IAM_POOL_SIZE", "five"),
            ("ABI_IAM_MAX_OVERFLOW", "-1"),
            ("ABI_IAM_MAX_OVERFLOW", "101"),
        ],
    )
    def test_a_bad_value_is_refused_and_named(self, name, value):
        with pytest.raises(ValueError, match=name):
            IAMStoreConfiguration().pool_limits(1, {name: value})

    def test_the_store_is_built_with_the_environment(self, monkeypatch):
        seen: dict = {}

        class Store:
            def __init__(self, dsn, schema, **options):
                seen.update(options)

        import naas_abi_core.services.iam.adapters.secondary.IAMStorePostgreSQL as module

        monkeypatch.setattr(module, "IAMStorePostgreSQL", Store)
        monkeypatch.setenv("ABI_API_WORKERS", "4")
        monkeypatch.setenv("ABI_IAM_MAX_OVERFLOW", "0")
        IAMStoreConfiguration(adapter="postgres", dsn="postgresql://x/y").load()
        assert (seen["pool_size"], seen["max_overflow"]) == (5, 0)


class TestKernelShares:
    def test_sqlite_stores_open_no_postgres_pool(self):
        assert kernel_pool_shares(_services(""), mode="all", workers=1) == []

    def test_one_process_counts_each_pool_once(self):
        shares = kernel_pool_shares(_services(POSTGRES), mode="all", workers=1)
        assert shares == [
            PoolShare("IAM store", 5, 10, 1),
            PoolShare("document store", 8, 0, 1),
            PoolShare("event store", 10, 0, 1),
        ]

    def test_api_workers_each_hold_iam_and_the_engine_the_stores(self):
        shares = kernel_pool_shares(_services(POSTGRES), mode="api", workers=4)
        assert shares == [
            PoolShare("IAM store (API workers)", 5, 5, 4),
            PoolShare("IAM store (engine)", 5, 10, 1),
            PoolShare("document store", 8, 0, 1),
            PoolShare("event store", 10, 0, 1),
        ]
        assert sum(share.connections for share in shares) == 40 + 15 + 8 + 10

    def test_the_api_environment_sizes_the_workers_not_the_engine(self):
        environ = {"ABI_IAM_MAX_OVERFLOW": "0"}
        shares = kernel_pool_shares(
            _services(POSTGRES), mode="api", workers=4, environ=environ
        )
        assert shares[:2] == [
            PoolShare("IAM store (API workers)", 5, 0, 4),
            PoolShare("IAM store (engine)", 5, 10, 1),
        ]


class TestBudget:
    def test_no_budget_unless_set(self):
        assert max_connections_budget({}) is None

    def test_the_budget_is_read(self):
        assert max_connections_budget({MAX_CONNECTIONS_ENV: "100"}) == 100

    @pytest.mark.parametrize("value", ["0", "lots", "-5"])
    def test_a_bad_budget_is_ignored_with_a_warning(self, value, caplog):
        with caplog.at_level(logging.WARNING):
            assert max_connections_budget({MAX_CONNECTIONS_ENV: value}) is None
        assert MAX_CONNECTIONS_ENV in caplog.text

    def test_the_total_is_logged(self, caplog):
        with caplog.at_level(logging.INFO):
            total = report_pool_budget(
                [PoolShare("nexus", 5, 5, 4), PoolShare("IAM store", 5, 10, 1)], None
            )
        assert total == 55
        assert "at most 55 connections" in caplog.text
        assert "nexus (5+5) x 4 = 40" in caplog.text
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    def test_within_the_budget_nothing_is_warned(self, caplog):
        with caplog.at_level(logging.INFO):
            report_pool_budget([PoolShare("nexus", 5, 5, 4)], 40)
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    def test_above_the_budget_it_warns(self, caplog):
        with caplog.at_level(logging.INFO):
            total = report_pool_budget(
                [PoolShare("nexus", 10, 20, 4), PoolShare("IAM store", 5, 10, 5)], 100
            )
        assert total == 195
        (warning,) = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert "195" in warning.getMessage()
        assert f"{MAX_CONNECTIONS_ENV}=100" in warning.getMessage()
