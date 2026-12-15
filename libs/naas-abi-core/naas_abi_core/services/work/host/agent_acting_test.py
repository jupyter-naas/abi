"""What an agent's state says when its delegation is not made, and what the log keeps of it: a refusal says why; a
fault (a `KeyError`, a `ValueError`) says it too, and is logged with its trace."""

import logging
from typing import Any

import pytest

from naas_abi_core.services.iam.IAMPorts import IAMConflictError
from naas_abi_core.services.work.coordinators.domain.models import project_key
from naas_abi_core.services.work.host.agent_accounts import WHY, NotActing
from naas_abi_core.services.work.host.agent_acting import AgentActing, _why
from naas_abi_core.services.work.master.domain.models import person_key
from naas_abi_core.services.work.WorkPorts import WorkNotFound
from naas_abi_core.services.work.WorkService import WorkService


@pytest.mark.parametrize(
    "refused",
    [
        NotActing("coordinator/org-1/mia/project:1", "person_suspended"),
        IAMConflictError("usr_mia is suspended"),
        WorkNotFound("No project 4"),
    ],
)
def test_a_refusal_says_why_and_logs_no_trace(refused, caplog):
    with caplog.at_level(logging.WARNING):
        why = _why(refused)
    assert why
    assert not [r for r in caplog.records if r.exc_info]


@pytest.mark.parametrize("fault", [KeyError("home_project"), ValueError("bad id")])
def test_a_fault_says_what_it_is_and_logs_its_trace(fault, caplog):
    with caplog.at_level(logging.WARNING):
        why = _why(fault)
    assert why == str(fault)
    (logged,) = [r for r in caplog.records if r.exc_info]
    assert logged.exc_info is not None and logged.exc_info[1] is fault


async def _no_consent(key: Any) -> None:
    return None


@pytest.mark.anyio
async def test_without_iam_a_call_acts_as_the_engine_for_its_person():
    acting = AgentActing("org-1", None, _no_consent)

    context = await acting.coordinator(project_key(1, "usr_mia"))
    assert context.principal.name == "engine"
    assert context.user is not None and context.user.id == "usr_mia"


@pytest.mark.anyio
async def test_with_an_iam_not_in_this_engine_no_call_acts():
    """The IAM is elsewhere: the account's policy and its Deny could not apply, so no call acts, never as the engine."""
    acting = AgentActing("org-1", None, _no_consent, act_as_engine=False)

    with pytest.raises(NotActing) as refused:
        await acting.coordinator(project_key(1, "usr_mia"))
    assert refused.value.reason == "iam_not_here"
    assert _why(refused.value) == WHY["iam_not_here"]
    with pytest.raises(NotActing):
        await acting.master(
            person_key("org-1", "usr_mia"), "usr_mia", open_account=True
        )


def test_the_work_service_acts_as_the_engine_only_with_no_iam(monkeypatch):
    work = WorkService()
    assert work.organisation_binding().act_as_engine is True

    monkeypatch.setattr(
        work, "_iam", lambda: object()
    )  # an IAM with no authorizer here
    binding = work.organisation_binding()
    assert binding.accounts is None and binding.act_as_engine is False
