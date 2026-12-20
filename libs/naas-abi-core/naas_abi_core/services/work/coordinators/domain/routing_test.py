import asyncio
import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_routed_waits import (
    InMemoryRoutedWaits,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_task_agents import (
    STANDARD as COLUMNS,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_task_agents import (
    InMemoryTaskAgents,
)
from naas_abi_core.services.work.coordinators.domain.conversations_test import (
    ALL_ON,
    Chat,
)
from naas_abi_core.services.work.coordinators.domain.coordinators_test import (
    ACME,
    API,
    ORG,
    WEB,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    MAX_REASON,
    CoordinatorConfig,
    CoordinatorSettings,
    EntryKind,
    InvalidRequest,
    RoutedWait,
    SessionView,
    StartRefused,
    TaskView,
)
from naas_abi_core.services.work.coordinators.domain.routing import (
    WaitRouting,
    _escalation,
)
from naas_abi_core.services.work.waits.adapters.secondary.in_memory_project_places import (
    InMemoryProjectPlaces,
)
from naas_abi_core.services.work.waits.adapters.secondary.in_memory_wait_facts import (
    InMemoryWaitFacts,
)
from naas_abi_core.services.work.waits.adapters.secondary.in_memory_wait_history import (
    InMemoryWaitHistory,
)
from naas_abi_core.services.work.waits.domain.models import (
    AgentFact,
    Facts,
    Hand,
    Holder,
    On,
    ProjectFact,
    ProjectPlace,
    Route,
    RunFact,
    TaskFact,
    Wait,
    WaitKind,
    WorkspacePlace,
)
from naas_abi_core.services.work.waits.domain.stats import days_of, range_stats
from naas_abi_core.services.work.waits.domain.waits import Waits
from naas_abi_core.services.work.waits.domain.waits_test import STANDARD

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 11, 13, 9, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)
WEB_HOLDS = Holder("project", 3, "Coordinator · acme/web", person="ann")
ACME_HOLDS = Holder("workspace", "w1", "Coordinator · acme", person="ann")
ORG_HOLDS = Holder("organisation", "o1", "Organisation coordinator", person="ann")
NO_ORG = tuple(config for config in ALL_ON if config.key != ORG)


def task_44() -> TaskView:
    builder = SessionView(
        "s7", "build", "Builder", "in_progress", "running", "session-7", owner="ann"
    )
    return TaskView(
        44,
        3,
        "Talking",
        "in_progress",
        COLUMNS,
        ("review",),
        (builder,),
        owner_id="ann",
    )


def blocked(
    task_id: int | None = 44, project_id: int = 3, since: datetime = T0, **changes
) -> Wait:
    return Wait(
        "agent:session-7",
        WaitKind.BLOCKED,
        task_id,
        project_id,
        "w1",
        since,
        "session-7",
        **{"person": "ann", "task_owner": "ann", **changes},
    )


def held(task_id: int = 44, since: datetime = T0) -> Wait:
    return Wait(
        f"task:{task_id}:held",
        WaitKind.HELD,
        task_id,
        3,
        "w1",
        since,
        person="ann",
        task_owner="ann",
    )


class Desk(Chat):
    """Coordinators over in-memory parts, their chats, and the routing of waits, on a clock of its own."""

    def __init__(self, *configs, settings: CoordinatorSettings | None = None) -> None:
        super().__init__(*configs)
        if settings is not None:
            self.parts.store._settings = settings
        self.now = T0 + MIN
        self.store = InMemoryRoutedWaits()
        self.tasks = InMemoryTaskAgents(
            [dataclasses.replace(task_44(), held="Sent back 3 times")]
        )
        self.rerouted = 0
        self.routing = self.router()

    def router(self) -> WaitRouting:
        routing = WaitRouting(
            self.coordinators,
            self.conversations,
            self.parts.places,
            self.store,
            self.tasks,
            clock=lambda: self.now,
            settle=0,
        )
        routing.on_reroute(self._rerouted)
        self.coordinators.on_change(routing.coordinators_changed)
        return routing

    def _rerouted(self) -> None:
        self.rerouted += 1

    async def settled(self) -> None:
        for _ in range(3):
            await self.routing.settled()
            await self.coordinators.settled()

    async def woke(self, key=WEB) -> list[str]:
        woken = [e for e in await self.entries(key) if e.kind is EntryKind.WOKE]
        assert all(e.task_id is not None for e in woken), (
            "a wait's wake is about its task"
        )
        return [e.text for e in woken]


@pytest.fixture
async def desk():
    desk = Desk()
    await desk.routing.start()
    yield desk
    await desk.routing.close()
    await desk.coordinators.close()


async def test_a_wait_in_a_project_with_its_coordinator_on_goes_to_it_and_wakes_it(
    desk,
):
    route = desk.routing.route(blocked())
    await desk.settled()

    assert route == Route(On.COORDINATOR, WEB_HOLDS)
    [woke] = await desk.woke()
    assert woke.startswith(
        '#44 "Talking" (web) waits on someone: an agent waits at an open request.'
    )
    assert "The inbox says: Builder (session-7) waits at an open request." in woke
    assert (
        "it reaches your person at 09:10 UTC" in woke
        and "coordinator_session(task=44)" in woke
    )
    assert [(r.task_id, r.message) for r in await desk.parts.reasons.pending(WEB)] == [
        (44, False)
    ]
    assert desk.parts.launcher.launches, "the coordinator starts"
    assert [(r.wait_id, r.holder, r.handed) for r in await desk.store.all()] == [
        ("agent:session-7", WEB, True)
    ]


async def test_a_task_s_own_wait_says_what_the_inbox_would(desk):
    desk.routing.route(held())
    await desk.settled()

    [woke] = await desk.woke()
    assert (
        "the task is held" in woke and "The inbox says: Held: Sent back 3 times" in woke
    )


async def test_a_landing_that_failed_wakes_its_coordinator_with_the_commands_that_resolve_it(
    desk,
):
    """Read why first, retry, reopen a closed pull request first, or escalate; no agent's request to answer."""
    desk.tasks.tasks[44] = dataclasses.replace(
        desk.tasks.tasks[44],
        landing_error="PR #41 was closed on the forge: reopen it there, then Retry.",
        held=None,
    )
    desk.routing.route(landing())
    await desk.settled()

    [woke] = await desk.woke()
    assert "The inbox says: Landing failed: PR #41 was closed on the forge" in woke
    assert woke.endswith(
        "Read why it failed with `coordinator_show(task=44)`. When a retry can clear it, run "
        "`coordinator_retry_landing(task=44)` (its pull request closed on the forge: "
        "`coordinator_reopen_pr(task=44)` first); else hand it up with "
        "`coordinator_escalate(task=44, why=...)`, saying why."
    )
    assert "coordinator_session(task=44)" not in woke


async def test_a_landing_held_at_its_refusal_limit_wakes_its_coordinator_saying_only_its_person_goes_on(
    desk,
):
    """A final column adds no held wait of its own, so the landing wait says it; a retry would be refused."""
    held = "Landing failed 3 times. The work service stopped starting agents on it: read why it failed and the notes, then Retry."
    desk.tasks.tasks[44] = dataclasses.replace(
        desk.tasks.tasks[44], landing_error="origin/main rejected the push.", held=held
    )
    desk.routing.route(landing())
    await desk.settled()

    [woke] = await desk.woke()
    assert woke.endswith(
        "#44 is held, a hold only your person lifts: only they go on. Read why with "
        "`coordinator_show(task=44)`, then hand it up with `coordinator_escalate(task=44, why=...)`: `why` "
        "says what you saw. Or leave it to your person."
    )
    assert "retry-landing" not in woke and "reopen-pr" not in woke


async def test_routing_the_same_wait_again_wakes_nobody_twice(desk):
    desk.routing.route(blocked())
    desk.routing.route(blocked())
    await desk.settled()

    assert desk.routing.route(blocked()).on is On.COORDINATOR
    assert len(await desk.woke()) == 1


async def test_a_wait_in_a_column_that_splits_stays_on_you(desk):
    assert desk.routing.route(blocked(split=True)) == Route()
    await desk.settled()
    assert await desk.woke() == [] and await desk.store.all() == []


async def test_a_coordinator_s_own_wait_stays_on_you(desk):
    own = Wait(
        "agent:session-7",
        WaitKind.BLOCKED,
        None,
        3,
        "w1",
        T0,
        "session-7",
        coordinator=True,
        person="ann",
        task_owner="ann",
    )

    assert desk.routing.route(own) == Route()


async def test_an_agent_on_no_task_stays_on_you(desk):
    assert desk.routing.route(blocked(task_id=None)) == Route()


async def test_a_wait_whose_coordinator_is_off_stays_on_you():
    desk = Desk(CoordinatorConfig(API, enabled=True))
    await desk.routing.start()

    assert desk.routing.route(blocked()) == Route()
    await desk.settled()
    assert desk.parts.launcher.launches == []


async def test_a_wait_open_longer_than_the_timeout_before_its_coordinator_was_on_is_plainly_yours(
    desk,
):
    desk.now = T0 + 10 * MIN

    assert desk.routing.route(blocked()) == Route()


async def test_a_coordinator_that_refuses_to_start_hands_the_wait_to_you_at_once(
    monkeypatch,
):
    desk = Desk(*ALL_ON)

    async def refused(*args, **kwargs):
        raise StartRefused("The agent session service refused the start.")

    monkeypatch.setattr(desk.conversations, "wake", refused)
    await desk.routing.start()

    assert desk.routing.route(blocked()).on is On.COORDINATOR
    await desk.settled()

    route = desk.routing.route(blocked())
    assert route.on is On.YOU and route.holder == WEB_HOLDS
    assert (
        route.why
        == "Coordinator · acme/web can't start: The agent session service refused the start."
    )
    assert desk.rerouted >= 1


async def test_a_coordinator_that_fails_to_start_hands_its_waits_to_you():
    desk = Desk(*ALL_ON)
    desk.parts.launcher.failure = "the sandbox refused the session"
    await desk.routing.start()

    desk.routing.route(blocked())
    await desk.settled()

    route = desk.routing.route(blocked())
    assert route.on is On.YOU
    assert (
        route.why
        == "Coordinator · acme/web couldn't start: the sandbox refused the session"
    )


async def test_a_coordinator_switched_off_hands_its_waits_to_you(desk):
    desk.routing.route(blocked())
    await desk.settled()
    before = desk.rerouted

    await desk.coordinators.configure(CoordinatorConfig(WEB, enabled=False), by="ann")
    await desk.settled()

    assert desk.rerouted > before, "the waits are read again"
    assert desk.routing.route(blocked()) == Route(
        On.YOU, WEB_HOLDS, why="Coordinator · acme/web is off."
    )


async def test_a_stop_the_service_does_not_answer_leaves_the_waits_it_holds_with_it(
    desk,
):
    desk.routing.route(blocked())
    await desk.settled()
    desk.parts.launcher.answers = False

    with pytest.raises(StartRefused, match="did not answer"):
        await desk.coordinators.stop(WEB, "ann")
    await desk.settled()

    assert desk.routing.route(blocked()) == Route(On.COORDINATOR, WEB_HOLDS)
    assert desk.routing.held() == {WEB: 1}


async def test_a_wait_open_the_timeout_since_it_began_reaches_you_marked(desk):
    desk.routing.route(blocked())
    await desk.settled()
    desk.now = T0 + 10 * MIN

    route = desk.routing.route(blocked())

    assert route == Route(On.YOU, WEB_HOLDS, timed_out=True)
    await desk.settled()
    [kept] = await desk.store.all()
    assert (kept.on_you, kept.timed_out) == (True, True)


async def test_the_timeout_follows_the_setting():
    desk = Desk(*ALL_ON, settings=CoordinatorSettings(wait_timeout_minutes=3))
    await desk.routing.start()
    desk.routing.route(blocked())
    desk.now = T0 + 3 * MIN

    assert desk.routing.route(blocked()).timed_out


async def test_the_waits_are_read_again_when_the_first_timeout_comes_due(desk):
    desk.now = T0 + 10 * MIN - timedelta(milliseconds=300)
    desk.routing.route(blocked())
    await desk.settled()  # its wake read the coordinators again, which is heard too
    before = desk.rerouted

    await asyncio.sleep(0.6)

    assert desk.rerouted == before + 1


async def test_a_project_s_coordinator_escalates_to_its_workspace_s_which_wakes_with_it(
    desk,
):
    desk.routing.route(blocked())
    await desk.settled()
    desk.now = T0 + 3 * MIN

    to, count = await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope],
        44,
        "It asks for a key only you have.",
    )
    await desk.settled()

    assert (to, count) == ("Coordinator · acme", 1)
    route = desk.routing.route(blocked())
    assert route == Route(
        On.COORDINATOR,
        ACME_HOLDS,
        escalated_by="Coordinator · acme/web",
        why="It asks for a key only you have.",
    )
    escalation = next(
        e for e in await desk.entries(WEB) if e.kind is EntryKind.ESCALATION
    )
    assert (escalation.text, escalation.task_id) == (
        "To Coordinator · acme: It asks for a key only you have.",
        44,
    )
    [woke] = await desk.woke(ACME)
    assert woke.startswith(
        "Coordinator · acme/web escalated #44 to you: It asks for a key only you have."
    )
    assert [r.task_id for r in await desk.parts.reasons.pending(ACME)] == [44]
    assert "an agent waits at an open request" in woke


