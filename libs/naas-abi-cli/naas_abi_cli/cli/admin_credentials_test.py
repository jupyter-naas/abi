from __future__ import annotations

import re
from pathlib import Path

import pytest

from naas_abi_cli.cli.admin_credentials import (
    ADMIN_EMAIL,
    ensure_idp_service_key,
)


def _env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key] = value
    return values


def test_the_seeded_admin_has_no_password() -> None:
    """Nexus has no login of its own: the admin signs in at the identity provider
    with a code mailed to its address, so no password is ever generated."""
    from naas_abi_cli.cli import admin_credentials

    assert ADMIN_EMAIL == "admin@example.com"
    for name in (
        "ensure_admin_credentials",
        "generate_admin_password",
        "ADMIN_PASSWORD_KEY",
        "ADMIN_EMAIL_KEY",
    ):
        assert not hasattr(admin_credentials, name)


# The retired shared deployment key, spelled in two parts so that
# `git grep -i` for its name finds only the decision text (libs/naas-abi-cli/AGENTS.md).
RETIRED_KEY = "ABI_API" + "_KEY"


def test_the_cli_generates_no_shared_deployment_key() -> None:
    """Each caller brings its own credential (#1354): the CLI makes no shared key."""
    from naas_abi_cli.cli import admin_credentials

    for name in ("API_KEY", "ensure_api_key", "_is_replaced_api_key"):
        assert not hasattr(admin_credentials, name)
    # The data services and the legacy RabbitMQ bus still refuse old defaults.
    assert admin_credentials._is_shipped_default("abi")


def test_an_existing_line_of_the_retired_key_is_kept(tmp_path: Path) -> None:
    """The CLI does not delete a person's line: the other secrets are added
    around it, and its value stays as it was."""
    from naas_abi_cli.cli.admin_credentials import (
        ensure_data_service_secrets,
        ensure_idp_client_secret,
        ensure_nats_callout_seed,
        ensure_nats_passwords,
        ensure_rabbitmq_credentials,
    )

    env = tmp_path / ".env"
    env.write_text(f"{RETIRED_KEY}=abi\n", encoding="utf-8")

    ensure_nats_passwords(env)
    ensure_nats_callout_seed(env)
    ensure_idp_client_secret(env)
    ensure_idp_service_key(env)
    ensure_data_service_secrets(env)
    ensure_rabbitmq_credentials(env)

    assert _env(env)[RETIRED_KEY] == "abi"
    assert env.read_text(encoding="utf-8").count(f"{RETIRED_KEY}=") == 1


def test_the_callout_seed_is_generated_once_with_its_issuer(tmp_path):
    from naas_abi_cli.cli.admin_credentials import (
        ensure_nats_callout_seed,
        nats_callout_issuer,
    )

    env = tmp_path / ".env"
    env.write_text("OTHER=1\n")

    first = ensure_nats_callout_seed(env)
    second = ensure_nats_callout_seed(env)

    assert first == second and first.startswith("SA")
    issuer = nats_callout_issuer(first)
    assert issuer.startswith("A") and len(issuer) == 56
    text = env.read_text()
    assert f"NATS_AUTH_CALLOUT_SEED={first}" in text
    assert f"NATS_AUTH_CALLOUT_ISSUER={issuer}" in text
    assert "OTHER=1" in text


def test_a_seed_that_is_not_an_account_seed_is_replaced(tmp_path):
    from naas_abi_cli.cli.admin_credentials import ensure_nats_callout_seed

    env = tmp_path / ".env"
    env.write_text("NATS_AUTH_CALLOUT_SEED=not-a-seed\n")

    assert ensure_nats_callout_seed(env).startswith("SA")
    assert env.read_text().count("NATS_AUTH_CALLOUT_SEED=") == 1


