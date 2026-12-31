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


class Gates:
    """`steps`: what the landing of a task needs from its column; empty: nothing lands from there."""

    def __init__(self) -> None:
        self.steps: tuple[str, ...] = ()
        self.error: Exception | None = None

    async def landing_steps(self, task_id: int) -> tuple[str, ...]:
        if self.error is not None:
            raise self.error
        return self.steps


@pytest.fixture
def world():
    approvers = InMemoryRequestApprovers(
        rights={ANN: {"move"}, ADA: {"*"}}, approvers={3: {ADA}}
    )
    inbox = InMemoryNotifications()
    store = InMemoryNeedsYouStore()
    requests = Requests(approvers)
    masters = Masters()
    needs_you = NeedsYou(
        "o1",
        inbox,
        store,
        Places(),
        approvers=approvers,
        requests=requests,
        master=masters,
        clock=lambda: NOW,
        landing=(gates := Gates()),
    )
    return dataclasses.make_dataclass(
        "World",
        ["needs_you", "inbox", "store", "requests", "masters", "approvers", "gates"],
    )(needs_you, inbox, store, requests, masters, approvers, gates)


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
    await synced(world, [blocked])  # its request has the agent session service's item
    assert world.inbox.items == {}

    took = dataclasses.replace(blocked, taken=True)  # recorded as it opened
    await synced(world, [took])
    [item] = world.inbox.of(ANN)
    assert item.body == "web: its agent waits at an open request."

    # A second request opened that the work service did not take: its item is the agent session service's now.
    await synced(world, [dataclasses.replace(blocked, holder=HELD)])
    assert world.inbox.items == {}


async def test_a_held_request_wait_the_agent_sessions_kept_is_never_a_second_item(
    world,
):
    """After a restart, or on an engine with no work lease, the hook said no and the agent sessions opened their
    item: the wait that a coordinator held then reaches the person with no item of the work service's."""
    await world.needs_you.adopt()
    await synced(world, [wait(kind=WaitKind.BLOCKED, holder=HELD, escalated_by="x")])

    assert world.inbox.items == {}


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


async def test_a_wait_on_a_person_who_left_goes_to_the_approvers_and_never_to_them(
    world,
):
    """Ann left the wait's workspace: the wait on her closes in her inbox and goes to those who answer requests on its
    project. Her role there (or org-wide) is read once a sync, whatever the number of her waits."""
    asked: list[tuple[str, str | None]] = []
    roles = {ANN: True}

    def member(person: str, workspace: str | None) -> bool:
        asked.append((person, workspace))
        return roles[person]

    world.needs_you._member = member
    await world.needs_you.adopt()
    waits = [wait(), wait(id="agent:s2", task_id=45)]
    await synced(world, waits)
    assert {item.recipients for item in world.inbox.items.values()} == {(ANN,)}

    await world.needs_you.settled()
    roles[ANN] = False
    asked.clear()
    await world.needs_you.sync()  # one sync, two waits on her
    assert world.inbox.of(ANN) == []
    assert {item.recipients for item in world.inbox.items.values()} == {(ADA,)}
    assert asked == [(ANN, "w1")]


async def test_a_role_not_read_moves_no_wait_item(world):
    """A read error of a person's role keeps the last answer read: the item stays where it is, with no new key and no
    second notification. With no answer read yet, the item stays with the person."""
    answers: list[bool | Exception] = [RuntimeError("IAM did not answer"), False]

    def member(person: str, workspace: str | None) -> bool:
        answer = answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    world.needs_you._member = member
    await world.needs_you.adopt()
    waits = [wait()]
    await synced(world, waits)
    await world.needs_you.settled()
    [first] = world.inbox.items.values()
    assert first.recipients == (ANN,)  # not read yet: she keeps it

    answers.pop(0)  # she left
    await world.needs_you.sync()
    [moved] = world.inbox.items.values()
    assert moved.recipients == (ADA,)
    sent = len(world.inbox.sent)

    answers.insert(0, RuntimeError("IAM did not answer"))
    await world.needs_you.sync()
    await world.needs_you.sync()
    [kept] = world.inbox.items.values()
    assert kept.key == moved.key and kept.recipients == (ADA,)
    assert len(world.inbox.sent) == sent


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


