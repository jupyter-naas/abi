from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorError,
    CoordinatorKey,
    Kind,
)
from naas_abi_core.services.work.coordinators.domain.proposal_models import (
    Proposal,
    ProposalDraft,
    ProposalRefused,
    Settled,
)

pytestmark = pytest.mark.anyio

AT = datetime(2026, 11, 13, 9, 0, tzinfo=UTC)


def test_a_proposal_is_settled_by_its_person_s_coordinator_of_its_project():
    proposal = Proposal(
        7, 3, 42, "the Builder agent of task 42", "Flaky", "Why", AT, person="ann"
    )

    assert proposal.key == CoordinatorKey(Kind.PROJECT, 3, "ann")


def test_a_proposal_starts_open_settled_by_nobody():
    proposal = Proposal(7, 3, 42, "the Builder agent of task 42", "Flaky", "", AT)

    assert (
        proposal.state,
        proposal.settled_at,
        proposal.task_id,
        proposal.reason,
        proposal.by_work,
    ) == (
        Settled.OPEN,
        None,
        None,
        None,
        False,
    )


def test_a_draft_may_have_no_description():
    assert (
        ProposalDraft(3, 42, "the Builder agent of task 42", "Flaky").description == ""
    )


def test_each_way_of_settling_is_named_as_the_api_and_the_web_say_it():
    assert [s.value for s in Settled] == [
        "open",
        "filed",
        "folded",
        "subtask",
        "dropped",
    ]


def test_a_refused_proposal_reaches_the_node_as_a_coordinator_error():
    assert issubclass(ProposalRefused, CoordinatorError)
