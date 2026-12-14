import pytest
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    ApiConfiguration,
)
from naas_abi_core.engine.process_mode import (
    ENGINE_ROLE_ENV,
    PROCESS_MODE_ENV,
    ProcessModeError,
    apply_process_mode,
    current_process_mode,
    process_mode_of,
)


def test_the_default_is_one_process_for_everything():
    assert process_mode_of(ApiConfiguration(), {}) == "all"


def test_the_configuration_chooses_the_mode():
    assert process_mode_of(ApiConfiguration(process_mode="api"), {}) == "api"


def test_the_environment_wins_over_the_configuration():
    configured = ApiConfiguration(process_mode="api")
    assert process_mode_of(configured, {PROCESS_MODE_ENV: " Engine "}) == "engine"


def test_an_unknown_mode_is_refused_with_the_values_it_takes():
    with pytest.raises(ProcessModeError, match="all, engine, api"):
        process_mode_of(ApiConfiguration(), {PROCESS_MODE_ENV: "worker"})


def test_one_process_for_everything_changes_nothing():
    environ: dict[str, str] = {}
    apply_process_mode("all", nats_configured=False, environ=environ)
    assert environ == {}
    assert current_process_mode(environ) == "all"


def test_the_api_alone_is_an_engine_of_role_api():
    environ: dict[str, str] = {}
    apply_process_mode("api", nats_configured=True, environ=environ)
    assert environ == {ENGINE_ROLE_ENV: "api", PROCESS_MODE_ENV: "api"}
    assert current_process_mode(environ) == "api"


@pytest.mark.parametrize("mode", ["api", "engine"])
def test_a_split_process_needs_nats(mode):
    with pytest.raises(ProcessModeError, match="nats"):
        apply_process_mode(mode, nats_configured=False, environ={})


def test_the_api_alone_refuses_another_engine_role():
    with pytest.raises(ProcessModeError, match="ABI_ENGINE_ROLE=serve"):
        apply_process_mode(
            "api", nats_configured=True, environ={ENGINE_ROLE_ENV: "serve"}
        )


@pytest.mark.parametrize("role", ["client", "api", "auto"])
def test_the_engine_alone_serves(role):
    with pytest.raises(ProcessModeError, match="serves"):
        apply_process_mode(
            "engine", nats_configured=True, environ={ENGINE_ROLE_ENV: role}
        )


def test_the_engine_alone_keeps_a_serving_role():
    environ = {ENGINE_ROLE_ENV: "serve"}
    apply_process_mode("engine", nats_configured=True, environ=environ)
    assert environ == {ENGINE_ROLE_ENV: "serve", PROCESS_MODE_ENV: "engine"}


def test_the_engine_alone_refuses_a_configured_client_role():
    with pytest.raises(ProcessModeError, match="'client'"):
        apply_process_mode(
            "engine", nats_configured=True, environ={}, configured_role="client"
        )
