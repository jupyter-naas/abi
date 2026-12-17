import json
import sys

import pytest
from naas_abi_core.engine.engine_configuration.EngineConfiguration_Dev import (
    DevModuleConfiguration,
)

from naas_abi_cli.cli.dev_modules import (
    load_dev_modules,
    module_command,
    module_environment,
    read_overlay,
)

KEY = "abi_sk_abcdefghijklmnop_c2VjcmV0"
OVERLAY = {
    "nats": {
        # The engine's login; a module logs in with its own key instead.
        "nats_url": "nats://engine:nats-engine-password@127.0.0.1:13042",
        "discovery": {"project": "zen"},
    }
}
MODULE = DevModuleConfiguration(
    name="probe-researcher",
    module="operations.projects.nats_probe",
    args=["researcher"],
    env={"NATS_PROBE_DISCOVERY_PROJECT": "${ABI_DISCOVERY_PROJECT}", "KEEP": "$$1"},
)


def test_a_module_gets_the_dev_broker_and_its_own_key_only(tmp_path):
    base = {
        "HOME": "/home/me",
        "NATS_ENGINE_PASSWORD": "engine-pw",
        "NATS_AUTH_CALLOUT_SEED": "SA-seed",
        "iam/signing-keys/20261015-0a1b2c3d": "private",
        "ABI_SERVICE_KEY": "abi_sk_someone-elses",
    }
    env = module_environment(MODULE, OVERLAY, tmp_path, base, service_key=KEY)

    assert env["HOME"] == "/home/me"
    assert env["ABI_NATS_URL"] == "nats://127.0.0.1:13042"
    assert env["ABI_SERVICE_KEY"] == KEY
    assert env["ABI_DISCOVERY_PROJECT"] == "zen"
    # No signing secret, broker login or other credential reaches it.
    for withheld in (
        "NATS_ENGINE_PASSWORD",
        "NATS_AUTH_CALLOUT_SEED",
        "NATS_JWT_SECRET",
    ):
        assert withheld not in env
    assert not any(key.startswith("iam/") for key in env)
    assert "OTEL_EXPORTER_OTLP_ENDPOINT" not in env


def test_a_module_runs_as_its_own_module_id():
    assert MODULE.identity == "probe-researcher"
    named = DevModuleConfiguration(name="people", module="m", module_id="acme.people")
    assert named.identity == "acme.people"


def test_module_env_names_the_dev_settings(tmp_path):
    env = module_environment(MODULE, OVERLAY, tmp_path, {}, service_key=KEY)

    assert env["NATS_PROBE_DISCOVERY_PROJECT"] == "zen"
    assert env["KEEP"] == "$1"


def test_tracing_and_the_src_layout_reach_the_module(tmp_path):
    (tmp_path / "src").mkdir()
    overlay = {
        **OVERLAY,
        "telemetry": {"enabled": True, "otlp_endpoint": "http://127.0.0.1:16000"},
    }

    env = module_environment(
        MODULE, overlay, tmp_path, {"PYTHONPATH": "/x"}, service_key=KEY
    )

    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://127.0.0.1:16000"
    assert env["PYTHONPATH"].split(":") == [str(tmp_path / "src"), "/x"]


def test_the_module_runs_under_the_supervisor():
    command = module_command(MODULE)

    assert command[:3] == [sys.executable, "-m", "naas_abi_cli.cli.dev_supervisor"]
    assert command[command.index("--restart") + 1] == "on-failure"
    assert command[command.index("--") + 1 :] == [
        sys.executable,
        "-m",
        "operations.projects.nats_probe",
        "researcher",
    ]


def test_the_overlay_is_json_after_its_comment(tmp_path):
    path = tmp_path / "dev.overlay.yaml"
    path.write_text("# generated\n" + json.dumps(OVERLAY))

    assert read_overlay(path) == OVERLAY