# One chain per person


BOB_WEB = CoordinatorConfig(WEB.of("bob"), enabled=True)
BOB_ACME = CoordinatorConfig(ACME.of("bob"), enabled=True)


async def two_chains(*configs) -> Desk:
    """ann's chain all on, and bob's coordinators as given."""
    desk = Desk(*ALL_ON, *configs)
    await desk.routing.start()
    return desk


async def test_a_run_session_s_wait_goes_to_the_chain_of_the_session_s_owner():
    desk = await two_chains(BOB_WEB)
    try:
        bobs = dataclasses.replace(task_44(), owner_id="bob")
        desk.tasks.tasks[44] = bobs

        route = desk.routing.route(blocked(person="bob", task_owner="bob"))
        await desk.settled()

        assert route == Route(
            On.COORDINATOR, dataclasses.replace(WEB_HOLDS, person="bob")
        )
        assert [r.holder for r in await desk.store.all()] == [WEB.of("bob")]
        assert await desk.woke() == [] and len(await desk.woke(WEB.of("bob"))) == 1
    finally:
        await close(desk)


async def test_a_session_s_wait_on_another_person_s_task_is_no_coordinator_s():
    """bob's agent works on ann's task: neither chain takes its wait; it stays with "you"."""
    desk = await two_chains(BOB_WEB)
    try:
        assert desk.routing.route(blocked(person="bob", task_owner="ann")) == Route()
        await desk.settled()
        assert await desk.store.all() == []
    finally:
        await close(desk)


async def test_a_task_s_own_wait_goes_to_the_chain_of_the_task_s_owner():
    desk = await two_chains(BOB_WEB)
    try:
        desk.tasks.tasks[44] = dataclasses.replace(desk.tasks.tasks[44], owner_id="bob")
        wait = dataclasses.replace(held(), person="bob", task_owner="bob")

        route = desk.routing.route(wait)

        assert route.on is On.COORDINATOR and route.holder.person == "bob"
    finally:
        await close(desk)


async def test_a_task_of_no_one_has_no_coordinator_its_waits_stay_yours(desk):
    wait = dataclasses.replace(held(), person=None, task_owner=None)

    assert desk.routing.route(wait) == Route()
    assert desk.routing.route(blocked(person="ann", task_owner=None)) == Route()


async def test_an_escalation_goes_up_its_person_s_chain_alone():
    """ann's coordinator of web hands up to ann's of acme, never to bob's, though bob's is on too."""
    desk = await two_chains(BOB_WEB, BOB_ACME)
    try:
        desk.routing.route(blocked())
        await desk.settled()

        to, _ = await desk.routing.escalate(
            await desk.parts.places.place(WEB), 44, "Needs a key."
        )
        await desk.settled()

        assert to == "Coordinator · acme"
        assert desk.routing.route(blocked()).holder == ACME_HOLDS
        assert [r.holder for r in await desk.store.all()] == [ACME]
        assert await desk.parts.reasons.pending(ACME.of("bob")) == []
        with pytest.raises(InvalidRequest, match="No wait of #44 is on you"):
            await desk.routing.escalate(
                await desk.parts.places.place(WEB.of("bob")), 44, "Not mine."
            )
    finally:
        await close(desk)


async def test_a_task_handed_over_leaves_its_old_owner_s_chain_for_its_new_owner_s():
    desk = await two_chains(BOB_WEB)
    try:
        desk.routing.route(held())
        await desk.settled()
        assert [r.holder for r in await desk.store.all()] == [WEB]

        desk.tasks.tasks[44] = dataclasses.replace(desk.tasks.tasks[44], owner_id="bob")
        desk.routing.handed_over(44, "ann", "bob")
        await desk.settled()
        assert await desk.store.all() == []

        # The waits service reads the task again: its own wait is bob's now.
        route = desk.routing.route(
            dataclasses.replace(held(), person="bob", task_owner="bob")
        )
        await desk.settled()
        assert route.holder.person == "bob"
        assert [r.holder for r in await desk.store.all()] == [WEB.of("bob")]
    finally:
        await close(desk)


