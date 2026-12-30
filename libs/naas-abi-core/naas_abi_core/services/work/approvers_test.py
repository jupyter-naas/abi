import pytest

from naas_abi_core.services.work.approvers import (
    Approvers,
    InMemoryRequestApprovers,
    RequestApprovers,
    approvers_of,
)

pytestmark = pytest.mark.anyio


def port() -> InMemoryRequestApprovers:
    """ann may move tasks and turn landing off, not land them; bob approves requests on project 3."""
    return InMemoryRequestApprovers(
        rights={"ann": {"move", "landing:off"}, "bob": {"*"}},
        approvers={3: {"bob"}},
    )


async def test_the_in_memory_adapter_is_the_port():
    assert isinstance(port(), RequestApprovers)


async def test_a_step_its_person_may_do_is_theirs_alone_to_settle():
    who = await approvers_of(port(), "ann", 3, ["landing:off", "move:done"])

    assert who == Approvers("ann")
    assert who.may_approve("ann") and who.may_decline("ann")
    assert not who.may_approve("bob") and not who.may_decline("bob")
    assert who.refusal(7, "bob", approve=True) == (
        "Request 7 is ann's to settle: only they settle it."
    )


async def test_a_step_that_needs_a_right_its_person_lacks_goes_to_the_project_s_approvers():
    asked = port()

    who = await approvers_of(asked, "ann", 3, ["move:done", "land"])

    assert (who.needs, who.others) == (("land",), frozenset({"bob"}))
    assert who.may_approve("bob") and not who.may_approve("ann")
    assert who.may_decline("ann") and who.may_decline("bob")
    assert not who.may_approve("eve") and not who.may_decline("eve")
    assert who.refusal(7, "ann", approve=True) == (
        "Request 7 needs a right ann doesn't hold (land: the right to merge into the task's repository, "
        "source_control:Merge): one of the project's request approvers settles it."
    )
    # The port is asked once per step, and for the project's approvers only once a step needs them.
    assert asked.asked == [("ann", 3, "move:done"), ("ann", 3, "land")]


async def test_a_project_with_no_approvers_falls_back_to_the_organisation_s():
    asked = InMemoryRequestApprovers(
        rights={"ann": {"move"}}, approvers={3: {"bob"}, None: {"olga"}}
    )

    assert (await approvers_of(asked, "ann", 4, ["land"])).others == {"olga"}
    assert (await approvers_of(asked, "ann", 3, ["land"])).others == {"bob"}
    assert (await approvers_of(asked, "ann", 4, ["move:done"])).others == frozenset()


async def test_a_step_nobody_could_approve_says_why():
    who = await approvers_of(port(), "ann", 4, ["land"])

    assert who.others == frozenset() and not who.may_approve("ann")
    assert who.nobody == (
        "It needs a right ann doesn't hold (land: the right to merge into the task's repository, "
        "source_control:Merge), and no one approves requests on this project or in the organisation: an admin gives someone that right (`work:ApproveRequest`) first."
    )
    assert (await approvers_of(port(), "ann", 3, ["land"])).nobody is None
    assert (await approvers_of(port(), "ann", 4, ["move:done"])).nobody is None