LANDS = ("move:done", "land")  # a task in QA of a project with a repository
APPROVED = ("move:done", "approve:done")  # and of one with none
NOT_THEIRS = "Its person may not land it: it also went to the people who may."


@pytest.mark.parametrize("steps", [LANDS, APPROVED])
@pytest.mark.parametrize("kind", [WaitKind.READY, WaitKind.VOTE, WaitKind.ENDED])
async def test_a_task_its_person_may_not_land_waits_on_who_may_too(world, kind, steps):
    """Ann may move the task, and not land it. Ada may, and so may Bob, who doesn't see this one."""
    world.gates.steps = steps
    world.approvers.rights[BOB] = {"*"}
    world.approvers.blind = {(BOB, 44)}
    world.approvers.rights["usr_cat"] = {"move"}  # sees it, and may not land it either
    await world.needs_you.adopt()
    await synced(world, [wait(kind=kind)])

    [item] = world.inbox.items.values()
    assert item.recipients == (ADA, ANN)
    assert item.body.endswith(f"\n{NOT_THEIRS}")
    await synced(world, [])  # it landed: the key closes for both
    assert world.inbox.of(ANN) == [] and world.inbox.of(ADA) == []


async def test_a_failed_landing_waits_on_who_may_land_too(world):
    await world.needs_you.adopt()
    await synced(world, [wait(kind=WaitKind.LANDING)])
    [item] = world.inbox.items.values()
    assert item.recipients == (ADA, ANN)


@pytest.mark.parametrize("steps", [LANDS, APPROVED])
async def test_a_task_its_person_may_land_waits_on_them_alone(world, steps):
    world.gates.steps = steps
    world.approvers.rights[ANN] = {"move", "land", "approve"}
    await world.needs_you.adopt()
    await synced(world, [wait(), wait(kind=WaitKind.LANDING)])
    items = world.inbox.items.values()
    assert [item.recipients for item in items] == [(ANN,), (ANN,)]
    assert not any(NOT_THEIRS in item.body for item in items)


@pytest.mark.parametrize(
    ("kind", "steps"),
    [
        (WaitKind.READY, ()),  # in Scoping: no approval leads to Done from there
        (WaitKind.HELD, LANDS),
        (WaitKind.START, LANDS),
        (WaitKind.BACKGROUND, LANDS),
    ],
)
async def test_a_wait_for_something_else_than_the_landing_is_its_person_s(
    world, kind, steps
):
    world.gates.steps = steps
    await world.needs_you.adopt()
    await synced(world, [wait(kind=kind)])
    [item] = world.inbox.items.values()
    assert item.recipients == (ANN,)


async def test_a_task_that_nobody_may_land_waits_on_its_person(world):
    world.gates.steps = LANDS
    world.approvers.rights = {ANN: {"move"}}
    await world.needs_you.adopt()
    await synced(world, [wait()])
    [item] = world.inbox.items.values()
    assert item.recipients == (ANN,) and NOT_THEIRS not in item.body


async def test_rights_not_read_take_a_landing_s_item_from_nobody(world):
    world.gates.steps = LANDS
    world.gates.error = ConnectionError("no answer")
    await world.needs_you.adopt()
    await synced(world, [wait()])
    [item] = world.inbox.items.values()
    assert item.recipients == (ANN,)  # not read yet: she has it at least

    world.gates.error = None
    await world.needs_you.sync()
    [both] = world.inbox.items.values()
    assert both.recipients == (ADA, ANN) and both.key == item.key
    sent = len(world.inbox.sent)
    world.gates.error = ConnectionError("no answer")
    await world.needs_you.sync()
    [kept] = world.inbox.items.values()
    assert kept == both and len(world.inbox.sent) == sent


