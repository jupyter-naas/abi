"""The rules of the "Needs you" items: who gets which, their keys and text, when they close, and a restart."""

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.approvers import (
    Approvers,
    InMemoryRequestApprovers,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.coordinators.domain.request_models import (
    CoordinatorRequest,
    RequestKind,
    Step,
    StepKind,
)
from naas_abi_core.services.work.master.domain.models import (
    ApiAction,
    MasterKey,
    MasterKind,
    MasterRequest,
)
from naas_abi_core.services.work.needs_you.adapters.secondary.in_memory_needs_you_store import (
    InMemoryNeedsYouStore,
)
from naas_abi_core.services.work.needs_you.adapters.secondary.in_memory_notifications import (
    InMemoryNotifications,
)
from naas_abi_core.services.work.needs_you.domain.items import NeedsYou
from naas_abi_core.services.work.needs_you.domain.models import ItemPlace
from naas_abi_core.services.work.waits.domain.models import (
    Holder,
    On,
    Wait,
    WaitKind,
)

pytestmark = pytest.mark.anyio

ANN, BOB, ADA = "usr_ann", "usr_bob", "usr_ada"
NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
SECRET = "export TOKEN=abc123"  # what an agent may write: never in an item


class Places:
    async def project(self, project_id: int) -> ItemPlace | None:
        return ItemPlace(
            "w1", "web", f".../nexus:workspace/w1/work:project/{project_id}"
        )

    async def workspace(self, workspace_id: str) -> ItemPlace | None:
        return ItemPlace(workspace_id, "Acme", f".../nexus:workspace/{workspace_id}")

    async def first_workspace(self) -> str | None:
        return "w1"


class Requests:
    def __init__(self, approvers: InMemoryRequestApprovers) -> None:
        self.open_ones: list[CoordinatorRequest] = []
        self._approvers = approvers

    async def open(self) -> list[CoordinatorRequest]:
        return list(self.open_ones)

    async def approvers(self, request: CoordinatorRequest) -> Approvers:
        from naas_abi_core.services.work.approvers import approvers_of

        return await approvers_of(
            self._approvers, request.person, 3, request.step_names
        )

    async def project_of(self, request: CoordinatorRequest) -> int | None:
        return 3


class Masters:
    def __init__(self) -> None:
        self.pending_ones: list[MasterRequest] = []

    async def pending(self) -> list[MasterRequest]:
        return list(self.pending_ones)

    async def approvers(self, request: MasterRequest) -> Approvers:
        return Approvers(request.master.person)

    async def project_of(self, request: MasterRequest) -> int | None:
        return None


@pytest.fixture
def world():
    approvers = InMemoryRequestApprovers(
        rights={ANN: {"move"}, ADA: {"*"}}, approvers={3: {ADA}}
    )
    inbox = InMemoryNotifications()
    store = InMemoryNeedsYouStore()
    requests = Requests(approvers)
    masters = Masters()
    taken: dict[str, bool] = {}
    needs_you = NeedsYou(
        "o1",
        inbox,
        store,
        Places(),
        approvers=approvers,
        requests=requests,
        master=masters,
        taken=taken.get,
        clock=lambda: NOW,
    )
    return dataclasses.make_dataclass(
        "World", ["needs_you", "inbox", "store", "requests", "masters", "taken"]
    )(needs_you, inbox, store, requests, masters, taken)


def wait(
    on: On = On.YOU,
    kind: WaitKind = WaitKind.READY,
    person: str | None = ANN,
    began: datetime = NOW,
    **values,
) -> Wait:
    agent = kind in (WaitKind.BLOCKED, WaitKind.READY, WaitKind.BACKGROUND)
    return Wait(
        values.pop("id", "agent:s1" if agent else f"task:44:{kind.value}"),
        kind,
        values.pop("task_id", 44),
        values.pop("project_id", 3),
        "w1",
        began,
        session_id="s1" if agent else None,
        on=on,
        opened=began,
        person=person,
        task_owner=person,
        **values,
    )


HELD = Holder("project", 3, "Coordinator · Acme/web", person=ANN)


async def synced(world, waits: list[Wait]) -> None:
    world.needs_you.waits_changed(waits)
    await world.needs_you.sync()


async def test_a_wait_on_you_is_one_item_for_its_person_with_fixed_text(world):
    await world.needs_you.adopt()
    await synced(world, [wait(why=SECRET)])

    [item] = world.inbox.of(ANN)
    assert item.key == "work/o1/wait/1"
    assert item.recipients == (ANN,)
    assert item.title == "Task 44 waits on you"
    assert (
        item.body == "web: its agent finished its turn and the task waits for a move."
    )
    assert item.link == "/workspace/w1/work/tasks/44"
    assert item.container == ".../nexus:workspace/w1/work:project/3"
    assert SECRET not in item.title + item.body


async def test_a_wait_on_a_coordinator_is_no_item_until_it_reaches_you(world):
    await world.needs_you.adopt()
    held = wait(On.COORDINATOR, holder=HELD)
    await synced(world, [held])
    assert world.inbox.items == {}

    escalated = dataclasses.replace(
        held, on=On.YOU, escalated_by='Thread 7 "' + SECRET + '"', why=SECRET
    )
    await synced(world, [escalated])
    [item] = world.inbox.of(ANN)
    assert item.body.endswith("Your coordinator escalated it to you.")
    assert SECRET not in item.body

    await synced(world, [])  # it ended
    assert world.inbox.items == {} and world.inbox.closed == {item.key}
    assert await world.store.all() == []


async def test_a_timeout_and_a_coordinator_that_could_not_hold_it_say_so(world):
    await world.needs_you.adopt()
    timed = wait(holder=HELD, timed_out=True)
    off = wait(holder=HELD, id="task:44:held", kind=WaitKind.HELD)
    await synced(world, [timed, off])

    bodies = sorted(item.body for item in world.inbox.of(ANN))
    assert bodies == [
        (
            "web: its agent finished its turn and the task waits for a move.\n"
            "It waited on your coordinators for too long."
        ),
        "web: the task is held.\nYour coordinator could not hold it.",
    ]


async def test_an_open_request_s_wait_is_the_agent_sessions_item_unless_the_work_service_took_it(
    world,
):
    await world.needs_you.adopt()
    blocked = wait(kind=WaitKind.BLOCKED)
    await synced(world, [blocked])  # no coordinator held it, no answer: agent_session's
    assert world.inbox.items == {}

    world.taken["s1"] = True  # a coordinator of Ann's was on when it opened
    await synced(world, [blocked])
    [item] = world.inbox.of(ANN)
    assert item.body == "web: its agent waits at an open request."

    world.taken["s1"] = (
        False  # asked again: agent_session's item, even once a coordinator held it
    )
    await synced(world, [dataclasses.replace(blocked, holder=HELD)])
    assert world.inbox.items == {}


async def test_with_no_answer_a_held_request_wait_is_the_work_services(world):
    await world.needs_you.adopt()
    await synced(world, [wait(kind=WaitKind.BLOCKED, holder=HELD, escalated_by="x")])

    assert len(world.inbox.of(ANN)) == 1


async def test_a_coordinators_own_wait_and_a_wait_on_no_task_are_no_item(world):
    await world.needs_you.adopt()
    await synced(
        world,
        [
            wait(kind=WaitKind.BLOCKED, coordinator=True, task_id=None, id="agent:c1"),
            wait(task_id=None, id="agent:s9"),
        ],
    )

    assert world.inbox.items == {}


async def test_a_wait_on_no_person_goes_to_the_projects_request_approvers(world):
    await world.needs_you.adopt()
    await synced(world, [wait(kind=WaitKind.HELD, person=None)])

    [item] = world.inbox.items.values()
    assert item.recipients == (ADA,)


async def test_a_wait_on_no_person_with_no_approver_waits_for_one(world):
    world.needs_you._approvers.approvers = {}
    await world.needs_you.adopt()
    await synced(world, [wait(kind=WaitKind.HELD, person=None)])
    assert world.inbox.items == {}

    world.needs_you._approvers.approvers = {
        None: {BOB}
    }  # the organisation's, after the retry delay
    world.needs_you._clock = lambda: NOW + timedelta(minutes=2)
    await synced(world, [wait(kind=WaitKind.HELD, person=None)])
    [item] = world.inbox.items.values()
    assert item.recipients == (BOB,)


async def test_a_key_is_never_used_again(world):
    await world.needs_you.adopt()
    first = wait()
    await synced(world, [first])
    await synced(world, [])
    # The same wait id later (a new span), and a task's wait handed to Bob: new items, new keys.
    again = wait(began=NOW + timedelta(minutes=5))
    handed = wait(kind=WaitKind.HELD, person=ANN)
    await synced(world, [again, handed])
    await synced(
        world, [again, dataclasses.replace(handed, person=BOB, task_owner=BOB)]
    )

    sent = [key for what, key in world.inbox.sent if what == "notify"]
    assert len(sent) == len(set(sent)) == 4
    assert {i.key for i in world.inbox.of(BOB)} == {"work/o1/wait/4"}
    assert [i.key for i in world.inbox.of(ANN)] == ["work/o1/wait/2"]


def request(n: int = 7, steps: tuple[Step, ...] = (Step(StepKind.LAND),), **values):
    return CoordinatorRequest(
        n,
        values.pop("key", project_key(3, ANN)),
        values.pop("task_id", 44),
        steps,
        SECRET,
        "qa",
        NOW,
        NOW,
        **values,
    )


async def test_a_request_with_steps_its_person_may_do_goes_to_them_alone(world):
    await world.needs_you.adopt()
    world.requests.open_ones = [request(steps=(Step(StepKind.MOVE, "done", "Done"),))]
    await world.needs_you.sync()

    [item] = world.inbox.items.values()
    assert (item.key, item.recipients) == ("work/o1/request/7", (ANN,))
    assert item.title == "Request 7 on task 44 waits for an answer"
    assert item.body == "web: a coordinator asks to move it to Done."
    assert item.link == "/workspace/w1/work/tasks/44"
    assert SECRET not in item.body


async def test_a_request_that_needs_a_right_goes_to_its_person_and_the_approvers_then_closes_for_all(
    world,
):
    await world.needs_you.adopt()
    world.requests.open_ones = [request()]
    await world.needs_you.sync()
    [item] = world.inbox.items.values()
    assert item.recipients == (ADA, ANN)

    world.requests.open_ones = []  # Ada approved it
    world.needs_you.requests_changed()
    await world.needs_you.settled()
    assert world.inbox.items == {} and world.inbox.closed == {"work/o1/request/7"}


async def test_a_coordinators_master_request_and_a_masters_write_request(world):
    await world.needs_you.adopt()
    world.requests.open_ones = [
        request(
            8,
            (),
            kind=RequestKind.MASTER,
            task_id=None,
            key=workspace_key("w1", ANN),
        )
    ]
    world.masters.pending_ones = [
        MasterRequest(
            3,
            ApiAction("POST", f"/api/work/tasks/44/notes?x={SECRET}", {}),
            SECRET,
            NOW,
            master=MasterKey(MasterKind.PERSON, "o1", ANN),
        )
    ]
    await world.needs_you.sync()

    items = {item.key: item for item in world.inbox.of(ANN)}
    assert (
        items["work/o1/request/8"].body
        == "web: a coordinator asks for a Master of its own."
    )
    assert items["work/o1/request/8"].link == "/workspace/w1/work"
    master = items["work/o1/master-request/3"]
    assert master.title == "Master request 3 waits for an answer"
    assert master.body == "A Master asks to make an API call."
    assert SECRET not in master.body + master.link


async def test_a_restart_closes_the_items_whose_wait_ended_while_it_was_down(world):
    await world.needs_you.adopt()
    await synced(world, [wait()])
    world.requests.open_ones = [request()]
    await world.needs_you.sync()

    after = NeedsYou(
        "o1",
        world.inbox,
        world.store,
        Places(),
        requests=world.requests,
        master=world.masters,
    )
    await after.adopt()
    world.requests.open_ones = []
    after.waits_changed([])
    await after.sync()

    assert world.inbox.items == {}
    assert await world.store.all() == []


async def test_a_failed_send_and_a_failed_close_are_tried_again(world):
    await world.needs_you.adopt()
    world.inbox.failing = True
    await synced(world, [wait()])
    assert world.inbox.items == {}
    [kept] = await world.store.all()
    assert not kept.notified

    world.inbox.failing = False
    await synced(world, [wait()])
    [item] = world.inbox.of(ANN)
    assert item.key == kept.key  # the same key, sent again

    world.inbox.failing = True
    await synced(world, [])
    assert world.inbox.items  # not closed yet
    world.inbox.failing = False
    await synced(world, [])
    assert world.inbox.items == {} and await world.store.all() == []


async def test_nothing_is_synced_before_the_adoption(world):
    await synced(world, [wait()])

    assert world.inbox.sent == []
