"""`CallActing`: a landing records the user its call acts for, and goes on for them as the engine acting for them."""

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    current_call_context,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.work.runs.adapters.secondary.call_acting import (
    CallActing,
)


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