async def test_a_person_who_gets_the_right_to_land_keeps_the_item_alone(world):
    world.gates.steps = LANDS
    await world.needs_you.adopt()
    await synced(world, [wait()])
    await world.needs_you.settled()
    world.approvers.rights[ANN] = {"*"}
    await world.needs_you.sync()
    assert world.inbox.of(ADA) == []
    [item] = world.inbox.of(ANN)
    assert NOT_THEIRS not in item.body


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
    # The coordinators panel, open on the request.
    assert item.link == "/workspace/w1/work/coordinators?request=7"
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
    assert (
        items["work/o1/request/8"].link == "/workspace/w1/work/coordinators?request=8"
    )
    master = items["work/o1/master-request/3"]
    assert master.title == "Master request 3 waits for an answer"
    assert master.body == "A Master asks to make an API call."
    assert SECRET not in master.body + master.link
    assert (
        master.link == "/"
    )  # no workspace of its own: the home page, which every recipient opens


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


class Failing(Requests):
    """Its approvers' read fails for the requests in `failing`."""

    def __init__(self, approvers: InMemoryRequestApprovers) -> None:
        super().__init__(approvers)
        self.failing = {7}

    async def approvers(self, request: CoordinatorRequest) -> Approvers:
        if request.id in self.failing:
            raise RuntimeError("IAM did not answer")
        return await super().approvers(request)


async def test_an_item_that_fails_stops_none_of_the_others(world, caplog):
    failing = Failing(world.approvers)
    needs_you = NeedsYou(
        "o1", world.inbox, world.store, Places(), requests=failing, clock=lambda: NOW
    )
    await needs_you.adopt()
    moves = (Step(StepKind.MOVE, "done", "Done"),)
    failing.open_ones = [request(7, moves), request(8, moves)]

    await needs_you.sync()

    assert [item.key for item in world.inbox.of(ANN)] == ["work/o1/request/8"]
    assert "request:7" in caplog.text and "IAM did not answer" not in caplog.text

    failing.failing = set()  # it answers again: the next sync opens it
    await needs_you.sync()
    assert sorted(item.key for item in world.inbox.of(ANN)) == [
        "work/o1/request/7",
        "work/o1/request/8",
    ]


async def test_the_recipients_of_a_request_are_read_again_at_each_sync(world):
    await world.needs_you.adopt()
    world.requests.open_ones = [request()]  # land: Ann, and the project's approver Ada
    await world.needs_you.sync()
    [first] = world.inbox.items.values()
    assert first.recipients == (ADA, ANN)

    # An approver more: the same key, now in Bob's inbox too.
    world.approvers.approvers = {3: {ADA, BOB}}
    await world.needs_you.sync()
    [item] = world.inbox.items.values()
    assert (item.key, item.recipients) == (first.key, (ADA, ANN, BOB))

    # Ada no longer approves: the key closes for all, and the item opens again for the others, under a new key.
    world.approvers.approvers = {3: {BOB}}
    await world.needs_you.sync()
    [again] = world.inbox.items.values()
    assert first.key in world.inbox.closed
    assert again.key.startswith("work/o1/request/7/") and again.recipients == (ANN, BOB)
    assert world.inbox.of(ADA) == []
    [kept] = await world.store.all()
    assert kept.key == again.key and kept.notified


async def test_without_a_change_a_sync_sends_nothing_again(world):
    await world.needs_you.adopt()
    world.requests.open_ones = [request()]
    await world.needs_you.sync()
    sent = list(world.inbox.sent)

    await world.needs_you.sync()

    assert world.inbox.sent == sent


async def test_after_its_close_nothing_starts_a_sync(world):
    await world.needs_you.adopt()
    await world.needs_you.start()
    await world.needs_you.close()

    world.needs_you.requests_changed()
    world.needs_you.masters_changed()
    world.needs_you.waits_changed([wait()])

    assert world.needs_you._worker is None
    await world.needs_you.sync()  # what a sync would have sent, had one started
    assert any(key == "work/o1/wait/1" for _, key in world.inbox.sent)
