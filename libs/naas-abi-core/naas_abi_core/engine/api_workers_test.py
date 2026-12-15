"""The API's worker count (#1797): ``ABI_API_WORKERS`` over ``api.workers``, 1 by
default, several only with the engine apart."""

import pytest
from naas_abi_core.engine.api_workers import (
    API_WORKERS_ENV,
    PER_WORKER_MAX_OVERFLOW,
    PER_WORKER_POOL_SIZE,
    ApiWorkersError,
    api_workers_of,
    check_api_workers,
    current_api_workers,
    per_process_pool,
    publish_api_workers,
)
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    ApiConfiguration,
    EngineConfiguration,
)
from pydantic import ValidationError


class TestWorkerCount:
    def test_one_worker_by_default(self):
        assert ApiConfiguration().workers == 1
        assert api_workers_of(ApiConfiguration(), {}) == 1

    def test_the_configuration_gives_the_count(self):
        assert api_workers_of(ApiConfiguration(workers=3), {}) == 3

    def test_the_environment_wins_over_the_configuration(self):
        assert api_workers_of(ApiConfiguration(workers=3), {API_WORKERS_ENV: "2"}) == 2

    def test_an_empty_variable_leaves_the_configuration(self):
        assert api_workers_of(ApiConfiguration(workers=3), {API_WORKERS_ENV: " "}) == 3

    @pytest.mark.parametrize("value", ["0", "-1", "four", "1.5"])
    def test_a_bad_count_is_refused(self, value):
        with pytest.raises(ApiWorkersError, match=API_WORKERS_ENV):
            api_workers_of(ApiConfiguration(), {API_WORKERS_ENV: value})

    def test_the_configuration_refuses_zero(self):
        with pytest.raises(ValidationError):
            ApiConfiguration(workers=0)

    def test_read_from_yaml(self):
        configuration = EngineConfiguration.from_yaml_content(
            "api: {workers: 4}\n"
            "global_config: {ai_mode: local}\n"
            "modules: []\n"
            "services: {secret: {secret_adapters: []}}\n"
        )
        assert configuration.api.workers == 4

    def test_a_worker_reads_what_its_parent_published(self):
        environ: dict[str, str] = {}
        assert current_api_workers(environ) == 1
        publish_api_workers(4, environ)
        assert environ == {API_WORKERS_ENV: "4"}
        assert current_api_workers(environ) == 4

    def test_a_worker_reads_a_bad_value_as_one(self):
        assert current_api_workers({API_WORKERS_ENV: "many"}) == 1

    def test_the_engine_process_is_one_process_whatever_the_api_count(self):
        # One .env for both services: the engine's pools keep their size.
        environ = {API_WORKERS_ENV: "4", "ABI_PROCESS_MODE": "engine"}
        assert current_api_workers(environ) == 1
        assert current_api_workers({**environ, "ABI_PROCESS_MODE": "api"}) == 4


class TestWorkersAndModes:
    @pytest.mark.parametrize("mode", ["all", "api", "engine"])
    def test_one_worker_runs_in_every_mode(self, mode):
        check_api_workers(1, mode=mode, reload=False)

    def test_several_workers_run_with_the_engine_apart(self):
        check_api_workers(4, mode="api", reload=False)

    def test_several_workers_are_refused_with_the_engine_in_process(self):
        with pytest.raises(ApiWorkersError) as refused:
            check_api_workers(2, mode="all", reload=False)
        message = str(refused.value)
        # It says what to run instead.
        assert "ABI_PROCESS_MODE=api" in message
        assert "python -m naas_abi_core.apps.engine" in message

    def test_several_workers_are_refused_with_reload(self):
        with pytest.raises(ApiWorkersError, match="reload"):
            check_api_workers(2, mode="api", reload=True)


class TestPerProcessPool:
    def test_one_worker_keeps_the_pool(self):
        assert per_process_pool(
            10, 20, size_set=False, overflow_set=False, workers=1
        ) == (10, 20)

    def test_several_workers_size_an_unset_pool_per_worker(self):
        assert per_process_pool(
            10, 20, size_set=False, overflow_set=False, workers=4
        ) == (PER_WORKER_POOL_SIZE, PER_WORKER_MAX_OVERFLOW)
        assert (PER_WORKER_POOL_SIZE, PER_WORKER_MAX_OVERFLOW) == (5, 5)

    def test_what_is_set_explicitly_is_kept(self):
        assert per_process_pool(12, 0, size_set=True, overflow_set=True, workers=4) == (
            12,
            0,
        )
        assert per_process_pool(
            12, 20, size_set=True, overflow_set=False, workers=4
        ) == (12, 5)

    def test_a_smaller_default_is_never_raised(self):
        assert per_process_pool(
            3, 2, size_set=False, overflow_set=False, workers=4
        ) == (3, 2)