async def test_a_kept_wait_whose_task_changed_hands_leaves_the_chain_as_the_waits_service_reads_it(
    desk,
):
    """Without the hook too: the wait read again on a task of another person's is dropped from ann's chain."""
    desk.routing.route(blocked())
    await desk.settled()

    assert desk.routing.route(blocked(task_owner="bob")) == Route()
    await desk.settled()
    assert await desk.store.all() == []


async def test_with_the_organisation_s_off_a_workspace_s_coordinator_escalates_to_you():
    desk = Desk(*NO_ORG)
    await desk.routing.start()
    desk.routing.route(blocked())
    await desk.settled()
    await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
    )
    await desk.settled()

    to, _ = await desk.routing.escalate(
        desk.parts.places.places_by_key[ACME.scope], 44, "Only the owner has it."
    )

    assert to == "your person"
    assert desk.routing.route(blocked()) == Route(
        On.YOU,
        ACME_HOLDS,
        escalated_by="Coordinator · acme",
        why="Only the owner has it.",
    )


async def test_without_a_workspace_coordinator_on_a_project_s_escalates_to_you():
    desk = Desk(CoordinatorConfig(WEB, enabled=True))
    await desk.routing.start()
    desk.routing.route(blocked())
    await desk.settled()

    to, _ = await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
    )

    assert to == "your person"
    assert desk.routing.route(blocked()) == Route(
        On.YOU, WEB_HOLDS, escalated_by="Coordinator · acme/web", why="Needs a key."
    )


async def test_the_timeout_counts_across_the_whole_chain(desk):
    desk.routing.route(blocked())
    await desk.settled()
    desk.now = T0 + 8 * MIN
    await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
    )
    desk.now = T0 + 10 * MIN

    route = desk.routing.route(blocked())

    assert (route.on, route.timed_out, route.holder) == (On.YOU, True, ACME_HOLDS)


async def test_an_escalation_whose_entry_can_t_be_written_moves_nothing_and_can_be_tried_again(
    desk,
):
    desk.routing.route(blocked())
    await desk.settled()
    add = desk.log.add

    async def failing(entry):
        raise OSError("disk full")

    desk.log.add = failing
    with pytest.raises(OSError):
        await desk.routing.escalate(
            desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
        )
    assert desk.routing.route(blocked()) == Route(On.COORDINATOR, WEB_HOLDS)

    desk.log.add = add
    to, count = await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
    )
    assert (to, count) == ("Coordinator · acme", 1)


def _handed_while_escalating(routing, conversations, wake: str) -> None:
    """Holds a wait's wake until an escalation has written its entry, then ends that hand-over before the escalation
    goes on: the agent woken with a wait may escalate it at once, before its hand-over is recorded."""
    gate = asyncio.Event()
    woken, add = getattr(conversations, wake), conversations.add

    async def waking(*args, **kwargs):
        await gate.wait()
        return await woken(*args, **kwargs)

    async def adding(entry, *args, **kwargs):
        written = await add(entry, *args, **kwargs)
        if entry.kind is EntryKind.ESCALATION and not gate.is_set():
            gate.set()
            await routing.settled()
        return written

    setattr(conversations, wake, waking)
    conversations.add = adding


async def test_an_escalation_moves_a_wait_whose_hand_over_ends_meanwhile(desk):
    _handed_while_escalating(desk.routing, desk.conversations, "wake")
    desk.routing.route(blocked())
    await asyncio.sleep(0)

    to, count = await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
    )

    assert (to, count) == ("Coordinator · acme", 1)
    route = desk.routing.route(blocked())
    assert (route.on, route.holder) == (On.COORDINATOR, ACME_HOLDS)


async def test_an_escalation_cut_after_its_entry_is_completed_by_its_repeat_after_a_restart(
    desk,
):
    """Ordered writes: the entry, then each wait moved, then the wake. A stop before the waits were written leaves them
    held where they were, and the coordinator's repeat moves them."""
    desk.routing.route(blocked())
    desk.routing.route(held())
    await desk.settled()
    save = desk.store.save

    async def stopped(record):
        raise OSError("the service stopped")

    desk.store.save = stopped
    await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
    )
    await desk.routing.close()
    desk.store.save = save
    assert [(r.holder, r.escalated_by) for r in await desk.store.all()] == [
        (WEB, None),
        (WEB, None),
    ]

    again = desk.router()
    await again.start()
    to, count = await again.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
    )
    await again.settled()
    await desk.coordinators.settled()

    assert (to, count) == ("Coordinator · acme", 2)
    assert [(r.holder, r.escalated_by, r.handed) for r in await desk.store.all()] == [
        (ACME, "Coordinator · acme/web", True),
        (ACME, "Coordinator · acme/web", True),
    ]
    assert again.route(blocked()).holder == ACME_HOLDS
    await again.close()


async def test_only_a_wait_it_holds_is_escalated(desk):
    with pytest.raises(InvalidRequest, match="No wait of #44 is on you"):
        await desk.routing.escalate(
            desk.parts.places.places_by_key[WEB.scope], 44, "Nothing to say."
        )

    desk.routing.route(blocked())
    await desk.settled()
    with pytest.raises(InvalidRequest, match="No wait of #44 is on you"):
        await desk.routing.escalate(
            desk.parts.places.places_by_key[ACME.scope], 44, "Not mine."
        )
    with pytest.raises(InvalidRequest, match="empty"):
        await desk.routing.escalate(
            desk.parts.places.places_by_key[WEB.scope], 44, "   "
        )


async def test_the_waits_a_coordinator_holds_are_counted_while_open(desk):
    desk.routing.route(blocked())
    desk.routing.route(held())
    await desk.settled()
    desk.routing.observe([blocked(), held()])

    assert desk.routing.held() == {WEB: 2}

    desk.routing.observe([held()])  # the agent was answered
    assert desk.routing.held() == {WEB: 1}
    await desk.settled()
    assert [r.wait_id for r in await desk.store.all()] == ["task:44:held"]


async def test_a_wait_that_reached_you_is_no_coordinator_s_open_item(desk):
    desk.routing.route(blocked())
    desk.now = T0 + 10 * MIN
    desk.routing.route(blocked())

    assert desk.routing.held() == {}


async def test_a_restart_keeps_where_each_wait_is_and_wakes_nobody_again(desk):
    desk.routing.route(blocked())
    await desk.settled()
    await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
    )
    await desk.settled()
    woken = len(await desk.woke(ACME))

    again = desk.router()
    await again.start()

    assert again.route(blocked()).holder == ACME_HOLDS
    await again.settled()
    assert len(await desk.woke(ACME)) == woken


async def test_another_wait_under_the_same_id_is_routed_afresh(desk):
    desk.routing.route(blocked())
    desk.now = T0 + 10 * MIN
    assert desk.routing.route(blocked()).timed_out

    route = desk.routing.route(blocked(task_id=46, since=T0 + 9 * MIN))

    assert route.on is On.COORDINATOR


# Review round 1


def landing() -> Wait:
    return Wait(
        "task:44:landing",
        WaitKind.LANDING,
        44,
        3,
        "w1",
        T0,
        person="ann",
        task_owner="ann",
    )


async def test_a_wake_with_a_long_error_is_cut_short_and_still_reaches_the_coordinator(
    desk,
):
    desk.tasks.tasks[44] = dataclasses.replace(
        desk.tasks.tasks[44], landing_error="CONFLICT (content) " * 2_000, held=None
    )

    desk.routing.route(landing())
    await desk.settled()

    assert desk.routing.route(landing()).on is On.COORDINATOR
    [woke] = await desk.woke()
    assert (
        len(woke) <= MAX_REASON
        and "cut short: `coordinator_show(task=44)` has it whole" in woke
    )
    assert woke.startswith('#44 "Talking" (web) waits on someone: its landing failed.')
    assert woke.endswith("saying why."), "the commands stay whole"


async def test_a_long_escalation_reason_still_reaches_the_workspace_s_coordinator(desk):
    desk.tasks.tasks[44] = dataclasses.replace(
        desk.tasks.tasks[44], landing_error="CONFLICT " * 2_000
    )
    for wait in (blocked(), held(), landing()):
        desk.routing.route(wait)
    await desk.settled()

    await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Because " * 900
    )
    await desk.settled()

    assert (
        desk.routing.route(blocked()).holder == ACME_HOLDS
        and desk.routing.route(blocked()).on is On.COORDINATOR
    )
    [woke] = await desk.woke(ACME)
    assert len(woke) <= MAX_REASON and woke.startswith(
        "Coordinator · acme/web escalated #44 to you: Because"
    )
    assert woke.count("coordinator_escalate(task=44, why=...)") == 3, (
        "each wait whole, its commands included"
    )


