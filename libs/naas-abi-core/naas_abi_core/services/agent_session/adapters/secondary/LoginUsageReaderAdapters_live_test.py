"""The live check of own logins: a real subscription token, through the service
and the vendor's usage endpoint. On only with ``AGENT_LOGINS_LIVE_TEST=1``.

- ``CLAUDE_SUBSCRIPTION_TEST_TOKEN``: a ``claude setup-token`` token. It has the
  inference scope only: the login is stored ``ok`` with no usage reading.
- ``CLAUDE_SUBSCRIPTION_PROFILE_TEST_TOKEN`` (optional): a token with the
  ``user:profile`` scope. The login is stored with its five-hour and weekly
  windows, and a refresh reads them again.

Each case adds a login, reads its usage and removes it. The asserts are plain
booleans (pytest shows both sides of a comparison) and nothing prints a token
or a usage number.
"""

from __future__ import annotations

import os

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.LoginUsageReaderAdapters import (
    LoginUsageReaderAnthropicAdapter,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    ACKNOWLEDGEMENT_VERSION,
    CLAUDE_CODE_TOKEN,
    LoginNotFoundError,
    LoginState,
)
from naas_abi_core.services.agent_session.tests.login_support import login_world
from naas_abi_core.services.agent_session.tests.machine_support import as_user

pytestmark = pytest.mark.skipif(
    os.environ.get("AGENT_LOGINS_LIVE_TEST") != "1",
    reason="the live check of own logins: AGENT_LOGINS_LIVE_TEST=1 and a real token",
)


def _token(name: str) -> str:
    # A secret store can keep a trailing line break: the service refuses one,
    # as the web form trims a pasted token's edges before it sends it.
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.skip(f"{name} is not set")
    return value


def _add_read_remove(tmp_path, token_name: str, *, with_usage: bool) -> None:
    world = login_world(tmp_path, login_usage=LoginUsageReaderAnthropicAdapter())
    logins = world.service.logins
    with as_user(world.alice):
        login = logins.add_login(
            CLAUDE_CODE_TOKEN,
            "Live check",
            _token(token_name),
            acknowledged=ACKNOWLEDGEMENT_VERSION,
        )
        assert login.state == LoginState.OK, "the token was not stored as ok"
        assert login.usage_available is with_usage, (
            "usage availability is not as expected"
        )
        assert (login.reading is not None) is with_usage, (
            "the reading is not as expected"
        )
        if with_usage and login.reading is not None:
            names = {w.name for w in login.reading.windows}
            assert {"five_hour", "seven_day"} <= names, "a usage window is missing"
        world.clock.advance(61)
        refreshed = logins.refresh_usage(login.id)
        assert refreshed.state == LoginState.OK, "the refresh changed the state"
        assert (refreshed.reading is not None) is with_usage, (
            "the refresh lost the reading"
        )
        assert refreshed.usage_checked_at == world.clock.now(), (
            "no vendor call was made"
        )
        logins.remove_login(login.id)
        with pytest.raises(LoginNotFoundError):
            logins.get_login(login.id)
    assert world.service.logins.store.logins_of(world.alice.id) == [], "a login is left"


def test_a_setup_token_is_stored_with_no_usage_reading(tmp_path):
    _add_read_remove(tmp_path, "CLAUDE_SUBSCRIPTION_TEST_TOKEN", with_usage=False)


def test_a_token_with_the_profile_scope_shows_its_usage(tmp_path):
    _add_read_remove(
        tmp_path, "CLAUDE_SUBSCRIPTION_PROFILE_TEST_TOKEN", with_usage=True
    )
