"""Who may act on a login, in process and over NATS alike: a login is personal.
Its owner acts on it with no policy of their own (``builtin.self``); another
user, the platform admin, and a service account granted every
``agent_session`` action get not found; a Deny on the owner wins. No answer
holds the token, and no subject adds a login or replaces its token. Needs
``nats-server`` on ``PATH`` for the NATS cases."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest

from naas_abi_core.engine.call_context import CallContext, Principal, use_call_context
from naas_abi_core.services.agent_session.LoginPorts import (
    CLAUDE_CODE_TOKEN,
    ORGANISATION,
    InvalidLoginError,
    Login,
    LoginNotFoundError,
)
from naas_abi_core.services.agent_session.tests.login_support import (
    fake_token,
    login_world,
)
from naas_abi_core.services.agent_session.tests.machine_support import for_user
from naas_abi_core.services.agent_session.tests.nats_support import Served
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.iam.tests.iam_harness import statement


@pytest.fixture(scope="module")
def nats_url() -> Iterator[str]:
    with nats_server() as url:
        yield url


@pytest.fixture(params=["in_process", "nats"])
def setting(request, tmp_path) -> Iterator[tuple[Any, Callable[..., Any]]]:
    """The world, and ``port(identity)``: the ``logins`` port a caller uses,
    the service's own, or a NATS client with ``identity``'s token (``api``
    acts for the call's user)."""
    world = login_world(tmp_path)
    if request.param == "in_process":
        yield world, lambda identity="api": world.service.logins
        return
    served = Served(world.service, request.getfixturevalue("nats_url"))
    try:
        yield world, lambda identity="api": served.client(identity).logins
    finally:
        served.stop()


def as_account(name: str) -> CallContext:
    return CallContext(principal=Principal(id=name, kind="service_account", name=name))


def _all_reads_and_writes(logins: Any, login_id: str) -> list[Callable[[], Any]]:
    return [
        lambda: logins.get_login(login_id),
        lambda: logins.rename_login(login_id, "Renamed"),
        lambda: logins.refresh_usage(login_id),
        lambda: logins.remove_login(login_id),
    ]


def test_the_owner_acts_with_no_policy_of_their_own(setting):
    world, port = setting
    login = world.add(world.alice, "Work")
    logins = port()
    with use_call_context(for_user(world.alice)):
        listed = logins.list_logins()
        assert [x.id for x in listed.logins] == [login.id]
        assert listed.orders[CLAUDE_CODE_TOKEN] == (login.id,)
        assert logins.get_login(login.id).name == "Work"
        assert logins.rename_login(login.id, "Home").name == "Home"
        assert logins.refresh_usage(login.id).id == login.id
        order = logins.set_order(CLAUDE_CODE_TOKEN, [ORGANISATION, login.id])
        assert tuple(order.entries) == (ORGANISATION, login.id)
        logins.remove_login(login.id)
        assert logins.list_logins().logins == []


@pytest.mark.parametrize("who", ["bob", "admin", "granted_account"])
def test_anyone_else_gets_not_found(setting, who):
    world, port = setting
    login = world.add(world.alice)
    if who == "granted_account":
        account = world.h.service_account("helper")
        world.h.grant(account.id, statement("Allow", ["agent_session:*"], ["*"]))
        context = as_account("helper")
        logins = port("helper")  # over NATS, with its own token
    else:
        context = for_user(world.bob if who == "bob" else world.admin)
        logins = port()
    with use_call_context(context):
        if who != "granted_account":
            assert logins.list_logins().logins == []
        for call in _all_reads_and_writes(logins, login.id):
            with pytest.raises(LoginNotFoundError):
                call()
        if who != "granted_account":
            with pytest.raises(InvalidLoginError):
                logins.set_order(CLAUDE_CODE_TOKEN, [login.id])
    assert world.token_of(world.alice, login.id).reveal() == fake_token()


def test_a_deny_on_the_owner_wins(setting):
    world, port = setting
    login = world.add(world.alice)
    world.h.grant(
        world.alice.id,
        statement("Deny", ["agent_session:GetLogin"], ["abi:agent_session:login/*"]),
    )
    with (
        use_call_context(for_user(world.alice)),
        pytest.raises((PermissionDeniedError, LoginNotFoundError)),
    ):
        port().get_login(login.id)


def test_no_answer_holds_the_token(setting):
    world, port = setting
    login = world.add(world.alice)
    logins = port()
    with use_call_context(for_user(world.alice)):
        answers: list[Login] = [
            *logins.list_logins().logins,
            logins.get_login(login.id),
            logins.rename_login(login.id, "Other"),
            logins.refresh_usage(login.id),
        ]
    for answer in answers:
        assert answer.sealed is None
        assert fake_token() not in repr(answer)
        assert "x" * 40 not in repr(answer)