def test_an_escalation_too_long_for_one_wake_names_the_waits_left_out():
    texts = [f"wait {n}: " + "x" * 3_000 for n in range(4)]

    text = _escalation("Coordinator · a/b", 44, "why " * 2_000, texts)

    assert len(text) <= MAX_REASON
    assert "wait 0" in text and "wait 3" not in text
    assert text.endswith("(and more waits of #44: `coordinator_status` lists them)")


async def test_a_wait_that_closed_and_opened_again_under_its_id_is_a_new_one(desk):
    desk.routing.route(blocked())
    await desk.settled()

    # The agent blocked again on the same task within one read: it began later.
    route = desk.routing.route(blocked(since=T0 + 30 * timedelta(seconds=1)))
    await desk.settled()

    assert route.on is On.COORDINATOR
    assert len(await desk.woke()) == 2, "the coordinator hears of the new request"
    [kept] = await desk.store.all()
    assert kept.began == T0 + 30 * timedelta(seconds=1)


async def test_after_a_restart_a_wait_seen_again_is_the_same_one_whatever_its_since(
    desk,
):
    desk.routing.route(blocked())
    await desk.settled()

    again = desk.router()
    await again.start()
    # The agent sessions' status times start again with the service; the history's span carries on.
    assert again.route(blocked(since=T0 + 5 * MIN, opened=T0)).on is On.COORDINATOR
    await again.settled()

    assert len(await desk.woke()) == 1
    assert [r.began for r in await desk.store.all()] == [T0]


async def test_an_escalation_reads_the_workspace_s_coordinator_again_after_its_wake():
    desk = Desk(*ALL_ON)
    # Not hearing the coordinators' changes: what it read last is all it has, as between two reads.
    routing = WaitRouting(
        desk.coordinators,
        desk.conversations,
        desk.parts.places,
        desk.store,
        desk.tasks,
        clock=lambda: desk.now,
        settle=0,
    )
    await routing.start()
    routing.route(blocked())
    await routing.settled()
    await desk.coordinators.settled()
    # What routing read of the workspace's coordinator: a start that failed before.
    stale = routing._states[ACME]
    routing._states[ACME] = dataclasses.replace(
        stale, live=False, starting=False, error="an old failure"
    )

    await routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
    )
    await routing.settled()

    route = routing.route(blocked())
    await routing.close()
    await desk.coordinators.close()
    assert (route.on, route.holder) == (On.COORDINATOR, ACME_HOLDS)


async def test_while_the_coordinators_are_unread_each_kept_wait_stays_where_it_was():
    desk = Desk(*ALL_ON)
    await desk.store.save(
        RoutedWait(
            "agent:session-7", 44, "blocked", WEB, T0, T0, handed=True, project_id=3
        )
    )
    failing = {"left": 1}
    states = desk.coordinators.every_state

    async def flaky():
        if failing["left"]:
            failing["left"] -= 1
            raise OSError("database is locked")
        return await states()

    desk.coordinators.every_state = flaky
    desk.routing = WaitRouting(
        desk.coordinators,
        desk.conversations,
        desk.parts.places,
        desk.store,
        desk.tasks,
        clock=lambda: desk.now,
        settle=0,
        retry=0.05,
    )
    desk.routing.on_reroute(desk._rerouted)
    await desk.routing.start()

    assert desk.routing.route(blocked()).on is On.COORDINATOR
    assert desk.routing.route(held()) == Route(), "nothing new is taken"
    assert [(r.on_you, r.why) for r in await desk.store.all()] == [(False, None)]

    await asyncio.sleep(0.2)
    await desk.routing.settled()

    assert desk.rerouted >= 1, "the waits are read again once the coordinators are"
    assert desk.routing.route(blocked()) == Route(On.COORDINATOR, WEB_HOLDS)
    await desk.routing.close()
    await desk.coordinators.close()


async def test_a_wait_that_is_no_coordinator_s_any_more_is_dropped(desk):
    desk.routing.route(blocked())
    await desk.settled()
    desk.routing.observe([blocked()])
    assert desk.routing.held() == {WEB: 1}

    assert (
        desk.routing.route(blocked(split=True)) == Route()
    )  # its task went back to Scoping
    await desk.settled()

    assert desk.routing.held() == {} and await desk.store.all() == []
    with pytest.raises(InvalidRequest, match="No wait of #44 is on you"):
        await desk.routing.escalate(
            desk.parts.places.places_by_key[WEB.scope], 44, "Mine?"
        )


async def test_a_kept_wait_never_handed_is_handed_at_the_start():
    desk = Desk(*ALL_ON)
    await desk.store.save(
        RoutedWait("agent:session-7", 44, "blocked", WEB, T0, T0, project_id=3)
    )  # the service stopped before

    await desk.routing.start()
    await desk.settled()

    assert len(await desk.woke()) == 1
    assert [r.handed for r in await desk.store.all()] == [True]
    await desk.routing.close()
    await desk.coordinators.close()


async def test_closing_lets_the_saves_under_way_finish(desk):
    desk.routing.route(blocked())
    await desk.settled()
    await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
    )

    await desk.routing.close()

    [kept] = await desk.store.all()
    assert (kept.holder, kept.escalated_by) == (ACME, "Coordinator · acme/web")


# With the waits service: a wait's start and identity are its span in the history, not the agent session's `since`.

WEB_FACT = ProjectFact(3, "w1")


def building_44(status: str = "idle", since: datetime = T0) -> Facts:
    """Task 44 in its build, its build agent on the agent session session-7 in `status` since `since`."""
    task = TaskFact(44, 3, "in_progress", T0 - 10 * MIN, STANDARD, None, owner_id="ann")
    run = RunFact(
        "ab44",
        44,
        "build",
        "in_progress",
        "builds",
        "running",
        T0 - 5 * MIN,
        "session-7",
    )
    return Facts(
        (AgentFact("session-7", status, since, 3, owner="ann"),),
        (task,),
        {44: (run,)},
        {},
        (WEB_FACT,),
    )


def watched(
    desk: Desk,
    facts: Facts,
    history: InMemoryWaitHistory,
    routing: WaitRouting | None = None,
):
    """The waits service routed by the desk's routing, on the desk's clock, wired as the API wires them."""
    routing = routing or desk.routing
    source = InMemoryWaitFacts(facts)
    places = InMemoryProjectPlaces([ProjectPlace(3, "web", "w1", "acme")])
    waits = Waits(source, history, places, lambda: desk.now, on=routing.route, settle=0)
    waits.on_change(lambda: routing.observe(waits.open()))
    return waits, source


async def test_a_timed_out_wait_whose_agent_reports_again_stays_yours_and_wakes_nobody(
    desk,
):
    history = InMemoryWaitHistory()
    waits, source = watched(desk, building_44(), history)
    await waits.start()
    [wait] = waits.open()
    assert (wait.kind, wait.on) == (WaitKind.READY, On.COORDINATOR)
    await desk.settled()
    desk.now = T0 + 11 * MIN
    await waits.refresh()
    assert waits.open()[0].timed_out

    # The agent session service reports the session again: its `since` is now.
    source.set(building_44("idle", since=desk.now))
    await waits.refresh()
    desk.now += MIN
    await waits.refresh()
    await desk.settled()

    [wait] = waits.open()
    assert (wait.on, wait.timed_out, wait.holder) == (On.YOU, True, WEB_HOLDS)
    assert len(await desk.woke()) == 1, "nobody is woken again"
    [span] = await history.open_waits()
    assert [hand.on for hand in span.hands] == [On.COORDINATOR, On.YOU], (
        "never handed back"
    )
    await waits.stop()


async def test_an_escalated_wait_whose_agent_reports_again_stays_yours_and_wakes_nobody():
    desk = Desk(CoordinatorConfig(WEB, enabled=True))
    await desk.routing.start()
    history = InMemoryWaitHistory()
    waits, source = watched(desk, building_44(), history)
    await waits.start()
    await desk.settled()
    await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
    )
    await waits.refresh()
    assert waits.open()[0].escalated_by == "Coordinator · acme/web"

    desk.now += MIN
    source.set(building_44("idle", since=desk.now))
    await waits.refresh()
    await desk.settled()

    [wait] = waits.open()
    assert (wait.on, wait.escalated_by, wait.why) == (
        On.YOU,
        "Coordinator · acme/web",
        "Needs a key.",
    )
    assert len(await desk.woke()) == 1
    [kept] = await desk.store.all()
    assert kept.on_you
    await waits.stop()
    await desk.routing.close()
    await desk.coordinators.close()