def test_ensure_nats_passwords_generates_each_broker_user_once(tmp_path):
    from naas_abi_cli.cli.admin_credentials import ensure_nats_passwords

    env = tmp_path / ".env"
    env.write_text("OTHER=1\n")

    first = ensure_nats_passwords(env)
    second = ensure_nats_passwords(env)

    assert first == second
    assert set(first) == {
        "NATS_ENGINE_PASSWORD",
        "NATS_AUTH_PASSWORD",
        "NATS_SYSTEM_PASSWORD",
    }
    assert len(set(first.values())) == 3
    for key, password in first.items():
        assert f"{key}={password}" in env.read_text()
        # nats.conf reads it as a config value ($VAR): it must start with a
        # letter, and nats://user:password@host must not need escaping.
        assert password[0].isalpha() and len(password) >= 32
        assert re.fullmatch(r"[A-Za-z0-9_-]+", password)
    assert "OTHER=1" in env.read_text()


@pytest.mark.parametrize("value", ["", "short"])
def test_ensure_nats_passwords_replaces_an_empty_or_short_password(tmp_path, value):
    """An empty password lets anyone in as that broker user."""
    from naas_abi_cli.cli.admin_credentials import ensure_nats_passwords

    env = tmp_path / ".env"
    env.write_text(f"NATS_ENGINE_PASSWORD={value}\nNATS_AUTH_PASSWORD={'m' * 40}\n")

    passwords = ensure_nats_passwords(env)

    assert len(passwords["NATS_ENGINE_PASSWORD"]) >= 32
    assert passwords["NATS_AUTH_PASSWORD"] == "m" * 40
    assert env.read_text().count("NATS_ENGINE_PASSWORD=") == 1


@pytest.mark.parametrize(
    "url", ["nats://127.0.0.1:13042", "nats://abi:old-password@127.0.0.1:13042"]
)
def test_nats_login_puts_the_user_and_password_in_the_url(url):
    from naas_abi_cli.cli.admin_credentials import nats_login

    assert (
        nats_login(url, "module", "nats-pw_1")
        == "nats://module:nats-pw_1@127.0.0.1:13042"
    )


def test_rabbitmq_credentials_are_generated_once(tmp_path):
    from naas_abi_cli.cli.admin_credentials import ensure_rabbitmq_credentials

    env = tmp_path / ".env"
    env.write_text("RABBITMQ_PASSWORD=abi\n")

    user, password = ensure_rabbitmq_credentials(env)

    assert user == "abi" and password != "abi" and len(password) >= 24
    assert ensure_rabbitmq_credentials(env) == (user, password)
    assert _env(env)["RABBITMQ_PASSWORD"] == password


@pytest.mark.parametrize(
    "email, placeholder",
    [
        ("admin@example.com", True),
        ("admin@mail.example.com", True),
        ("admin@a.b.example.org", True),
        ("admin@example.net", True),
        ("dev@abi.test", True),
        ("dev@host.invalid", True),
        ("root@localhost", True),
        ("ops@acme.dev", False),
        ("ops@notexample.com", False),
        ("ops@example.com.au", False),
    ],
)
def test_placeholder_address_keeps_reserved_names_and_their_subdomains(
    email: str, placeholder: bool
) -> None:
    from naas_abi_cli.cli.admin_credentials import is_placeholder_address

    assert is_placeholder_address(email) is placeholder


def test_the_idp_service_key_is_generated_once(tmp_path: Path) -> None:
    from naas_abi_core.services.iam import keys

    env = tmp_path / ".env"
    env.write_text("OTHER=kept\n")

    first = ensure_idp_service_key(env)

    assert keys.parse(first).kind == "service"
    assert ensure_idp_service_key(env) == first
    assert _env(env) == {"OTHER": "kept", "IDP_SERVICE_KEY": first}
    assert env.stat().st_mode & 0o777 == 0o600


def test_an_idp_key_made_by_hand_is_kept(tmp_path: Path) -> None:
    from naas_abi_core.services.iam import keys

    by_hand = keys.generate_key("service").value
    env = tmp_path / ".env"
    env.write_text(f"IDP_SERVICE_KEY={by_hand}\n")

    assert ensure_idp_service_key(env) == by_hand


@pytest.mark.parametrize("value", ["", "not-a-key", "abi_pk_x"])
def test_a_value_that_is_not_a_service_key_is_replaced(tmp_path, value) -> None:
    env = tmp_path / ".env"
    env.write_text(f"IDP_SERVICE_KEY={value}\n")

    assert ensure_idp_service_key(env).startswith("abi_sk_")
