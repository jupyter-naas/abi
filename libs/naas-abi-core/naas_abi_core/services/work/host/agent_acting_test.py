"""What an agent's state says when its delegation is not made, and what the log keeps of it: a refusal says why; a
fault (a `KeyError`, a `ValueError`) says it too, and is logged with its trace."""

import logging

import pytest

from naas_abi_core.services.iam.IAMPorts import IAMConflictError
from naas_abi_core.services.work.host.agent_accounts import NotActing
from naas_abi_core.services.work.host.agent_acting import _why
from naas_abi_core.services.work.WorkPorts import WorkNotFound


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