async def test_after_a_restart_a_wait_too_old_when_its_coordinator_came_on_is_still_not_taken():
    desk = Desk(CoordinatorConfig(WEB, enabled=False))
    await desk.routing.start()
    history = InMemoryWaitHistory()
    desk.now = T0
    waits, _ = watched(desk, building_44(), history)
    await waits.start()
    desk.now = T0 + 15 * MIN
    await desk.coordinators.configure(CoordinatorConfig(WEB, enabled=True), by="ann")
    await desk.settled()
    await waits.refresh()
    assert waits.open()[0].on is On.YOU and await desk.store.all() == []
    await waits.stop()

    # The service restarts: the agent session's `since` starts again with it, the history's span carries on.
    desk.now = T0 + 20 * MIN
    again = desk.router()
    await again.start()
    second, _ = watched(desk, building_44(since=desk.now), history, again)
    await second.start()
    await again.settled()

    [wait] = second.open()
    assert (wait.on, wait.holder) == (On.YOU, None)
    assert await desk.woke() == [] and await desk.store.all() == []
    [span] = await history.open_waits()
    assert (span.opened, span.hands) == (T0, (Hand(On.YOU, T0),))
    await second.stop()
    await again.close()
    await desk.routing.close()
    await desk.coordinators.close()


# Escalations through the organisation coordinator: project → workspace (when on) → organisation (when on) → the person.

WHY = "It asks for a key only the owner has."


async def desk_of(*configs) -> Desk:
    desk = Desk(*configs)
    await desk.routing.start()
    return desk


async def close(desk: Desk) -> None:
    await desk.routing.close()
    await desk.coordinators.close()


async def to_the_organisation(desk: Desk, at: timedelta = 3 * MIN) -> None:
    """Task 44's blocked wait on its project's coordinator, escalated to its workspace's, then by that one to the
    organisation's."""
    desk.routing.route(blocked())
    await desk.settled()
    desk.now = T0 + at
    assert await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
    ) == ("Coordinator · acme", 1)
    await desk.settled()
    assert await desk.routing.escalate(
        desk.parts.places.places_by_key[ACME.scope], 44, WHY
    ) == ("Organisation coordinator", 1)
    await desk.settled()


async def escalations(desk: Desk, key) -> list[str]:
    return [
        e.text
        for e in await desk.entries(key)
        if e.kind is EntryKind.ESCALATION and e.task_id == 44
    ]


async def test_with_workspace_and_organisation_on_a_wait_goes_project_workspace_organisation_then_the_person(
    desk,
):
    await to_the_organisation(desk)

    assert desk.routing.route(blocked()) == Route(
        On.COORDINATOR, ORG_HOLDS, escalated_by="Coordinator · acme", why=WHY
    )
    [woke] = await desk.woke(ORG)
    assert woke.startswith(f"Coordinator · acme escalated #44 to you: {WHY}")
    assert (
        "an agent waits at an open request" in woke
        and "coordinator_escalate(task=44, why=...)" in woke
    )
    assert desk.routing.held() == {ORG: 1}, (
        "what the organisation's holds is its open item: it doesn't sleep on it"
    )

    to, count = await desk.routing.escalate(
        desk.parts.places.places_by_key[ORG.scope], 44, "Only you can say yes."
    )

    assert (to, count) == ("your person", 1)
    assert desk.routing.route(blocked()) == Route(
        On.YOU,
        ORG_HOLDS,
        escalated_by="Organisation coordinator",
        why="Only you can say yes.",
    )
    assert await escalations(desk, WEB) == ["To Coordinator · acme: Needs a key."]
    assert await escalations(desk, ACME) == [f"To Organisation coordinator: {WHY}"]
    assert await escalations(desk, ORG) == ["To your person: Only you can say yes."]
    assert desk.routing.held() == {}


async def test_with_the_workspace_s_coordinator_off_a_project_s_escalates_to_the_organisation_s():
    desk = await desk_of(CoordinatorConfig(WEB, enabled=True), ALL_ON[-1])
    desk.routing.route(blocked())
    await desk.settled()

    to, _ = await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, WHY
    )
    await desk.settled()

    assert to == "Organisation coordinator"
    assert desk.routing.route(blocked()) == Route(
        On.COORDINATOR, ORG_HOLDS, escalated_by="Coordinator · acme/web", why=WHY
    )
    [woke] = await desk.woke(ORG)
    assert woke.startswith(f"Coordinator · acme/web escalated #44 to you: {WHY}")
    await close(desk)


async def test_with_the_organisation_s_off_a_project_s_escalation_goes_as_before():
    desk = await desk_of(*NO_ORG)
    desk.routing.route(blocked())
    await desk.settled()

    assert (
        await desk.routing.escalate(desk.parts.places.places_by_key[WEB.scope], 44, WHY)
    )[0] == "Coordinator · acme"
    await desk.settled()
    assert await desk.woke(ORG) == []
    assert [
        launch.place.key
        for launch in desk.parts.launcher.launches
        if launch.place.key == ORG
    ] == []
    await close(desk)


async def test_the_organisation_s_takes_no_wait_first_hand():
    """A wait in a project whose coordinator is off stays its person's, with the workspace's and the organisation's
    on."""
    desk = await desk_of(CoordinatorConfig(WEB, enabled=False), *ALL_ON[2:])

    assert desk.routing.route(blocked()) == Route()
    await desk.settled()
    assert await desk.woke(ORG) == [] and await desk.store.all() == []
    assert desk.parts.launcher.launches == []
    await close(desk)


async def test_an_organisation_coordinator_switched_off_hands_the_waits_it_holds_to_you(
    desk,
):
    await to_the_organisation(desk)
    before = desk.rerouted

    await desk.coordinators.configure(CoordinatorConfig(ORG, enabled=False), by="ann")
    await desk.settled()

    assert desk.rerouted > before, "the waits are read again"
    route = desk.routing.route(blocked())
    assert (route.on, route.holder, route.why) == (
        On.YOU,
        ORG_HOLDS,
        "Organisation coordinator is off.",
    )


async def test_an_organisation_coordinator_that_can_t_start_hands_the_wait_to_you_at_once_saying_why(
    monkeypatch,
):
    desk = await desk_of(*ALL_ON)
    # The others start, the organisation's is refused.
    wake = desk.conversations.wake

    async def refused(key, *args, **kwargs):
        if key == ORG:
            raise StartRefused("The agent session service refused the start.")
        return await wake(key, *args, **kwargs)

    monkeypatch.setattr(desk.conversations, "wake", refused)
    desk.routing.route(blocked())
    await desk.settled()
    await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
    )
    await desk.settled()

    to, count = await desk.routing.escalate(
        desk.parts.places.places_by_key[ACME.scope], 44, WHY
    )
    await desk.settled()

    assert (to, count) == ("your person", 1), (
        "whom the waits reached, not whom they were meant for"
    )
    assert await escalations(desk, ACME) == [f"To Organisation coordinator: {WHY}"]
    [then] = [
        e.text
        for e in await desk.entries(ACME)
        if e.kind is EntryKind.ACTION and e.task_id == 44
    ]
    assert (
        then
        == "Reached your person instead: Organisation coordinator can't start: The agent session service refused the start."
    )
    assert (await desk.conversations.counts(ACME)).escalations == 1, (
        "one hand-up, counted once"
    )
    route = desk.routing.route(blocked())

    assert (route.on, route.holder, route.escalated_by) == (
        On.YOU,
        ORG_HOLDS,
        "Coordinator · acme",
    )
    assert (
        route.why
        == f"{WHY} (Organisation coordinator can't start: The agent session service refused the start.)"
    )
    assert desk.routing.held() == {}
    await close(desk)


async def test_an_organisation_coordinator_that_fails_to_start_hands_the_wait_to_you(
    desk,
):
    desk.routing.route(blocked())
    await desk.settled()
    await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
    )
    await desk.settled()
    desk.parts.launcher.failure = "the sandbox refused the session"

    await desk.routing.escalate(desk.parts.places.places_by_key[ACME.scope], 44, WHY)
    await desk.settled()

    route = desk.routing.route(blocked())
    assert (route.on, route.holder, route.why) == (
        On.YOU,
        ORG_HOLDS,
        "Organisation coordinator couldn't start: the sandbox refused the session",
    )


async def test_a_wait_escalated_to_the_organisation_s_reaches_you_at_the_timeout_counted_from_its_start(
    desk,
):
    await to_the_organisation(desk, at=8 * MIN)
    desk.now = T0 + 10 * MIN - timedelta(seconds=1)
    assert desk.routing.route(blocked()).on is On.COORDINATOR

    desk.now = T0 + 10 * MIN
    route = desk.routing.route(blocked())

    assert route == Route(
        On.YOU, ORG_HOLDS, timed_out=True, escalated_by="Coordinator · acme", why=WHY
    )
    await desk.settled()
    [kept] = await desk.store.all()
    assert (kept.holder, kept.on_you, kept.timed_out) == (ORG, True, True)


