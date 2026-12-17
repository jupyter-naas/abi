"""``Settings``: the retired Pages SSO secrets as the environment and ``.env`` give them."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.core.config import Settings, settings_environment
from naas_abi.apps.nexus.apps.api.app.services.apps.pages_sso import retired_secret_warning


@pytest.fixture
def no_portal_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """No ``PAGES_SSO_*`` in the environment, and a working directory of our own
    (``Settings`` reads ``.env`` there)."""
    for name in ("PAGES_SSO_SECRET", "PAGES_SSO_SECRETS", "PAGES_SSO_SIGNING_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.mark.parametrize(
    "raw",
    [
        "zq-bare-secret",
        '["zq-bare-secret"]',
        '{"acme.portal:site": "zq-app-secret"}',
    ],
)
def test_a_retired_secret_in_the_environment_or_dot_env_starts_and_signs_nothing(
    no_portal_env, monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    """Nexus starts whatever the retired value holds: ``Settings`` keeps no HMAC
    secret, and Pages SSO stays off until the ES256 key is set."""
    monkeypatch.setenv("PAGES_SSO_SECRETS", raw)
    (no_portal_env / ".env").write_text("PAGES_SSO_SECRET=zq-old-shared\n")
    settings = Settings()
    assert not hasattr(settings, "pages_sso_secrets")
    assert not hasattr(settings, "pages_sso_secret")
    assert settings.pages_sso_signing_key == ""


def test_a_retired_secret_kept_only_in_dot_env_is_said_at_start(no_portal_env) -> None:
    """``Settings`` read ``PAGES_SSO_SECRET`` and ``PAGES_SSO_SECRETS`` from ``.env``
    as well, and neither ``abi dev up`` nor the engine copies ``.env`` into the
    process environment."""
    assert retired_secret_warning(settings_environment()) is None
    (no_portal_env / ".env").write_text(
        "PAGES_SSO_SECRET=zq-old-shared\n"
        'PAGES_SSO_SECRETS=\'{"acme.portal:site": "zq-app-secret"}\'\n'
    )
    message = retired_secret_warning(settings_environment())
    assert message is not None
    assert "PAGES_SSO_SECRET and PAGES_SSO_SECRETS" in message
    assert "pages_sso_signing_key" in message
    assert "zq-old-shared" not in message and "zq-app-secret" not in message


def test_the_process_environment_wins_over_dot_env(
    no_portal_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    (no_portal_env / ".env").write_text("PAGES_SSO_SECRET=from-file\nOTHER=file\n")
    monkeypatch.setenv("OTHER", "process")
    seen = settings_environment()
    assert seen["PAGES_SSO_SECRET"] == "from-file"
    assert seen["OTHER"] == "process"
    assert settings_environment({"OTHER": "given"})["OTHER"] == "given"
