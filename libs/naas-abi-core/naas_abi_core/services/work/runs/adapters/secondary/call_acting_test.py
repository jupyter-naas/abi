"""`CallActing`: a landing records the user its call acts for, and goes on for them as the engine acting for them."""

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    current_call_context,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.engine.nats_auth import AGENT_AUDIENCE
from naas_abi_core.services.work.runs.adapters.secondary.call_acting import (
    CallActing,
)
from naas_abi_core.services.work.runs.domain.models import Caller

COORDINATOR = Principal(
    "sa_1", "service_account", name="coordinator/org-1/u-1/project:3"
)
SCOPE = ({"effect": "Allow", "actions": ["work:*"], "resources": ["*"]},)


def test_the_person_is_the_user_of_the_call():
    acting = CallActing()
    with use_call_context(CallContext(principal=user("u-1"))):
        assert acting.who() == "u-1"
    with use_call_context(
        CallContext(principal=service_account("api"), on_behalf_of=user("u-2"))
    ):
        assert acting.who() == "u-2"
    with as_service_account("engine"):
        assert acting.who() is None
    with as_service_account("work"):
        assert acting.who() is None


def test_it_acts_for_the_person_as_the_engine_with_no_credential_of_the_caller():
    acting = CallActing()
    with use_call_context(
        CallContext(
            principal=user("u-9"),
            token_id="jti",
            audience="nexus",
            delegated_token="not-a-real-token",
        )
    ):
        with acting.acting_for("u-1"):
            context = current_call_context()
            assert (context.principal.id, context.principal.kind) == (
                "engine",
                "service_account",
            )
            assert context.on_behalf_of is not None
            assert (context.user.id, context.user.kind) == ("u-1", "user")
            assert context.token_id is None
            assert context.audience is None
            assert context.delegated_token is None
        assert current_call_context().principal.id == "u-9"


@pytest.mark.parametrize(
    ("context", "caller"),
    [
        (CallContext(principal=user("u-1")), Caller()),
        (
            CallContext(principal=service_account("api"), on_behalf_of=user("u-1")),
            Caller(),
        ),
        (
            CallContext(principal=service_account("engine"), on_behalf_of=user("u-1")),
            Caller(),
        ),
        (
            CallContext(principal=COORDINATOR, on_behalf_of=user("u-1")),
            Caller("sa_1", COORDINATOR.name),
        ),
        # Limits that end with the call: a key that allows some actions only, whoever makes the call.
        (CallContext(principal=user("u-1"), scope=SCOPE), None),
        (CallContext(principal=user("u-1"), scope=()), None),
        (
            CallContext(
                principal=service_account("api"), on_behalf_of=user("u-1"), scope=SCOPE
            ),
            None,
        ),
        (
            CallContext(principal=COORDINATOR, on_behalf_of=user("u-1"), scope=SCOPE),
            None,
        ),
        # One person who acts for another, and a caller of no known kind.
        (CallContext(principal=user("u-1"), on_behalf_of=user("u-2")), None),
        (CallContext(principal=Principal("", "anonymous")), None),
    ],
)
def test_what_limits_a_call_besides_its_person(context, caller):
    with use_call_context(context):
        assert CallActing().caller() == caller


def test_it_acts_as_the_account_that_made_the_call_with_a_new_delegation():
    asked = []

    def delegation(account, person):
        asked.append((account, person))
        return "not-a-real-token"

    acting = CallActing(delegation)
    caller = Caller("sa_1", COORDINATOR.name)
    with acting.acting_for("u-1", caller):
        context = current_call_context()
        assert (context.principal, context.user) == (COORDINATOR, user("u-1"))
        assert (context.audience, context.scope) == (AGENT_AUDIENCE, None)
        assert context.delegated_token == "not-a-real-token"
    assert asked == [("sa_1", "u-1")]

    # The person alone needs none; and one refused leaves the account with no more than its own rights.
    with acting.acting_for("u-1", Caller()):
        assert current_call_context().principal == service_account("engine")
        assert current_call_context().delegated_token is None
    assert len(asked) == 1
    with CallActing(lambda account, person: None).acting_for("u-1", caller):
        assert current_call_context().principal == COORDINATOR
        assert current_call_context().delegated_token is None