def test_only_enabled_modules_are_loaded(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ENV", raising=False)
    (tmp_path / "config.yaml").write_text(
        "dev:\n"
        "  modules:\n"
        "    - {name: first, module: a}\n"
        "    - {name: second, module: b, enabled: false}\n"
    )

    assert list(load_dev_modules()) == ["first"]


def test_no_config_means_no_modules(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ENV", raising=False)

    assert load_dev_modules() == {}


def test_an_invalid_dev_block_is_reported(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ENV", raising=False)
    (tmp_path / "config.yaml").write_text("dev:\n  modules: [{name: x}]\n")

    with pytest.raises(ValueError, match="module"):
        load_dev_modules()


# -- the built-in identity provider ---------------------------------------------


def test_the_builtin_idp_runs_unless_the_project_has_providers_of_its_own():
    from naas_abi_cli.cli.dev_modules import has_identity_providers, wants_builtin_idp

    assert (
        wants_builtin_idp(None)
        and wants_builtin_idp({})
        and wants_builtin_idp({"providers": []})
    )
    assert wants_builtin_idp(
        {"providers": [{"name": "builtin", "provisioning": "builtin"}]}
    )
    assert not wants_builtin_idp(
        {"providers": [{"name": "okta", "provisioning": "none"}]}
    )
    assert not wants_builtin_idp({"providers": [{"name": "okta"}]})
    assert has_identity_providers({"providers": [{"name": "okta"}]})
    assert not has_identity_providers({"providers": []}) and not has_identity_providers(
        None
    )


def test_the_idp_dev_module_is_added_unless_the_project_declares_it():
    from naas_abi_cli.cli.dev_modules import IDP_MODULE, with_builtin_idp

    added = with_builtin_idp({"probe": MODULE}, None)
    assert list(added) == ["probe", "idp"]
    assert (added["idp"].module, added["idp"].identity) == (IDP_MODULE, "idp")
    declared = DevModuleConfiguration(name="login", module=IDP_MODULE, module_id="idp")
    assert with_builtin_idp({"login": declared}, None) == {"login": declared}
    okta = {"providers": [{"name": "okta", "provisioning": "none"}]}
    assert with_builtin_idp({"probe": MODULE}, okta) == {"probe": MODULE}


def test_the_identity_block_and_the_idp_environment_agree():
    from naas_abi_cli.cli.dev_modules import builtin_identity, idp_environment

    origin = "http://localhost:9942"
    block = builtin_identity(f"{origin}/idp", "s3cret-s3cret-s3cret-s3cret")
    provider = block["providers"][0]
    assert block["default_provider"] == provider["name"] == "builtin"
    assert provider["provisioning"] == "builtin"
    env = idp_environment(origin, "s3cret-s3cret-s3cret-s3cret")
    assert env["ABI_IDP_ISSUER"] == provider["issuer"] == f"{origin}/idp"
    assert env["ABI_IDP_CLIENT_ID"] == provider["client_id"]
    assert env["ABI_IDP_CLIENT_SECRET"] == provider["client_secret"]
    assert env["ABI_IDP_REDIRECT_URIS"] == f"{origin}/api/auth/oidc/callback"
    assert env["ABI_IDP_SIGNUP"] == "1"
    web = idp_environment(
        origin, "s3cret-s3cret-s3cret-s3cret", web_origin="http://localhost:12042"
    )
    assert (
        web["ABI_IDP_POST_LOGOUT_REDIRECT_URIS"] == "http://localhost:12042/auth/login"
    )
    closed = idp_environment(origin, "s3cret-s3cret-s3cret-s3cret", signup=False)
    assert "ABI_IDP_SIGNUP" not in closed
    # The block validates as the engine's configuration.
    from naas_abi_core.engine.engine_configuration.EngineConfiguration_Identity import (
        IdentityConfiguration,
    )

    IdentityConfiguration.model_validate(block)


def test_the_idp_module_gets_its_configuration_and_other_modules_do_not(tmp_path):
    from naas_abi_cli.cli.dev_modules import idp_environment, implicit_idp_module

    env = module_environment(
        implicit_idp_module(),
        OVERLAY,
        tmp_path,
        {**idp_environment("http://localhost:9942", "x" * 32)},
        service_key=KEY,
    )
    assert env["ABI_IDP_ISSUER"] == "http://localhost:9942/idp"
    assert env["ABI_SERVICE_KEY"] == KEY
    plain = module_environment(MODULE, OVERLAY, tmp_path, {}, service_key=KEY)
    assert not any(key.startswith("ABI_IDP_") for key in plain)


@pytest.mark.parametrize(
    "bind,env,allowed",
    [
        ("127.0.0.1", {}, True),
        ("localhost", {}, True),
        ("::1", {}, True),
        ("0.0.0.0", {}, False),  # nosec B104 - a bind value under test, not a bind
        ("::", {}, False),
        ("192.168.1.20", {}, False),
        ("0.0.0.0", {"ABI_DEV_IDP_SIGNUP": "1"}, True),  # nosec B104 - a bind value under test, not a bind
        ("127.0.0.1", {"ABI_DEV_IDP_SIGNUP": "0"}, False),
    ],
)
def test_self_registration_needs_a_loopback_bind_unless_asked(bind, env, allowed):
    """A wider bind (the documented ABI_DEV_BIND_HOST=0.0.0.0) puts the sign-in
    page on the network: nobody there registers unless asked for (#904, Dn6)."""
    from naas_abi_cli.cli.dev_modules import idp_signup_allowed

    assert idp_signup_allowed(bind, env) is allowed