async def test_after_a_restart_an_escalation_to_the_organisation_s_is_kept_and_nobody_is_woken_again(
    desk,
):
    await to_the_organisation(desk)
    woken = {key: len(await desk.woke(key)) for key in (WEB, ACME, ORG)}

    again = desk.router()
    await again.start()

    assert again.route(blocked()) == Route(
        On.COORDINATOR, ORG_HOLDS, escalated_by="Coordinator · acme", why=WHY
    )
    await again.settled()
    await desk.coordinators.settled()
    assert (
        {key: len(await desk.woke(key)) for key in (WEB, ACME, ORG)}
        == woken
        == {WEB: 1, ACME: 1, ORG: 1}
    )
    assert again.held() == {ORG: 1}
    await again.close()


async def test_a_wait_unblocked_while_on_the_organisation_s_counts_as_on_a_coordinator_in_the_stats(
    desk,
):
    """The waiting KPI: the hands to the workspace's coordinator and the organisation's are a coordinator's, and the
    wait closed on the organisation's is unblocked by a coordinator."""
    history = InMemoryWaitHistory()
    desk.now = T0
    waits, source = watched(desk, building_44(), history)
    await waits.start()
    await desk.settled()
    desk.now = T0 + 2 * MIN
    await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "Needs a key."
    )
    await desk.settled()
    desk.now = T0 + 4 * MIN
    await desk.routing.escalate(desk.parts.places.places_by_key[ACME.scope], 44, WHY)
    await desk.settled()
    await waits.refresh()
    [wait] = waits.open()
    assert (wait.on, wait.holder) == (On.COORDINATOR, ORG_HOLDS)

    desk.now = T0 + 6 * MIN  # the organisation's answered it: the agent works again
    source.set(building_44("working", since=desk.now))
    await waits.refresh()
    await waits.stop()

    [span] = (await history.history(T0 - MIN, desk.now + MIN)).waits
    assert (span.closed, [hand.on for hand in span.hands]) == (
        T0 + 6 * MIN,
        [On.COORDINATOR],
    )
    report = range_stats(
        await history.history(T0 - MIN, desk.now + MIN),
        {3: ProjectPlace(3, "web", "w1", "acme")},
        days_of(T0.date(), T0.date(), UTC),
        desk.now,
    )
    [row] = report.days
    assert (
        row.waiting_on_you,
        row.waiting_on_coordinator,
        row.unblocked_by_coordinator,
    ) == (0, 6 * 60, 1)
    assert (
        dict(report.workspaces)[WorkspacePlace("w1", "acme")].unblocked_by_coordinator
        == 1
    )


async def test_a_wait_escalated_to_the_organisation_s_whose_wake_a_restart_cut_wakes_it_saying_who_and_why():
    """Kept on the organisation's but never handed (the service stopped first): the wake at the start still reads as an escalation."""
    desk = Desk(*ALL_ON)
    await desk.store.save(
        RoutedWait(
            "agent:session-7",
            44,
            "blocked",
            ORG,
            T0,
            T0 + MIN,
            escalated_by="Coordinator · acme",
            why=WHY,
            project_id=3,
        )
    )

    await desk.routing.start()
    await desk.settled()

    [woke] = await desk.woke(ORG)
    assert woke.startswith(f"Coordinator · acme escalated #44 to you: {WHY}")
    assert '#44 "Talking" (web) waits on someone' in woke
    assert [r.handed for r in await desk.store.all()] == [True]
    await close(desk)


# Threads take their tasks' waits: a wait that began after an open thread followed its task goes to the thread.


class ThreadDesk:
    """Coordinators with threads and routed waits (`threads_test.Setup.routed`), on the setup's clock."""

    def __init__(self, *configs) -> None:
        from naas_abi_core.services.work.coordinators.domain.threads_test import Setup

        self.setup = Setup(*configs)
        self.coordinators, self.threads, self.routing = self.setup.routed()
        self.conversations = self.threads._conversations

    async def start(self) -> "ThreadDesk":
        await self.routing.start()
        return self

    async def close(self) -> None:
        await self.routing.close()
        await self.coordinators.close()

    async def settled(self) -> None:
        for _ in range(3):
            await self.routing.settled()
            await self.coordinators.settled()

    async def opened(self, key=WEB, tasks=(44,), title="Fix the CI", **given):
        from naas_abi_core.services.work.coordinators.domain.models import Opener

        thread = await self.threads.open(
            key, title, "Find why.", Opener("Ada", "ann"), tasks=list(tasks), **given
        )
        await self.settled()
        return thread

    async def delivered(self, thread) -> None:
        """The thread's agent goes idle: what woke it goes in."""
        from naas_abi_core.services.work.coordinators.domain.threads_test import idle

        session = await self.setup.sessions.get(thread.key, thread.id)
        await idle(self.setup, self.coordinators, session.session_id)
        await idle(self.setup, self.coordinators, session.session_id)
        await self.settled()

    def logged(self, key=WEB, thread=None, kind=EntryKind.WOKE):
        return [
            e
            for e in self.setup.log.entries
            if e.key == key and e.thread_id == thread and e.kind is kind
        ]


THREAD_AT = datetime(
    2026, 11, 17, 9, 0, tzinfo=UTC
)  # threads_test's AT: when the desk's threads open
FIX_THE_CI = Holder("project", 3, "Coordinator · acme/web", 1, "Fix the CI", "ann")


def waiting(
    task_id: int = 44, began: datetime = THREAD_AT + MIN, project_id: int = 3, **changes
) -> Wait:
    return Wait(
        "agent:session-7",
        WaitKind.BLOCKED,
        task_id,
        project_id,
        "w1",
        began,
        "session-7",
        **{"person": "ann", "task_owner": "ann", **changes},
    )


@pytest.fixture
async def threaded():
    desk = await ThreadDesk().start()
    yield desk
    await desk.close()


async def test_a_new_wait_on_a_task_a_thread_follows_wakes_the_thread_not_its_coordinator(
    threaded,
):
    thread = await threaded.opened()
    threaded.setup.now = THREAD_AT + 2 * MIN

    route = threaded.routing.route(waiting())
    await threaded.settled()

    assert route == Route(
        On.COORDINATOR, FIX_THE_CI
    )  # on the coordinator for the KPI and the inbox, the thread named
    [woke] = threaded.logged(thread=thread.id)
    assert woke.task_id == 44 and woke.text.startswith(
        '#44 "A task" (web) waits on someone: an agent waits at an open request'
    )
    assert (
        "or hand it to your person with `coordinator_escalate(task=44, why=...)`"
        in woke.text
    )
    assert threaded.logged() == []  # the main chat isn't woken
    assert (
        await threaded.setup.sessions.get(WEB) is None
    )  # nor its main session started
    assert [
        reason.text for reason in await threaded.setup.reasons.pending(WEB, thread.id)
    ] == [woke.text]
    [kept] = await threaded.setup.routed_waits.all()
    assert (kept.holder, kept.thread, kept.handed) == (WEB, thread.id, True)
    # What it holds keeps its agent up, and is no wait of its coordinator's.
    assert (threaded.routing.held_threads(), threaded.routing.held()) == (
        {thread.id: 1},
        {},
    )
    assert await threaded.setup.items.count_thread(WEB, thread.id) >= 1


async def test_a_wait_a_thread_holds_reaches_you_at_the_timeout_as_any_wait(threaded):
    await threaded.opened()
    threaded.setup.now = THREAD_AT + 2 * MIN
    threaded.routing.route(waiting())
    await threaded.settled()

    threaded.setup.now = (
        THREAD_AT + 11 * MIN
    )  # 10 minutes since it began, not since the thread took it

    assert threaded.routing.route(waiting()) == Route(
        On.YOU, FIX_THE_CI, timed_out=True
    )
    threaded.setup.now += 5 * MIN
    assert threaded.routing.route(waiting()) == Route(
        On.YOU, FIX_THE_CI, timed_out=True
    )  # never back
    assert threaded.routing.held_threads() == {}


async def test_a_wait_open_before_the_thread_followed_its_task_stays_where_routing_put_it(
    threaded,
):
    threaded.setup.now = THREAD_AT - 2 * MIN
    assert (
        threaded.routing.route(waiting(began=THREAD_AT - 3 * MIN)).holder == WEB_HOLDS
    )  # its coordinator's
    threaded.setup.now = THREAD_AT
    thread = await threaded.opened()

    assert threaded.routing.route(waiting(began=THREAD_AT - 3 * MIN)) == Route(
        On.COORDINATOR, WEB_HOLDS
    )
    await threaded.settled()
    assert threaded.logged(thread=thread.id) == [] and len(threaded.logged()) == 1


