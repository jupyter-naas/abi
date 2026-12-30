import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.approvers import InMemoryRequestApprovers
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_conversation_log import (
    InMemoryConversationLog,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_masters import (
    InMemoryCoordinatorMasters,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_requests import (
    InMemoryCoordinatorRequests,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_request_tasks import (
    InMemoryRequestTasks,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.log_open_items import (
    LogOpenItems,
)
from naas_abi_core.services.work.coordinators.domain.conversations import Conversations
from naas_abi_core.services.work.coordinators.domain.coordinators_test import (
    ACME,
    ACME_PLACE,
    ORG,
    ORG_PLACE,
    WEB,
    WEB_PLACE,
    Parts,
)
from naas_abi_core.services.work.coordinators.domain.masters import Masters
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorConfig,
    EntryKind,
    Forbidden,
    InvalidRequest,
    OutOfScope,
    RequestOutcome,
)
from naas_abi_core.services.work.coordinators.domain.request_models import (
    MAX_OPEN_REQUESTS,
    MAX_REQUEST_REASON,
    FollowUp,
    RequestNotFound,
    RequestRefused,
    RequestState,
    RightsUnread,
    Step,
    StepKind,
)
from naas_abi_core.services.work.coordinators.domain.requests import Requests

pytestmark = pytest.mark.anyio

ANN = Actor("ann", "Ann")  # the person of every coordinator here

T0 = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
WHY = "No commits between main and the branch: its fix is in pull request 1444. Landing off keeps its worktree; Done ends it."
OFF_THEN_DONE = ["landing:off", "move:done"]


class Desk:
    """Requests over in-memory parts: project 3 (web, its coordinator on unless told) with task 1 in Done whose
    landing failed and task 2 in Review, project 4 (api) with task 3, and an archived task 4 of project 3."""

    def __init__(self, *configs, approvers=None) -> None:
        self.approvers = approvers
        self.parts = Parts(
            *(
                configs
                or (
                    CoordinatorConfig(WEB, enabled=True),
                    CoordinatorConfig(ACME, enabled=True),
                )
            )
        )
        self.now = T0
        self.log = InMemoryConversationLog()
        self.store = InMemoryCoordinatorRequests()
        self.parts.items = LogOpenItems(self.log)
        self.coordinators = self.parts.coordinators()
        self.conversations = Conversations(
            self.log,
            self.coordinators,
            self.parts.places,
            self.parts.items,
            lambda: self.now,
            requests=self.store,
        )
        self.tasks = InMemoryRequestTasks()
        self.done, self.review, self.elsewhere, self.archived = (
            self.tasks.add(3, "done", owner_id="ann"),
            self.tasks.add(3, "review", owner_id="ann"),
            self.tasks.add(4, owner_id="ann"),
            self.tasks.add(3, archived=True, owner_id="ann"),
        )
        # Coordinators' Masters: each is starting until `masters.run` makes it live on an agent session.
        self.masters = InMemoryCoordinatorMasters()
        self.requests = Requests(
            self.store,
            self.coordinators,
            self.conversations,
            self.parts.places,
            self.tasks,
            lambda: self.now,
            masters=self.masters,
            approvers=approvers,
        )
        self.talk = Masters(
            self.requests,
            self.masters,
            self.conversations,
            self.coordinators,
            lambda: self.now,
        )

    async def ask(self, task_id=None, steps=OFF_THEN_DONE, reason=WHY, place=WEB_PLACE):
        request, _ = await self.requests.ask(
            place, self.done if task_id is None else task_id, steps, reason
        )
        return request

    async def chat(self, key=WEB):
        return [
            (e.kind, e.text, e.task_id, e.request)
            for e in (await self.conversations.page(key))[0]
        ]

    async def full_chat(self, key=WEB):
        """Its chat with each entry's request and Master fields."""
        return [
            (e.kind, e.text, e.task_id, e.request, e.master)
            for e in (await self.conversations.page(key))[0]
        ]

    async def woken(self, key=WEB):
        await self.requests.settled()
        await self.talk.settled()
        await self.coordinators.settled()
        return [r.text for r in await self.parts.reasons.pending(key)]


@pytest.fixture
async def desk():
    desk = Desk()
    yield desk
    await desk.coordinators.close()


# Asking


async def test_a_request_is_kept_open_logged_in_the_chat_and_wakes_no_one(desk):
    request = await desk.ask()

    assert (request.state, request.key, request.task_id, request.reason) == (
        RequestState.OPEN,
        WEB,
        desk.done,
        WHY,
    )
    assert request.steps == (
        Step(StepKind.LANDING_OFF),
        Step(StepKind.MOVE, "done", "Done"),
    )
    assert (request.stage, request.changed_at) == (
        "done",
        desk.tasks.tasks[desk.done].changed_at,
    )
    assert await desk.requests.open() == [request]
    assert await desk.chat() == [
        (
            EntryKind.REQUEST,
            f"Asks to turn landing off, then move it to Done on #{desk.done}: {WHY}",
            desk.done,
            RequestOutcome(request.id, ("landing:off", "move:done"), "open", 0, WHY),
        )
    ]
    assert desk.parts.launcher.launches == [] and await desk.woken() == []
    assert desk.tasks.done == []


async def test_an_open_request_counts_for_the_owner_but_is_no_open_item(desk):
    await desk.ask()

    counts = await desk.conversations.counts(WEB)

    assert (counts.requests, counts.open_items, counts.unread) == (1, 0, 1)
    [(_state, overview)] = [
        (s, c)
        for s, c in await desk.conversations.overview(person="ann")
        if s.key == WEB
    ]
    assert (overview.requests, overview.open_items) == (1, 0)
    # A board build counts them from the open ones it read already.
    desk.store.open_counts = None  # never read again
    [read] = [
        c
        for s, c in await desk.conversations.overview("ann", await desk.requests.open())
        if s.key == WEB
    ]
    assert read.requests == 1


async def test_every_step_kind_and_a_column_by_its_label(desk):
    request = await desk.ask(desk.review, ["lift-hold", "LANDING:ON", "move:Done"])

    assert [str(s) for s in request.steps] == ["lift-hold", "landing:on", "move:done"]
    assert request.says == "lift its hold, then turn landing on, then move it to Done"
    assert [str(s) for s in (await desk.ask(desk.done, ["land"])).steps] == ["land"]


async def test_a_workspace_s_coordinator_asks_on_any_project_of_its_workspace(desk):
    request = await desk.ask(desk.elsewhere, ["move:ready"], place=ACME_PLACE)

    assert request.key == ACME
    assert [e[0] for e in await desk.chat(ACME)] == [EntryKind.REQUEST]


@pytest.mark.parametrize(
    "step", ["discard", "delete", "archive", "merge", "settings", "Merge:main"]
)
async def test_what_no_request_holds_is_refused_by_name(desk, step):
    with pytest.raises(Forbidden, match="no request holds"):
        await desk.ask(steps=["landing:off", step])
    assert await desk.requests.open() == []


@pytest.mark.parametrize(
    ("steps", "match"),
    [
        (["unarchive"], "There is no step 'unarchive'"),
        (["landing:maybe"], "There is no step"),
        (["move"], "names its column"),
        (["move:"], "names its column"),
        (["move:nowhere"], "has no column 'nowhere'"),
        ([], "1 to 3 steps"),
        (["land", "land", "land", "land"], "1 to 3 steps"),
        ([""], "A step is one of"),
        ([7], "A step is one of"),
    ],
)
async def test_an_unknown_step_or_too_many_is_refused(desk, steps, match):
    with pytest.raises(InvalidRequest, match=match):
        await desk.ask(steps=steps)
    assert await desk.requests.open() == []


async def test_a_reason_is_needed_and_kept_short(desk):
    with pytest.raises(
        InvalidRequest, match="your diagnosis and what each step will do"
    ):
        await desk.ask(reason="  ")
    with pytest.raises(InvalidRequest, match="4,000"):
        await desk.ask(reason="x" * (MAX_REQUEST_REASON + 1))


async def test_a_task_outside_its_scope_archived_or_gone_is_refused(desk):
    with pytest.raises(OutOfScope, match="outside your scope"):
        await desk.ask(desk.elsewhere)
    with pytest.raises(InvalidRequest, match="archived"):
        await desk.ask(desk.archived)
    with pytest.raises(InvalidRequest, match="No task #99"):
        await desk.ask(99)
    with pytest.raises(InvalidRequest, match="task number"):
        await desk.ask("44")
    assert await desk.requests.open() == []


async def test_a_second_request_on_a_task_replaces_the_first(desk):
    first = await desk.ask(steps=["land"])

    second, replaced = await desk.requests.ask(WEB_PLACE, desk.done, OFF_THEN_DONE, WHY)

    assert (replaced.id, replaced.state, replaced.outcome) == (
        first.id,
        RequestState.REPLACED,
        f"replaced by request {second.id}",
    )
    assert await desk.requests.open() == [second]
    assert [(e[1], e[3].state) for e in await desk.chat()][1:] == [
        (
            f"Request {first.id} on #{desk.done} was replaced by request {second.id}.",
            "replaced",
        ),
        (
            f"Asks to turn landing off, then move it to Done on #{desk.done}: {WHY}",
            "open",
        ),
    ]


async def test_asking_again_settles_the_old_request_before_it_keeps_the_new_one(desk):
    """A stop between the two leaves the old one replaced and no new one: never two open on one task."""
    first = await desk.ask(steps=["land"])

    async def stopped(draft, at):
        raise RuntimeError("stopped")

    desk.store.add = stopped
    with pytest.raises(RuntimeError, match="stopped"):
        await desk.requests.ask(WEB_PLACE, desk.done, OFF_THEN_DONE, WHY)

    assert (await desk.store.get(first.id)).state is RequestState.REPLACED
    assert await desk.requests.open() == []


async def test_another_coordinator_s_open_request_on_the_task_refuses_a_new_one(desk):
    theirs = await desk.ask(place=ACME_PLACE)

    with pytest.raises(
        RequestRefused, match=f"request {theirs.id} of another coordinator open"
    ):
        await desk.ask()
    assert await desk.requests.open() == [theirs]


async def test_the_eleventh_open_request_is_refused_but_a_replacement_isn_t(desk):
    tasks = [desk.tasks.add(3, owner_id="ann") for _ in range(MAX_OPEN_REQUESTS)]
    for task_id in tasks:
        await desk.ask(task_id, ["land"])

    with pytest.raises(RequestRefused, match="10 requests open"):
        await desk.ask(desk.review, ["land"])

    replaced = await desk.ask(tasks[0], ["lift-hold"])
    assert (
        len(await desk.requests.open(WEB)) == MAX_OPEN_REQUESTS
        and replaced.task_id == tasks[0]
    )
    await desk.ask(
        desk.review, ["land"], place=ACME_PLACE
    )  # another coordinator's count is its own


# Approving


async def test_approve_turns_landing_off_and_leaves_it_in_done_without_landing(desk):
    """A task in Done whose landing failed."""
    request = await desk.ask()

    approved = await desk.requests.approve(request.id, by=ANN)

    assert (approved.state, approved.ran) == (RequestState.APPROVED, 2)
    assert approved.outcome == "Turned landing off; it was in Done already."
    assert desk.tasks.done == [("choose_landing", desk.done, False)]
    assert desk.tasks.landed == []
    assert await desk.requests.open() == []
    [note] = desk.tasks.notes[desk.done]
    assert note == (
        "work",
        (
            f"Ann approved the acme/web coordinator's request {request.id} (turn landing off, then move it to Done): "
            f"Turned landing off; it was in Done already.\n\nIts reason: {WHY}"
        ),
    )
    entry = (await desk.chat())[-1]
    assert entry[1] == (
        f"Request {request.id} on #{desk.done} (turn landing off, then move it to Done): your person approved it. "
        "Turned landing off; it was in Done already."
    )
    assert entry[3] == RequestOutcome(
        request.id,
        ("landing:off", "move:done"),
        "approved",
        2,
        approved.outcome,
        by_you=True,
    )
    assert await desk.woken() == [
        (
            f"Your person approved your request {request.id} on #{desk.done} (turn landing off, then move it to Done). "
            "Turned landing off; it was in Done already."
        )
    ]


async def test_approve_runs_each_step_in_order_through_the_owner_s_paths(desk):
    request = await desk.ask(desk.review, ["landing:off", "move:done"])

    approved = await desk.requests.approve(request.id, by=ANN)

    assert desk.tasks.done == [
        ("choose_landing", desk.review, False),
        ("move", desk.review, "done"),
    ]
    assert approved.outcome == "Turned landing off; moved it from Review to Done."


async def test_land_and_a_hold_lifted(desk):
    desk.tasks.change(desk.done, held="Landing failed 3 times.")
    request = await desk.ask(steps=["lift-hold", "land"])

    approved = await desk.requests.approve(request.id, by=ANN)

    assert approved.outcome == "Lifted its hold; landing started."
    assert desk.tasks.landed == [desk.done]


async def test_steps_with_nothing_to_do_say_so(desk):
    desk.tasks.change(desk.review, lands=False)
    request = await desk.ask(desk.review, ["lift-hold", "landing:off", "move:review"])

    approved = await desk.requests.approve(request.id, by=ANN)

    assert approved.state is RequestState.APPROVED
    assert (
        approved.outcome
        == "Nothing held it; landing was off already; it was in Review already."
    )
    assert desk.tasks.done == []


async def test_a_step_refused_stops_the_rest_and_says_which_ran(desk):
    request = await desk.ask(desk.review, ["landing:off", "move:done", "land"])
    desk.tasks.refuse["move"] = "Only a landing agent may move it there."

    failed = await desk.requests.approve(request.id, by=ANN)

    assert (failed.state, failed.ran) == (RequestState.FAILED, 1)
    assert failed.outcome == (
        "Step 2 (move it to Done) was refused: Only a landing agent may move it there. Ran: turned landing off. "
        "Not run: land it."
    )
    assert desk.tasks.done == [("choose_landing", desk.review, False)]
    assert desk.tasks.notes[desk.review][0][1].startswith(
        f"Ann approved the acme/web coordinator's request {request.id}"
    )
    assert (await desk.chat())[-1][3].state == "failed"
    assert await desk.woken() == [
        (
            f"Your person approved your request {request.id} on #{desk.review} (turn landing off, then move it to Done, then "
            f"land it), and it failed. {failed.outcome}"
        )
    ]


async def test_a_first_step_refused_runs_nothing(desk):
    request = await desk.ask(steps=["land"])
    desk.tasks.refuse["land"] = "Its work is discarded already."

    failed = await desk.requests.approve(request.id, by=ANN)

    assert (
        failed.outcome
        == "Step 1 (land it) was refused: Its work is discarded already. Nothing ran."
    )
    assert failed.ran == 0


async def test_a_hold_lifting_wouldn_t_clear_is_refused_before_anything_is_saved(desk):
    desk.tasks.change(desk.review, held="Sent back 0 times.")
    desk.tasks.stays_held = True
    request = await desk.ask(desk.review, ["landing:off", "lift-hold", "move:done"])

    failed = await desk.requests.approve(request.id, by=ANN)

    assert (failed.state, failed.ran) == (RequestState.FAILED, 1)
    assert failed.outcome == (
        f"Step 2 (lift its hold) was refused: Task {desk.review} would stay held: Sent back 0 times. Ran: turned landing off. "
        "Not run: move it to Done."
    )
    assert desk.tasks.done == [("choose_landing", desk.review, False)]


# Stale


async def test_a_task_moved_since_it_was_asked_goes_stale_and_nothing_runs(desk):
    request = await desk.ask()
    desk.tasks.change(desk.done, stage="in_progress")

    stale = await desk.requests.approve(request.id, by=ANN)

    assert (stale.state, stale.ran) == (RequestState.STALE, 0)
    assert (
        stale.outcome
        == f"#{desk.done} moved from Done to In progress since it was asked"
    )
    assert desk.tasks.done == [] and desk.done not in desk.tasks.notes
    assert (await desk.chat())[-1][1] == (
        f"Request {request.id} on #{desk.done} (turn landing off, then move it to Done) went stale: {stale.outcome}. "
        "Nothing ran."
    )
    assert await desk.woken() == [
        (
            f"Your request {request.id} on #{desk.done} (turn landing off, then move it to Done) went stale: {stale.outcome}. "
            "Nothing ran. Ask again if it is still needed."
        )
    ]


async def test_a_task_changed_in_place_goes_stale_too(desk):
    request = await desk.ask()
    desk.tasks.change(desk.done)

    stale = await desk.requests.approve(request.id, by=ANN)

    assert stale.state is RequestState.STALE
    assert (
        stale.outcome
        == f"#{desk.done} changed since it was asked (its last change: 2026-11-16 09:01 UTC)"
    )


async def test_a_task_archived_or_gone_goes_stale_on_approve(desk):
    first = await desk.ask()
    second = await desk.ask(desk.review, ["land"])
    desk.tasks.change(desk.done, archived=True)
    del desk.tasks.tasks[desk.review]

    assert (
        await desk.requests.approve(first.id, by=ANN)
    ).outcome == f"#{desk.done} was archived"
    assert (
        await desk.requests.approve(second.id, by=ANN)
    ).outcome == f"#{desk.review} is gone"
    assert desk.tasks.done == []


async def test_the_tick_makes_requests_on_tasks_archived_or_gone_stale(desk):
    first = await desk.ask()
    second = await desk.ask(desk.review, ["land"])
    third = await desk.ask(desk.tasks.add(3, owner_id="ann"), ["land"])
    desk.tasks.change(desk.done, archived=True)
    del desk.tasks.tasks[desk.review]

    await desk.requests.tick()

    assert [r.id for r in await desk.requests.open()] == [third.id]
    assert (await desk.store.get(first.id)).outcome == f"#{desk.done} was archived"
    assert (await desk.store.get(second.id)).state is RequestState.STALE
    assert len(await desk.woken()) == 2


async def test_the_loop_runs_the_tick_until_closed():
    desk = Desk()
    desk.requests = Requests(
        desk.store,
        desk.coordinators,
        desk.conversations,
        desk.parts.places,
        desk.tasks,
        lambda: desk.now,
        every=0.01,
    )
    request = await desk.ask()
    desk.tasks.change(desk.done, archived=True)

    await desk.requests.start()
    for _ in range(100):
        if (await desk.store.get(request.id)).state is RequestState.STALE:
            break
        await asyncio.sleep(0.01)
    await desk.requests.close()
    await desk.coordinators.close()

    assert (await desk.store.get(request.id)).state is RequestState.STALE


# Declining


async def test_decline_runs_nothing_and_wakes_it_with_the_reason(desk):
    request = await desk.ask()

    declined = await desk.requests.decline(
        request.id, "  I'll merge pull request 1444 first.  ", by=ANN
    )

    assert (declined.state, declined.outcome) == (
        RequestState.DECLINED,
        "I'll merge pull request 1444 first.",
    )
    assert desk.tasks.done == [] and desk.done not in desk.tasks.notes
    assert (await desk.chat())[-1][1] == (
        f"Request {request.id} on #{desk.done} (turn landing off, then move it to Done): your person declined it: "
        "I'll merge pull request 1444 first."
    )
    assert await desk.woken() == [
        (
            f"Your person declined your request {request.id} on #{desk.done} (turn landing off, then move it to Done): "
            "I'll merge pull request 1444 first."
        )
    ]
    [queued] = await desk.parts.reasons.pending(WEB)
    assert (queued.task_id, queued.message) == (
        desk.done,
        False,
    )  # about its task, which orders it


async def test_decline_without_a_reason_says_so(desk):
    request = await desk.ask()

    declined = await desk.requests.decline(request.id, by=ANN)

    assert declined.outcome == ""
    assert (await desk.woken())[0].endswith(
        "(turn landing off, then move it to Done), giving no reason."
    )
    with pytest.raises(InvalidRequest, match="4,000"):
        await desk.requests.decline(
            (await desk.ask(desk.review, ["land"])).id, "x" * 4_001, by=ANN
        )


# From a thread


async def test_a_thread_s_request_is_logged_in_the_thread_and_its_outcome_goes_to_the_main_session_when_it_can_t_take_it(
    desk,
):
    request, _ = await desk.requests.ask(
        WEB_PLACE, desk.done, OFF_THEN_DONE, WHY, thread=7
    )

    assert request.thread_id == 7
    assert await desk.chat() == []  # the main chat has nothing of it
    in_thread = (await desk.conversations.page(WEB, thread=7))[0]
    assert [(e.kind, e.thread_id) for e in in_thread] == [(EntryKind.REQUEST, 7)]

    await desk.requests.decline(request.id, "Not now.", by=ANN)

    assert [e.kind for e in (await desk.conversations.page(WEB, thread=7))[0]] == [
        EntryKind.REQUEST
    ] * 2
    # This desk keeps no thread 7: its coordinator's main session takes the outcome, told which thread asked.
    assert await desk.woken() == [
        (
            f"Thread 7 asked this, and can't take its outcome now. Your person declined your request {request.id} on "
            f"#{desk.done} (turn landing off, then move it to Done): Not now."
        )
    ]
    # Its main chat logs the outcome too, naming the thread, where the session it woke acts on it.
    [(kind, text, task_id, outcome)] = await desk.chat()
    assert (kind, task_id, outcome.state) == (EntryKind.REQUEST, desk.done, "declined")
    assert text == (
        f"Thread 7 asked this, and can't take its outcome now. Request {request.id} on #{desk.done} (turn landing off, "
        "then move it to Done): your person declined it: Not now."
    )


@pytest.mark.parametrize(
    ("first", "then", "said"),
    [(None, 7, "your main session"), (7, None, "thread 7"), (7, 8, "thread 7")],
)
async def test_one_chat_s_request_is_never_replaced_by_another_chat_of_the_same_coordinator(
    desk, first, then, said
):
    """the main session and each thread wait for their own request's outcome, which a replacement wouldn't bring."""
    held, _ = await desk.requests.ask(
        WEB_PLACE, desk.done, OFF_THEN_DONE, WHY, thread=first
    )

    with pytest.raises(
        RequestRefused,
        match=f"#{desk.done} has request {held.id} open from {said}: one open request per task",
    ):
        await desk.requests.ask(WEB_PLACE, desk.done, ["land"], "Mine.", thread=then)

    assert [r.id for r in await desk.requests.open()] == [held.id]
    again, replaced = await desk.requests.ask(
        WEB_PLACE, desk.done, ["land"], "Mine again.", thread=first
    )
    assert (
        replaced.id == held.id and again.thread_id == first
    )  # its own chat still replaces its own


# Settled once


async def test_a_settled_request_is_refused_and_an_unknown_one_not_found(desk):
    request = await desk.ask()
    await desk.requests.approve(request.id, by=ANN)

    with pytest.raises(
        RequestRefused, match=f"Request {request.id} was approved already"
    ):
        await desk.requests.approve(request.id, by=ANN)
    with pytest.raises(RequestRefused, match="was approved already"):
        await desk.requests.decline(request.id, by=ANN)
    with pytest.raises(RequestNotFound):
        await desk.requests.approve(99, by=ANN)
    assert desk.tasks.done == [("choose_landing", desk.done, False)]


async def test_two_approves_at_once_run_the_steps_once(desk):
    request = await desk.ask(desk.review, ["move:done"])

    results = await asyncio.gather(
        desk.requests.approve(request.id, by=ANN),
        desk.requests.approve(request.id, by=ANN),
        return_exceptions=True,
    )

    assert sum(isinstance(r, RequestRefused) for r in results) == 1
    assert desk.tasks.done == [("move", desk.review, "done")]


async def test_a_coordinator_switched_off_doesn_t_stop_the_owner_s_approval():
    desk = Desk(CoordinatorConfig(WEB, enabled=True))
    request = await desk.ask()
    await desk.parts.store.save_config(CoordinatorConfig(WEB, enabled=False))

    approved = await desk.requests.approve(request.id, by=ANN)

    assert approved.state is RequestState.APPROVED
    assert (await desk.chat())[-1][3].state == "approved"
    assert (
        await desk.woken() == []
    )  # switched off: not woken, and no "off" error shown for it
    assert (await desk.coordinators.state(WEB)).error is None
    await desk.coordinators.close()


async def test_the_chat_keeps_the_settling_when_the_note_fails(desk):
    request = await desk.ask()
    desk.tasks.refuse["note"] = "No task."

    approved = await desk.requests.approve(request.id, by=ANN)

    assert approved.state is RequestState.APPROVED
    assert (await desk.chat())[-1][3].state == "approved"


async def test_requests_are_open_in_time_order(desk):
    first = await desk.ask()
    desk.now += timedelta(minutes=1)
    second = await desk.ask(desk.review, ["land"], place=ACME_PLACE)

    assert await desk.requests.open() == [first, second]
    assert await desk.requests.open(ACME) == [second]
    assert await desk.requests.open_counts([WEB, ACME]) == {WEB: 1, ACME: 1}
    assert await desk.requests.get(first.id) == first


async def test_the_top_coordinator_asks_on_any_project_and_is_named_by_its_label(desk):
    """organisation coordinator, "Organisation coordinator", has every project of every workspace in its scope."""
    request = await desk.ask(desk.elsewhere, ["landing:off"], place=ORG_PLACE)

    approved = await desk.requests.approve(request.id, by=ANN)

    assert (request.key, approved.state) == (ORG, RequestState.APPROVED)
    assert desk.tasks.notes[desk.elsewhere][0][1].startswith(
        f"Ann approved the organisation coordinator's request {request.id} "
    )
    assert [e[3].state for e in await desk.chat(ORG)] == ["open", "approved"]


# The check and the change in one operation (review round 1)


async def test_a_task_moved_between_the_check_and_the_first_change_goes_stale_and_nothing_changes(
    desk,
):
    request = await desk.ask(desk.review, ["landing:off", "move:done"])
    desk.tasks.meanwhile["choose_landing"] = lambda: desk.tasks.change(
        desk.review, stage="in_progress"
    )

    stale = await desk.requests.approve(request.id, by=ANN)

    assert (stale.state, stale.ran) == (RequestState.STALE, 0)
    assert (
        stale.outcome
        == f"#{desk.review} moved from Review to In progress since it was asked"
    )
    assert desk.tasks.done == [] and desk.review not in desk.tasks.notes
    assert (await desk.chat())[-1][3].state == "stale"


async def test_a_task_saved_between_the_check_and_the_first_change_goes_stale(desk):
    request = await desk.ask(desk.review, ["move:done"])
    desk.tasks.meanwhile["move"] = lambda: desk.tasks.change(desk.review)

    stale = await desk.requests.approve(request.id, by=ANN)

    assert (
        stale.state is RequestState.STALE
        and "changed since it was asked" in stale.outcome
    )
    assert desk.tasks.done == []


async def test_no_op_steps_first_leave_the_first_change_expecting_the_task_as_asked(
    desk,
):
    request = await desk.ask(
        desk.review, ["lift-hold", "move:done"]
    )  # nothing holds it: the move checks as asked
    desk.tasks.meanwhile["move"] = lambda: desk.tasks.change(desk.review)

    assert (await desk.requests.approve(request.id, by=ANN)).state is RequestState.STALE


async def test_a_task_moved_after_a_step_ran_fails_the_rest_saying_which_ran(desk):
    request = await desk.ask(desk.review, ["landing:off", "move:done"])
    desk.tasks.meanwhile["move"] = lambda: desk.tasks.change(
        desk.review, stage="security"
    )

    failed = await desk.requests.approve(request.id, by=ANN)

    assert (failed.state, failed.ran) == (RequestState.FAILED, 1)
    assert failed.outcome == (
        f"Step 2 (move it to Done) wasn't run: #{desk.review} moved from Review to Security since it was asked. "
        "Ran: turned landing off."
    )
    assert desk.tasks.done == [("choose_landing", desk.review, False)]


async def test_a_later_step_expects_the_column_the_steps_left_it_in_not_its_last_change(
    desk,
):
    """Its own steps' effects (agents starting in a column it entered) may save the task again."""
    request = await desk.ask(desk.review, ["move:done", "landing:off"])
    desk.tasks.meanwhile["choose_landing"] = lambda: desk.tasks.change(desk.review)

    approved = await desk.requests.approve(request.id, by=ANN)

    assert approved.state is RequestState.APPROVED
    assert desk.tasks.done == [
        ("move", desk.review, "done"),
        ("choose_landing", desk.review, False),
    ]


# Any error of a step ends the request (review round 1)


async def test_an_unexpected_error_after_a_step_ran_ends_it_failed_with_what_ran(
    desk, caplog
):
    request = await desk.ask(desk.review, ["landing:off", "move:done"])
    desk.tasks.fail["move"] = RuntimeError("database is locked")

    failed = await desk.requests.approve(request.id, by=ANN)

    assert (failed.state, failed.ran) == (RequestState.FAILED, 1)
    assert (
        failed.outcome
        == "Step 2 (move it to Done) failed: database is locked. Ran: turned landing off."
    )
    assert desk.tasks.notes[desk.review][0][1].startswith(
        f"Ann approved the acme/web coordinator's request {request.id}"
    )
    assert (await desk.chat())[-1][3].state == "failed"
    assert len(await desk.woken()) == 1
    assert "step 2 of request" in caplog.text and "database is locked" in caplog.text
    with pytest.raises(RequestRefused, match=r"was approved \(and failed\) already"):
        await desk.requests.approve(request.id, by=ANN)


async def test_an_error_with_no_message_is_named_by_its_type(desk):
    request = await desk.ask(desk.done, ["land"])
    desk.tasks.fail["land"] = KeyError()

    failed = await desk.requests.approve(request.id, by=ANN)

    assert failed.outcome == "Step 1 (land it) failed: KeyError. Nothing ran."


# A move that lands by itself, then `land` (review round 1)


@pytest.mark.parametrize(
    "steps",
    [
        ["move:done", "land"],
        ["landing:on", "move:done", "land"],
        ["move:done", "lift-hold", "land"],
    ],
)
async def test_land_after_a_move_into_the_column_that_lands_with_landing_on_is_refused(
    desk, steps
):
    with pytest.raises(
        InvalidRequest, match="lands it by itself: drop the `land` step"
    ):
        await desk.ask(desk.review, steps)
    assert await desk.requests.open() == []


@pytest.mark.parametrize(
    ("task", "steps"),
    [
        ("done", ["move:done", "land"]),  # in Done already: it enters nothing
        ("review", ["move:done", "landing:off"]),
        (
            "review_off",
            ["move:done", "landing:on", "land"],
        ),  # entered with landing off: it lands when you say so
    ],
)
async def test_land_where_nothing_lands_by_itself_is_asked(desk, task, steps):
    if task == "review_off":
        desk.tasks.change(desk.review, lands=False)
    await desk.ask(desk.done if task == "done" else desk.review, steps)


# Asking reads the task under the lock (review round 1)


async def test_an_ask_during_an_approve_on_the_task_keeps_the_task_as_the_approve_left_it(
    desk,
):
    first = await desk.ask(desk.review, ["move:done"])
    entered = asyncio.Event()
    release = asyncio.Event()
    move = desk.tasks.move

    async def slow_move(*args, **kwargs):  # `by`, who approved, comes by name
        entered.set()
        await release.wait()
        await move(*args, **kwargs)

    desk.tasks.move = slow_move
    approving = asyncio.create_task(desk.requests.approve(first.id, by=ANN))
    await entered.wait()
    asking = asyncio.create_task(desk.ask(desk.review, ["landing:off"]))
    await asyncio.sleep(0.01)
    release.set()
    await approving

    second = await asking

    task = desk.tasks.tasks[desk.review]
    assert (second.stage, second.changed_at) == ("done", task.changed_at)
    assert (
        await desk.requests.approve(second.id, by=ANN)
    ).state is RequestState.APPROVED


# The person's click doesn't wait on a coordinator's start (review round 1)


@pytest.mark.alone
async def test_settling_doesn_t_wait_for_the_coordinator_to_take_the_outcome(desk):
    started = asyncio.Event()
    finish = asyncio.Event()

    async def slow_wake(key, text, task_id=None, message=False):
        started.set()
        await finish.wait()

    desk.coordinators.wake = slow_wake
    request = await desk.ask()

    declined = await asyncio.wait_for(
        desk.requests.decline(request.id, "No.", by=ANN), 1
    )

    assert declined.state is RequestState.DECLINED
    await started.wait()
    finish.set()
    await desk.requests.settled()
    await desk.requests.close()


# Final review, round 1


@pytest.mark.alone
async def test_settled_returns_once_every_wake_is_done_even_before_it_leaves_the_set(
    desk,
):
    request = await desk.ask()
    await desk.requests.decline(request.id, by=ANN)
    # Done, but still in the set: as a finished wake is until its discard callback runs.
    finished = asyncio.get_running_loop().create_future()
    finished.set_result(None)
    desk.requests._waking.add(finished)

    await asyncio.wait_for(desk.requests.settled(), 1)


@pytest.mark.alone
async def test_a_slow_approve_holds_up_only_its_own_task(desk):
    slow = await desk.ask(desk.review, ["move:done"])
    other = await desk.ask(desk.done, ["landing:off"])
    entered = asyncio.Event()
    release = asyncio.Event()
    move = desk.tasks.move

    async def slow_move(*args, **kwargs):  # `by`, who approved, comes by name
        entered.set()
        await release.wait()
        await move(*args, **kwargs)

    desk.tasks.move = slow_move
    approving = asyncio.create_task(desk.requests.approve(slow.id, by=ANN))
    await entered.wait()

    # Another task's request is asked, approved and declined meanwhile, and the tick runs.
    third = await asyncio.wait_for(
        desk.ask(desk.tasks.add(3, owner_id="ann"), ["land"]), 1
    )
    assert (
        await asyncio.wait_for(desk.requests.approve(other.id, by=ANN), 1)
    ).state is RequestState.APPROVED
    assert (
        await asyncio.wait_for(desk.requests.decline(third.id, by=ANN), 1)
    ).state is RequestState.DECLINED
    await asyncio.wait_for(desk.requests.tick(), 1)
    assert not approving.done()

    release.set()
    assert (await approving).state is RequestState.APPROVED


async def test_the_tick_keeps_a_request_open_when_its_task_is_unarchived_meanwhile(
    desk,
):
    request = await desk.ask()
    desk.tasks.change(desk.done, archived=True)
    read = desk.tasks.task
    reads = 0

    async def unarchived_after_the_first_read(task_id):
        nonlocal reads
        reads += 1
        found = await read(task_id)
        if reads == 1:
            desk.tasks.change(desk.done, archived=False)
        return found

    desk.tasks.task = unarchived_after_the_first_read
    await desk.requests.tick()

    assert [r.id for r in await desk.requests.open()] == [request.id]


async def test_the_owner_s_own_settling_isn_t_unread_but_a_tick_s_is(desk):
    approved, declined, gone = (
        await desk.ask(),
        await desk.ask(desk.review, ["land"]),
        await desk.ask(desk.tasks.add(3, owner_id="ann"), ["land"]),
    )
    entries = (await desk.conversations.page(WEB))[0]
    await desk.conversations.mark_read(WEB, entries[-1].id, "ann")

    await desk.requests.approve(approved.id, by=ANN)
    await desk.requests.decline(declined.id, "No.", by=ANN)
    assert (await desk.conversations.counts(WEB)).unread == 0

    desk.tasks.change(gone.task_id, archived=True)
    await desk.requests.tick()
    assert (await desk.conversations.counts(WEB)).unread == 1


# Who settles a request


def approvers(**rights) -> InMemoryRequestApprovers:
    """ann's rights as given (a step, or its kind: `land`, `move`, `landing`); Ada and Grace approve requests on
    project 3, and the organisation's (a task of project 4 there too)."""
    return InMemoryRequestApprovers(
        rights={"ann": set(rights.get("ann", ())), "user:5": {"*"}, "user:6": {"*"}},
        approvers={3: {"user:5", "user:6"}, 4: {"user:5"}},
    )


@pytest.fixture
async def shared():
    """A desk whose person ann may turn landing off and move tasks, but not land them."""
    desk = Desk(approvers=approvers(ann={"landing", "move"}))
    yield desk
    await desk.coordinators.close()


async def test_a_request_whose_every_step_its_person_may_do_is_theirs_alone(shared):
    asked = await shared.ask()  # turn landing off, then move it to Done

    who = await shared.requests.approvers(asked)
    assert (who.person, who.needs, who.others) == ("ann", (), frozenset())
    with pytest.raises(RequestRefused, match="ann's to settle"):
        await shared.requests.approve(asked.id, by=Actor("user:5", "Ada"))
    with pytest.raises(RequestRefused, match="ann's to settle"):
        await shared.requests.decline(asked.id, by=Actor("user:6", "Grace"))
    assert (
        await shared.requests.approve(asked.id, by=ANN)
    ).state is RequestState.APPROVED
    assert shared.tasks.by == [ANN] * len(shared.tasks.by) and shared.tasks.by


async def test_a_step_its_person_may_not_do_goes_to_the_project_s_request_approvers(
    shared,
):
    asked = await shared.ask(shared.done, ["land"])

    who = await shared.requests.approvers(asked)
    assert (who.needs, who.others) == (("land",), frozenset({"user:5", "user:6"}))
    with pytest.raises(RequestRefused, match="needs a right ann doesn't hold"):
        await shared.requests.approve(asked.id, by=ANN)
    with pytest.raises(RequestRefused, match="ann's to settle"):
        await shared.requests.approve(asked.id, by=Actor("user:7", "Eve"))
    # ann may still decline what she may not approve.
    declined = await shared.ask(shared.tasks.add(3, owner_id="ann"), ["land"])
    assert (
        await shared.requests.decline(declined.id, "No.", by=ANN)
    ).state is RequestState.DECLINED

    ada = Actor("user:5", "Ada")
    approved = await shared.requests.approve(asked.id, by=ada)
    assert (approved.state, approved.settled_by) == (RequestState.APPROVED, ada)
    assert shared.tasks.by == [ada]  # the step ran as Ada's, never as the coordinator's


async def test_a_request_nobody_could_approve_is_refused_when_it_is_asked():
    """ann may not land, and no one approves requests on project 3 nor in the organisation: the request would stay
    open until it goes stale. It is refused at once, and nothing is kept."""
    desk = Desk(approvers=InMemoryRequestApprovers(rights={"ann": {"move", "landing"}}))
    try:
        with pytest.raises(RequestRefused, match="no one approves requests"):
            await desk.ask(desk.done, ["land"])
        assert await desk.store.open() == []
        assert (await desk.ask()).state is RequestState.OPEN  # what ann may do
    finally:
        await desk.coordinators.close()


async def test_an_approved_request_s_steps_are_the_approver_s():
    """approving makes the steps as the approver's own move and landing would, so the task's history names them."""
    desk = Desk(approvers=approvers())
    ada = Actor("user:5", "Ada")
    asked = await desk.ask(desk.review, ["move:done"])

    assert (
        await desk.requests.approve(asked.id, by=ada)
    ).state is RequestState.APPROVED
    assert desk.tasks.by == [ada]
    await desk.coordinators.close()


async def test_a_move_over_a_gate_needs_the_right_to_approve_the_stage(shared):
    """As ann's own move to Done would: she may move tasks, not approve a stage. A move from Review to Done approves
    one on this workflow, and goes to the project's request approvers; a move that approves nothing is hers. With
    landing on, that move lands the task: the right to land stands for the approval of Done, not for a gate before."""
    ada = Actor("user:5", "Ada")
    over_done = frozenset({("review", "done")})
    lands = shared.tasks.add(3, "review", owner_id="ann", gates=over_done)
    asked = await shared.ask(lands, ["move:done"])
    assert (await shared.requests.approvers(asked)).needs == ("land",)
    shared.approvers.rights["ann"].add("land")
    assert (await shared.requests.approvers(asked)).needs == ()
    # Landing turned off first: nothing lands, so Done needs its approval again.
    off = await shared.ask(
        shared.tasks.add(3, "review", owner_id="ann", gates=over_done),
        ["landing:off", "move:done"],
    )
    assert (await shared.requests.approvers(off)).needs == ("approve:done",)
    shared.approvers.rights["ann"].discard("land")

    gated = shared.tasks.add(
        3, "review", owner_id="ann", gates=over_done, gates_beside_landing=over_done
    )
    asked = await shared.ask(gated, ["move:done"])

    who = await shared.requests.approvers(asked)
    # Done lands the task, with landing on: as her own move there would, it needs the right to land too.
    assert (who.needs, who.others) == (
        ("approve:done", "land"),
        frozenset({"user:5", "user:6"}),
    )
    with pytest.raises(RequestRefused, match="needs a right ann doesn't hold"):
        await shared.requests.approve(asked.id, by=ANN)
    assert (
        await shared.requests.approve(asked.id, by=ada)
    ).state is RequestState.APPROVED
    assert shared.tasks.tasks[gated].stage == "done" and shared.tasks.by == [ada]

    # Two steps: the second move leaves from where the first left it, and only it crosses the gate.
    two = shared.tasks.add(
        3,
        "in_progress",
        owner_id="ann",
        gates=over_done,
        gates_beside_landing=over_done,
    )
    asked = await shared.ask(two, ["move:review", "move:done"])
    assert (await shared.requests.approvers(asked)).needs == ("approve:done", "land")
    plain = await shared.ask(
        shared.tasks.add(3, "in_progress", owner_id="ann"), ["move:review"]
    )
    assert (await shared.requests.approvers(plain)).needs == ()


async def test_each_step_is_checked_for_its_approver_as_it_runs(shared):
    """Grace approves requests on project 3, but she no longer holds the right to land when she approves: the step is
    refused for her, and nothing runs."""
    asked = await shared.ask(shared.done, ["land"])
    shared.approvers.rights["user:6"] = set()
    grace = Actor("user:6", "Grace")

    settled = await shared.requests.approve(asked.id, by=grace)

    assert settled.state is RequestState.FAILED
    assert (
        "Grace doesn't hold the right it needs (land: the right to merge"
        in settled.outcome
    )
    assert shared.tasks.landed == [] and shared.tasks.done == []


async def test_a_step_is_checked_on_its_own_task_as_the_approver_s_own_action_is(
    shared,
):
    """Grace may land anywhere, but a Deny on this one task (`work:task/<id>`) refuses her own landing of it: the
    step checks that task's own resource too, so it runs nothing. Who may settle a request also reads its task."""
    asked = await shared.ask(shared.done, ["land"])
    shared.approvers.denied.add(("user:6", shared.done, "land"))
    grace = Actor("user:6", "Grace")

    settled = await shared.requests.approve(asked.id, by=grace)

    assert settled.state is RequestState.FAILED
    assert (
        "Grace doesn't hold the right it needs (land: the right to merge"
        in settled.outcome
    )
    assert shared.tasks.landed == []

    # The person's own right, denied on the task: the request needs an approver.
    shared.approvers.denied.add(("ann", shared.review, "move:done"))
    other = await shared.ask(shared.review, ["move:done"])
    assert (await shared.requests.approvers(other)).needs == ("move:done", "land")


async def test_who_settles_a_request_is_named_and_each_step_is_theirs():
    """When an approver other than its person settles it, the chat, the coordinator's wake text and the task's note
    name who approved or declined, and every step runs as theirs."""
    desk = Desk(approvers=approvers())
    ada, grace = Actor("user:5", "Ada"), Actor("user:6", "Grace")
    approved = await desk.ask()  # turn landing off, then move it to Done
    declined = await desk.ask(desk.review, ["land"])

    await desk.requests.approve(approved.id, by=ada)
    await desk.requests.decline(declined.id, "Not yet.", by=grace)

    assert desk.tasks.done and desk.tasks.by == [ada] * len(
        desk.tasks.done
    )  # each step that ran is hers
    assert desk.tasks.notes[desk.done][0][1].startswith(
        f"Ada approved the acme/web coordinator's request {approved.id}"
    )
    chat = [text for _, text, _, _ in await desk.chat()]
    assert any(
        text.startswith(f"Request {approved.id} on #{desk.done} (")
        and ": Ada approved it." in text
        for text in chat
    )
    assert any(text.endswith(": Grace declined it: Not yet.") for text in chat)
    woken = await desk.woken()
    assert any(
        text.startswith(f"Ada approved your request {approved.id}") for text in woken
    )
    assert any(
        text.startswith(f"Grace declined your request {declined.id}") for text in woken
    )
    await desk.coordinators.close()


# Follow-ups


async def test_approve_keeps_its_follow_ups_with_the_settle_and_marks_each_done(desk):
    request = await desk.ask()
    kept = []
    settle = desk.store.settle

    async def watched(*args, **kwargs):
        settled = await settle(*args, **kwargs)
        kept.append(settled.follow_ups)
        return settled

    desk.store.settle = watched

    await desk.requests.approve(request.id, by=ANN)
    await desk.woken()

    assert kept == [(FollowUp.NOTE, FollowUp.ENTRY, FollowUp.WAKE)]
    assert (await desk.store.get(request.id)).follow_ups == ()
    assert await desk.store.owed() == []


async def test_a_decline_owes_its_entry_and_its_wake_but_no_note(desk):
    request = await desk.ask()
    desk.log.add = None  # the chat refuses: its entry stays owed

    declined = await desk.requests.decline(request.id, "Not yet.", by=ANN)
    await desk.woken()

    assert (await desk.store.get(declined.id)).follow_ups == (FollowUp.ENTRY,)
    assert desk.done not in desk.tasks.notes


async def test_the_sweep_runs_what_a_stop_after_the_settle_left_once_its_lease_passed(
    desk,
):
    request = await desk.ask()
    ada = Actor("user:5", "Ada")
    owed = (FollowUp.NOTE, FollowUp.ENTRY, FollowUp.WAKE)
    # Settled, then stopped before any follow-up ran: a fresh process sweeps.
    await desk.store.settle(
        request.id, RequestState.APPROVED, desk.now, "Turned landing off.", 1, owed, ada
    )
    requests = Requests(
        desk.store,
        desk.coordinators,
        desk.conversations,
        desk.parts.places,
        desk.tasks,
        lambda: desk.now,
    )

    desk.now += timedelta(seconds=30)
    await requests.sweep()
    assert (
        desk.done not in desk.tasks.notes
    )  # within its lease: an approval in flight runs its own

    desk.now += timedelta(seconds=60)
    await requests.sweep()
    await requests.settled()
    await requests.sweep()  # nothing owed any more: nothing runs twice
    await requests.settled()

    [(signer, body)] = desk.tasks.notes[desk.done]
    assert signer == "work" and body.startswith(
        f"Ada approved the acme/web coordinator's request {request.id} "
    )
    assert [e[1] for e in await desk.chat()][-1].startswith(
        f"Request {request.id} on #{desk.done}"
    )
    assert [e[3].by_you for e in await desk.chat()][-1] is True
    assert await desk.woken() == [
        f"Ada approved your request {request.id} on #{desk.done} ({request.says}). Turned landing off."
    ]
    assert await desk.store.owed() == []


async def test_a_halted_coordinator_s_open_requests_go_stale_and_its_wake_waits(desk):
    """Its person may no longer have it act for them: the next tick settles each of its open requests stale, with the
    reason; nothing of them runs, and a halted coordinator is not woken by their outcome."""
    asked = await desk.ask()
    assert await desk.coordinators.halt(WEB, "It stopped: its person left.")
    await desk.requests.tick()

    stale = await desk.requests.get(asked.id)
    assert stale.state is RequestState.STALE
    assert (
        stale.outcome
        == "its coordinator stopped acting for its person: its person left"
    )
    assert await desk.requests.open(WEB) == []
    assert desk.tasks.done == [] and desk.tasks.landed == []


async def test_a_right_not_read_at_an_approval_decides_nothing(desk):
    """A read error of the person's right refuses this approval only: the request stays open, nothing runs, and the
    next approval, with the right read, runs it."""
    asked = await desk.ask()
    reads: list[str] = []

    async def rights(key) -> str | None:
        reads.append(str(key))
        if len(reads) == 1:
            raise RuntimeError("IAM did not answer")
        return None  # she still may

    desk.requests._rights = rights
    with pytest.raises(RightsUnread, match="still open"):
        await desk.requests.approve(asked.id, by=ANN)
    assert (await desk.requests.get(asked.id)).state is RequestState.OPEN
    assert desk.tasks.done == []

    approved = await desk.requests.approve(asked.id, by=ANN)
    assert approved.state is RequestState.APPROVED
    assert len(reads) == 2


async def test_an_approval_asks_the_right_of_the_coordinator_s_person_again(desk):
    """Between the role change and the next check of the rights, an approval finds the person may no longer have
    their coordinator act for them: the request goes stale, and its steps never run."""
    asked = await desk.ask()

    async def rights(key):
        return "its person has no role in its workspace or organisation any more"

    desk.requests._rights = rights
    settled = await desk.requests.approve(asked.id, by=ANN)
    assert settled.state is RequestState.STALE
    assert "no role in its workspace" in settled.outcome
    assert desk.tasks.done == [] and desk.tasks.landed == []
