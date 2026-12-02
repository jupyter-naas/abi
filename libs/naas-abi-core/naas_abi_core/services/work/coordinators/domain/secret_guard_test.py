import pytest

from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_secrets_test import (
    seeded,
)
from naas_abi_core.services.work.coordinators.domain.coordinators_test import (
    ACME_PLACE,
    API_PLACE,
    ORG_PLACE,
    WEB_PLACE,
)
from naas_abi_core.services.work.coordinators.domain.models import InvalidRequest
from naas_abi_core.services.work.coordinators.domain.secret_guard import (
    NOT_WRITES,
    WRITES,
    SecretGuard,
    guarded_scopes,
    texts,
    what_is_written,
    written,
)
from naas_abi_core.services.work.coordinators.domain.secret_models import SecretsScope
from naas_abi_core.services.work.runs.domain.operations import OPERATIONS

pytestmark = pytest.mark.anyio


def test_a_project_s_coordinator_is_checked_against_its_project_s_secrets():
    assert guarded_scopes(WEB_PLACE) == [SecretsScope("w1", 3, "acme/web")]


def test_a_workspace_s_coordinator_is_checked_against_each_project_s_and_its_own():
    assert guarded_scopes(ACME_PLACE) == [
        SecretsScope("w1", 3, "acme/web"),
        SecretsScope("w1", 4, "acme/api"),
        SecretsScope("w1", None, "acme"),
    ]


def test_the_organisation_coordinator_is_checked_against_every_secret():
    assert guarded_scopes(ORG_PLACE) is None


def test_every_string_of_a_request_is_read_however_deep():
    args = {
        "task": 44,
        "text": "a",
        "steps": ["b", {"c": ("d",)}],
        "after": [1, 2],
        "flag": True,
    }

    assert list(texts(args)) == ["a", "b", "d"]
    assert written({"task": 44, "answer": "yes"}) == ["yes"]


async def test_a_write_holding_a_value_of_its_scope_is_refused_by_name_without_the_value():
    guard = SecretGuard(seeded())

    with pytest.raises(InvalidRequest) as refused:
        await guard.check(
            WEB_PLACE, "reply", {"text": "deploy with deploy_token_value now"}
        )

    assert (
        str(refused.value)
        == "That reply holds the value of DEPLOY_TOKEN: refer to it by name."
    )
    with pytest.raises(
        InvalidRequest,
        match="^That note holds the values of DEPLOY_TOKEN and TOKEN: refer to them by name.$",
    ):
        await guard.check(WEB_PLACE, "note", "deploy_token_value web_token_value")


async def test_a_value_outside_its_scope_is_not_its_to_guard():
    guard = SecretGuard(seeded())

    # web's own: api's agents never get it
    await guard.check(API_PLACE, "reply", {"text": "web_token_value"})
    # another workspace's
    await guard.check(ACME_PLACE, "reply", {"text": "globex_key_value"})
    with pytest.raises(InvalidRequest, match="GLOBEX_KEY"):
        await guard.check(ORG_PLACE, "reply", {"text": "globex_key_value"})


async def test_a_workspace_s_coordinator_is_refused_any_of_its_projects_values():
    guard = SecretGuard(seeded())

    with pytest.raises(InvalidRequest, match="API_ONLY"):
        await guard.check(ACME_PLACE, "message", {"text": "api_only_value"})


async def test_nothing_is_read_without_text():
    class Unread:
        async def masks(self, scopes):
            raise AssertionError("read")

    await SecretGuard(Unread()).check(WEB_PLACE, "reply", {"task": 44})


def test_a_master_s_ask_and_send_are_writes_and_its_status_is_none():
    assert what_is_written("master-ask") == "request"
    assert what_is_written("master-send") == "message"
    assert what_is_written("master-status") is None
    assert what_is_written("status") is None and what_is_written("reply") == "reply"


def test_thread_open_and_wrap_up_are_writes_and_a_thread_s_log_is_none():
    assert what_is_written("thread-open") == "thread"
    assert what_is_written("thread") is None
    assert what_is_written("wrap-up") == "summary"


@pytest.mark.parametrize(
    "op",
    sorted(
        name.removeprefix("coordinator.")
        for name in OPERATIONS
        if name.startswith("coordinator.")
    ),
)
def test_every_coordinator_operation_is_guarded_or_named_as_writing_nothing(op):
    """A new operation must be put through the guard or say why it needn't: here, or in NOT_WRITES."""
    assert (op in WRITES) != (op in NOT_WRITES), op


def test_the_guard_names_no_operation_the_table_lacks():
    assert {f"coordinator.{op}" for op in {*WRITES, *NOT_WRITES}} <= set(OPERATIONS)