async def test_a_task_followed_later_gives_its_thread_only_the_waits_that_began_after(
    threaded,
):
    thread = await threaded.opened(tasks=())
    threaded.setup.now = THREAD_AT + 5 * MIN
    await threaded.threads.follow(thread, 45)
    await threaded.settled()
    threaded.setup.now = THREAD_AT + 7 * MIN

    before = Wait(
        "task:45:held",
        WaitKind.HELD,
        45,
        3,
        "w1",
        THREAD_AT + 4 * MIN,
        person="ann",
        task_owner="ann",
    )
    after = Wait(
        "agent:session-8",
        WaitKind.BLOCKED,
        45,
        3,
        "w1",
        THREAD_AT + 6 * MIN,
        "session-8",
        person="ann",
        task_owner="ann",
    )

    assert threaded.routing.route(before).holder == WEB_HOLDS
    assert threaded.routing.route(after).holder == FIX_THE_CI


async def test_a_wait_in_a_column_that_splits_stays_yours_whoever_follows_its_task(
    threaded,
):
    await threaded.opened()

    assert threaded.routing.route(waiting(split=True)) == Route()
    await threaded.settled()
    assert await threaded.setup.routed_waits.all() == []


async def test_with_the_thread_s_coordinator_off_new_waits_route_as_with_no_thread():
    from naas_abi_core.services.work.coordinators.domain.threads_test import (
        WEB as PROJECT,
    )

    desk = await ThreadDesk(
        CoordinatorConfig(PROJECT, enabled=True),
        CoordinatorConfig(ACME, enabled=True),
    ).start()
    await desk.opened(ACME)
    await desk.coordinators.configure(CoordinatorConfig(ACME, enabled=False), by="ann")
    await desk.settled()

    assert desk.routing.route(waiting()) == Route(
        On.COORDINATOR, WEB_HOLDS
    )  # its project's coordinator, as ever
    await desk.settled()
    assert len(desk.logged()) == 1
    await desk.close()


async def test_a_thread_whose_coordinator_is_switched_off_leaves_a_new_wait_yours_when_nobody_else_is_on(
    threaded,
):
    await threaded.opened()
    await threaded.coordinators.configure(
        CoordinatorConfig(WEB, enabled=False), by="ann"
    )
    await threaded.settled()

    assert threaded.routing.route(waiting()) == Route()


async def test_a_thread_refused_at_its_wake_hands_the_wait_on_as_if_it_didn_t_exist(
    threaded, monkeypatch
):
    thread = await threaded.opened()

    async def refused(*args, **kwargs):
        raise StartRefused("The agent session service refused the start.")

    monkeypatch.setattr(threaded.conversations, "wake_thread", refused)
    assert threaded.routing.route(waiting()).holder == FIX_THE_CI
    await threaded.settled()

    assert threaded.routing.route(waiting()) == Route(On.COORDINATOR, WEB_HOLDS)
    await threaded.settled()
    assert threaded.logged(thread=thread.id) == [] and len(threaded.logged()) == 1
    [kept] = await threaded.setup.routed_waits.all()
    assert (kept.holder, kept.thread, kept.handed) == (WEB, None, True)


async def test_a_thread_refused_at_its_wake_leaves_the_wait_yours_when_its_coordinator_can_t_take_it_either():
    from naas_abi_core.services.work.coordinators.domain.threads_test import (
        WEB as PROJECT,
    )

    desk = await ThreadDesk(
        CoordinatorConfig(PROJECT, enabled=False),
        CoordinatorConfig(ACME, enabled=True),
    ).start()
    await desk.opened(ACME)

    async def refused(*args, **kwargs):
        raise StartRefused("The sandbox has no agent CLI.")

    desk.conversations.wake_thread = refused
    desk.routing.route(waiting())
    await desk.settled()

    route = desk.routing.route(waiting())
    assert (route.on, route.holder.thread, route.why) == (
        On.YOU,
        1,
        'Thread 1 "Fix the CI" can\'t start: The sandbox has no agent CLI.',
    )
    await desk.close()


async def test_escalate_from_a_thread_hands_its_waits_to_you_marked_as_the_thread_s(
    threaded,
):
    thread = await threaded.opened()
    threaded.routing.route(waiting())
    await threaded.settled()
    place = await threaded.setup.places.place(WEB)

    with pytest.raises(InvalidRequest, match="No wait of #45 is on this thread"):
        await threaded.routing.escalate(place, 45, "Not mine.", thread)
    assert await threaded.routing.escalate(place, 44, "It needs your key.", thread) == (
        "your person",
        1,
    )

    assert threaded.routing.route(waiting()) == Route(
        On.YOU,
        FIX_THE_CI,
        escalated_by='Thread 1 "Fix the CI"',
        why="It needs your key.",
    )
    [said] = threaded.logged(thread=thread.id, kind=EntryKind.ESCALATION)
    assert (said.text, said.task_id) == ("To your person: It needs your key.", 44)
    assert (
        threaded.logged(kind=EntryKind.ESCALATION) == []
    )  # the main chat's own escalations are its own
    with pytest.raises(InvalidRequest, match="No wait of #44 is on this thread"):
        await threaded.routing.escalate(place, 44, "Again.", thread)


async def test_a_thread_s_escalation_moves_a_wait_whose_hand_over_ends_meanwhile(
    threaded,
):
    thread = await threaded.opened()
    _handed_while_escalating(threaded.routing, threaded.conversations, "wake_thread")
    threaded.routing.route(waiting())
    await asyncio.sleep(0)
    place = await threaded.setup.places.place(WEB)

    assert await threaded.routing.escalate(place, 44, "It needs your key.", thread) == (
        "your person",
        1,
    )
    assert threaded.routing.route(waiting()).on == On.YOU


async def test_the_coordinator_s_escalate_leaves_its_thread_s_waits_alone_naming_the_thread(
    threaded,
):
    await threaded.opened()
    threaded.routing.route(waiting())
    await threaded.settled()

    with pytest.raises(
        InvalidRequest,
        match=r'^Thread 1 "Fix the CI" holds #44\'s wait: leave it to that thread, or Close it to have it handed to you\.$',
    ):
        await threaded.routing.escalate(
            await threaded.setup.places.place(WEB), 44, "Mine?"
        )
    assert threaded.routing.route(waiting()).holder.thread == 1  # still the thread's
    with pytest.raises(InvalidRequest, match="No wait of #45 is on you"):
        await threaded.routing.escalate(
            await threaded.setup.places.place(WEB), 45, "Mine?"
        )


async def test_a_thread_holding_a_wait_can_t_wrap_up_and_its_close_hands_the_wait_to_you(
    threaded,
):
    from naas_abi_core.services.work.coordinators.domain.threads import ThreadRefused

    thread = await threaded.opened()
    threaded.routing.route(waiting())
    await threaded.settled()

    await threaded.delivered(thread)

    with pytest.raises(
        ThreadRefused,
        match=r"holds 1 wait: #44 \(an agent waits at an open request\)\. Settle each, or hand",
    ):
        await threaded.threads.wrap_up(thread, "Done.")
    assert (await threaded.threads.get(thread.id)).is_open

    await threaded.threads.close(WEB, thread.id, "Ada", "ann")

    assert threaded.routing.route(waiting()) == Route(
        On.YOU, FIX_THE_CI, why='Thread 1 "Fix the CI" was closed.'
    )
    assert threaded.routing.held_threads() == {}


async def test_a_thread_holding_no_wait_wraps_up(threaded):
    thread = await threaded.opened()
    threaded.routing.route(waiting())
    await threaded.settled()
    await threaded.routing.escalate(
        await threaded.setup.places.place(WEB), 44, "Yours.", thread
    )
    await threaded.delivered(thread)

    wrapped, _ = await threaded.threads.wrap_up(thread, "Handed task 44 to its person.")

    assert wrapped.status.value == "wrapped_up"


async def test_a_wait_kept_on_a_thread_across_a_restart_wakes_nobody_again(threaded):
    thread = await threaded.opened()
    threaded.routing.route(waiting())
    await threaded.settled()
    await threaded.routing.close()

    again = WaitRouting(
        threaded.coordinators,
        threaded.conversations,
        threaded.setup.places,
        threaded.setup.routed_waits,
        threaded.setup.tasks,
        clock=lambda: threaded.setup.now,
        settle=0,
        threads=threaded.setup.threads,
    )
    await again.start()

    assert again.route(waiting()) == Route(On.COORDINATOR, FIX_THE_CI)
    await again.settled()
    assert len(threaded.logged(thread=thread.id)) == 1
    await again.close()


async def test_a_reopened_thread_takes_only_the_waits_that_began_after_it_reopened(
    threaded,
):
    thread = await threaded.opened()
    await threaded.threads.wrap_up(thread, "Nothing to do.")
    await threaded.settled()
    threaded.setup.now = THREAD_AT + 3 * MIN
    meanwhile = waiting(began=THREAD_AT + 2 * MIN)
    assert (
        threaded.routing.route(meanwhile).holder == WEB_HOLDS
    )  # ended: its coordinator's

    await threaded.threads.message(WEB, thread.id, "Ada", "Look again.", "ann")
    await threaded.settled()
    later = Wait(
        "task:44:held",
        WaitKind.HELD,
        44,
        3,
        "w1",
        THREAD_AT + 4 * MIN,
        person="ann",
        task_owner="ann",
    )
    threaded.setup.now = THREAD_AT + 5 * MIN

    assert threaded.routing.route(meanwhile).holder == WEB_HOLDS
    assert threaded.routing.route(later).holder == FIX_THE_CI


# Review round 1


async def test_a_thread_can_t_unfollow_a_task_while_it_holds_a_wait_on_it(threaded):
    from naas_abi_core.services.work.coordinators.domain.threads import ThreadRefused

    thread = await threaded.opened(tasks=(44, 45))
    threaded.routing.route(waiting())
    await threaded.settled()

    with pytest.raises(
        ThreadRefused,
        match=(
            r"This thread holds 1 wait on #44 \(an agent waits at an open request\)\. Settle it, or hand it to your person with "
            r"`coordinator_escalate\(task=44, why=\.\.\.\)`, saying why, then unfollow\."
        ),
    ):
        await threaded.threads.unfollow(thread, 44)
    assert (await threaded.threads.get(thread.id)).tasks == (44, 45)

    unfollowed, _ = await threaded.threads.unfollow(
        thread, 45
    )  # one it holds no wait on
    assert unfollowed.tasks == (44,)
    await threaded.routing.escalate(
        await threaded.setup.places.place(WEB), 44, "Yours.", unfollowed
    )
    assert (await threaded.threads.unfollow(unfollowed, 44))[0].tasks == ()


async def test_a_wait_held_on_a_task_its_thread_no_longer_follows_goes_on_as_if_it_didn_t_exist(
    threaded,
):
    """Unfollowed as routing took the wait: no thread holds a wait on a task it doesn't follow."""
    thread = await threaded.opened()
    threaded.routing.route(waiting())
    await threaded.settled()
    await threaded.setup.threads.save(
        dataclasses.replace(thread, tasks=(), followed=())
    )
    threaded.routing.threads_changed()
    await threaded.settled()

    assert threaded.routing.route(waiting()) == Route(On.COORDINATOR, WEB_HOLDS)


async def test_a_wait_taken_as_its_thread_wrapped_up_goes_on_as_if_the_thread_didn_t_exist(
    threaded,
):
    """Its wrap-up was checked before routing took the wait: it goes to the project's coordinator, not to its person."""
    from naas_abi_core.services.work.coordinators.domain.models import ThreadStatus

    thread = await threaded.opened()
    threaded.routing.route(waiting())
    await threaded.settled()
    await threaded.setup.threads.save(
        dataclasses.replace(thread, status=ThreadStatus.WRAPPED_UP)
    )
    threaded.routing.threads_changed()
    await threaded.settled()

    assert threaded.routing.route(waiting()) == Route(On.COORDINATOR, WEB_HOLDS)


async def test_a_wake_whose_log_can_t_be_written_still_leaves_the_wait_with_the_thread(
    threaded, monkeypatch
):
    """Its agent has it: handing it to the coordinator too would put two agents on one wait."""
    thread = await threaded.opened()

    async def unwritable(entry):
        raise RuntimeError("disk I/O error")

    monkeypatch.setattr(threaded.conversations, "add", unwritable)
    threaded.routing.route(waiting())
    await threaded.settled()

    assert threaded.routing.route(waiting()) == Route(On.COORDINATOR, FIX_THE_CI)
    [kept] = await threaded.setup.routed_waits.all()
    assert (kept.thread, kept.handed) == (thread.id, True)


async def test_a_thread_whose_start_fails_is_read_into_the_routes_signature(threaded):
    """The failed runs are read with the coordinators, so a change of them reads the waits again."""
    thread = await threaded.opened()
    await threaded.coordinators.stop_thread(WEB, thread.id)
    await threaded.settled()
    told = []
    threaded.routing.on_reroute(lambda: told.append(1))
    threaded.coordinators._runtime(
        thread.chat
    ).error = "The sandbox has no agent CLI."  # its last start failed
    assert threaded.coordinators.thread_runs()[thread.id].failed

    threaded.routing.coordinators_changed()
    await threaded.settled()

    assert told == [1]


# An agent that exited: a wait like the others.


def ended(task_id: int = 44, since: datetime = T0) -> Wait:
    return Wait(
        f"task:{task_id}:ended",
        WaitKind.ENDED,
        task_id,
        3,
        "w1",
        since,
        person="ann",
        task_owner="ann",
    )


def exited_44(desk: Desk) -> None:
    task = desk.tasks.tasks[44]
    gone = SessionView(
        "s7",
        "build",
        "Builder",
        "in_progress",
        "exited",
        "session-7",
        ended_at=T0,
        end_reason="its agent exited",
        owner="ann",
    )
    desk.tasks.tasks[44] = dataclasses.replace(task, held=None, sessions=(gone,))


async def test_an_exited_agent_wakes_its_project_s_coordinator_saying_when_it_exited_and_what_to_do(
    desk,
):
    exited_44(desk)

    route = desk.routing.route(ended())
    await desk.settled()

    assert route == Route(On.COORDINATOR, WEB_HOLDS)
    [woke] = await desk.woke()
    assert woke.startswith(
        '#44 "Talking" (web) waits on someone: an agent session ended, with nothing in its place.'
    )
    assert "The inbox says: Builder exited at 09:00 UTC: its agent exited." in woke
    assert "It began at 09:00 UTC; it reaches your person at 09:10 UTC" in woke
    assert (
        "`coordinator_show(task=44)`" in woke
        and '`coordinator_resume(task=44, agent="build")`' in woke
    )
    assert (
        "`coordinator_escalate(task=44, why=...)`" in woke
        and "Read the agent's session" not in woke
    )


async def test_an_exited_agent_s_wake_names_the_worker_not_a_newer_helper_that_exited_beside_it(
    desk,
):
    exited_44(desk)
    task = desk.tasks.tasks[44]
    helper = SessionView(
        "s8",
        "pair",
        "Pair",
        "in_progress",
        "exited",
        "session-8",
        ended_at=T0 + MIN,
        end_reason="the service restarted",
        role="helps",
        owner="ann",
    )
    desk.tasks.tasks[44] = dataclasses.replace(task, sessions=(helper, *task.sessions))

    desk.routing.route(ended())
    await desk.settled()

    [woke] = await desk.woke()
    assert "The inbox says: Builder exited at 09:00 UTC: its agent exited." in woke
    assert (
        '`coordinator_resume(task=44, agent="build")`' in woke
        and 'agent="pair"' not in woke
    )


async def test_an_exited_agent_in_a_project_without_its_coordinator_on_is_yours():
    desk = Desk(CoordinatorConfig(API, enabled=True))
    await desk.routing.start()

    assert desk.routing.route(ended()) == Route()
    await desk.settled()
    assert desk.parts.launcher.launches == []


async def test_an_exited_agent_reaches_you_at_the_timeout(desk):
    exited_44(desk)
    desk.routing.route(ended())
    await desk.settled()
    desk.now = T0 + 10 * MIN

    assert desk.routing.route(ended()) == Route(On.YOU, WEB_HOLDS, timed_out=True)


async def test_an_exited_agent_is_escalated_up_the_chain(desk):
    exited_44(desk)
    desk.routing.route(ended())
    await desk.settled()
    desk.now = T0 + 3 * MIN

    to, count = await desk.routing.escalate(
        desk.parts.places.places_by_key[WEB.scope], 44, "It exits at every start."
    )
    await desk.settled()

    assert (to, count) == ("Coordinator · acme", 1)
    assert desk.routing.route(ended()) == Route(
        On.COORDINATOR,
        ACME_HOLDS,
        escalated_by="Coordinator · acme/web",
        why="It exits at every start.",
    )
    [woke] = await desk.woke(ACME)
    assert "an agent session ended, with nothing in its place" in woke


async def test_an_exited_agent_on_a_task_a_thread_follows_wakes_the_thread(threaded):
    thread = await threaded.opened()
    threaded.setup.now = THREAD_AT + 2 * MIN

    route = threaded.routing.route(ended(since=THREAD_AT + MIN))
    await threaded.settled()

    assert route == Route(On.COORDINATOR, FIX_THE_CI)
    [woke] = threaded.logged(thread=thread.id)
    assert "an agent session ended, with nothing in its place" in woke.text
    assert (
        "hand it to your person with `coordinator_escalate(task=44, why=...)`"
        in woke.text
    )
