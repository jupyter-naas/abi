import asyncio
import logging

import pytest

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.coordinators.domain.coordinators_test import (
    ACME,
    ACME_PLACE,
    ORG,
    ORG_PLACE,
    WEB,
    WEB_PLACE,
    idle,
)
from naas_abi_core.services.work.coordinators.domain.masters import Masters
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorConfig,
    EntryKind,
    InvalidRequest,
    MasterNews,
    NotDelivered,
    OutOfScope,
    RequestOutcome,
    StartRefused,
)
from naas_abi_core.services.work.coordinators.domain.request_models import (
    MASTER_IDLE_MINUTES,
    MAX_MASTER_MESSAGE,
    MAX_OPEN_REQUESTS,
    MAX_REQUEST_REASON,
    NoMaster,
    RequestKind,
    RequestRefused,
    RequestState,
)
from naas_abi_core.services.work.coordinators.domain.requests_test import WHY, Desk
from naas_abi_core.services.work.master.domain.models import IDLE_STOP_MINUTES

pytestmark = pytest.mark.anyio

ANN = Actor("ann", "Ann")  # the person of every coordinator here

DIAGNOSIS = "The board says #1 landed, the forge has no merge: the landings table may hold two rows for it."
REFUSED = "Choose the Master's project in Settings first: the one holding web's code."


@pytest.fixture
async def desk():
    desk = Desk()
    yield desk
    await desk.talk.close()
    await desk.coordinators.close()


async def ask(desk, task_id=None, reason=DIAGNOSIS, place=WEB_PLACE):
    request, _ = await desk.talk.ask(place, task_id, reason)
    return request


async def approved(desk, place=WEB_PLACE, live=True):
    """A Master asked for, approved, and (unless told) live."""
    request = await ask(desk, place=place)
    await desk.requests.approve(request.id, by=ANN)
    if live:
        desk.masters.run(place.key)
    return request


async def switch_off(desk, key=WEB):
    await desk.parts.store.save_config(CoordinatorConfig(key, enabled=False))


# Asking


async def test_a_master_request_is_kept_open_logged_and_wakes_no_one(desk):
    request = await ask(desk)

    assert (
        request.kind,
        request.state,
        request.key,
        request.task_id,
        request.steps,
        request.reason,
    ) == (RequestKind.MASTER, RequestState.OPEN, WEB, None, (), DIAGNOSIS)
    assert request.says == "start a Master for it"
    assert await desk.requests.open() == [request]
    assert await desk.chat() == [
        (
            EntryKind.REQUEST,
            f"Asks for a Master of its own: {DIAGNOSIS}",
            None,
            RequestOutcome(request.id, (), "open", 0, DIAGNOSIS, kind="master"),
        )
    ]
    assert desk.masters.started == [] and await desk.woken() == []
    assert (
        await desk.conversations.counts(WEB)
    ).requests == 1  # counted with the others


async def test_a_master_request_may_name_a_task_of_its_scope(desk):
    request = await ask(desk, desk.done)

    assert (request.task_id, request.stage, request.changed_at) == (
        desk.done,
        "done",
        None,
    )
    assert (await desk.chat())[-1][:3] == (
        EntryKind.REQUEST,
        f"Asks for a Master of its own about #{desk.done}: {DIAGNOSIS}",
        desk.done,
    )


async def test_a_reason_is_needed_and_kept_short(desk):
    with pytest.raises(InvalidRequest, match="diagnosis, which the Master starts from"):
        await ask(desk, reason="  ")
    with pytest.raises(InvalidRequest, match="4,000"):
        await ask(desk, reason="x" * (MAX_REQUEST_REASON + 1))
    assert await desk.requests.open() == []


async def test_a_task_it_names_must_be_in_scope_on_the_board_and_a_number(desk):
    with pytest.raises(OutOfScope, match="outside your scope"):
        await ask(desk, desk.elsewhere)
    with pytest.raises(InvalidRequest, match="archived"):
        await ask(desk, desk.archived)
    with pytest.raises(InvalidRequest, match="No task #99"):
        await ask(desk, 99)
    with pytest.raises(InvalidRequest, match="`task` takes a task number"):
        await ask(desk, "44")
    assert await desk.requests.open() == []


async def test_a_new_ask_replaces_its_own_open_master_request(desk):
    first = await ask(desk)

    second, replaced = await desk.talk.ask(WEB_PLACE, desk.review, "Better: #2 too.")

    assert (replaced.id, replaced.state, replaced.outcome) == (
        first.id,
        RequestState.REPLACED,
        f"replaced by request {second.id}",
    )
    assert await desk.requests.open() == [second]
    assert [(e[1], e[3].state) for e in await desk.chat()][1:] == [
        (
            f"Request {first.id} for a Master was replaced by request {second.id}.",
            "replaced",
        ),
        (f"Asks for a Master of its own about #{desk.review}: Better: #2 too.", "open"),
    ]


async def test_another_coordinator_s_master_request_is_its_own(desk):
    theirs = await ask(desk, place=ACME_PLACE)
    mine = await ask(desk)

    assert await desk.requests.open() == [theirs, mine]


@pytest.mark.parametrize("live", [False, True])
async def test_asking_while_its_master_runs_is_refused_saying_to_send(desk, live):
    request = await approved(desk, live=live)

    with pytest.raises(
        RequestRefused,
        match=f"Your Master \\(request {request.id}\\) is {'live' if live else 'starting'}.*coordinator_master_send",
    ):
        await ask(desk)
    assert await desk.requests.open() == []


async def test_once_its_master_ended_it_may_ask_again(desk):
    await approved(desk)
    desk.masters.end(WEB, "finished", "Fixed.")

    assert (await ask(desk)).state is RequestState.OPEN


async def test_it_counts_toward_the_cap_and_a_replacement_doesn_t(desk):
    for _ in range(MAX_OPEN_REQUESTS):
        await desk.ask(desk.tasks.add(3, owner_id="ann"), ["land"])

    with pytest.raises(RequestRefused, match="10 requests open"):
        await ask(desk)

    await desk.requests.decline((await desk.requests.open())[0].id, by=ANN)
    first = await ask(desk)
    second = await ask(desk)  # replaces the first: still 10 open
    assert [r.id for r in await desk.requests.open() if r.for_master] == [second.id]
    assert (await desk.store.get(first.id)).state is RequestState.REPLACED
    with pytest.raises(RequestRefused, match="10 requests open"):
        await desk.ask(desk.tasks.add(3, owner_id="ann"), ["land"])


async def test_it_takes_no_part_in_the_one_request_per_task_rule(desk):
    theirs = await desk.ask(desk.done, ["land"], place=ACME_PLACE)
    first = await ask(
        desk, desk.done
    )  # another coordinator's steps on the task don't refuse it
    named = await ask(desk, desk.review)
    mine = await desk.ask(
        desk.review, ["land"]
    )  # its own Master's request there neither refuses nor is replaced
    other = desk.tasks.add(3, owner_id="ann")
    theirs_master = await ask(desk, other, place=ACME_PLACE)
    after = await desk.ask(
        other, ["land"]
    )  # nor does another coordinator's Master's request

    assert {r.id for r in await desk.requests.open()} == {
        theirs.id,
        named.id,
        mine.id,
        theirs_master.id,
        after.id,
    }
    assert (await desk.store.get(first.id)).state is RequestState.REPLACED


async def test_every_coordinator_kind_asks():
    desk = Desk(
        CoordinatorConfig(WEB, enabled=True),
        CoordinatorConfig(ACME, enabled=True),
        CoordinatorConfig(ORG, enabled=True),
    )
    try:
        for place in (WEB_PLACE, ACME_PLACE, ORG_PLACE):
            request = await ask(desk, place=place)
            await desk.requests.approve(request.id, by=ANN)

        assert [key for key, _, _ in desk.masters.started] == [WEB, ACME, ORG]
    finally:
        await desk.coordinators.close()


async def test_without_masters_no_coordinator_asks_for_one(desk):
    from naas_abi_core.services.work.coordinators.domain.requests import Requests

    requests = Requests(
        desk.store, desk.coordinators, desk.conversations, desk.parts.places, desk.tasks
    )

    with pytest.raises(RequestRefused, match="starts no Master"):
        await requests.ask_master(WEB_PLACE, None, DIAGNOSIS)


# Approve and Decline


async def test_approve_starts_a_fresh_master_and_wakes_the_coordinator_saying_how_to_talk_to_it(
    desk,
):
    request = await ask(desk)

    settled = await desk.requests.approve(request.id, by=ANN)

    assert (settled.state, settled.outcome) == (
        RequestState.APPROVED,
        "A Master is starting for it.",
    )
    assert desk.masters.started == [(WEB, request.id, DIAGNOSIS)]
    assert (await desk.chat())[-1] == (
        EntryKind.REQUEST,
        f"Request {request.id} for a Master: your person approved it. A Master is starting for it.",
        None,
        RequestOutcome(
            request.id,
            (),
            "approved",
            0,
            "A Master is starting for it.",
            True,
            "master",
        ),
    )
    [woke] = await desk.woken()
    assert woke.startswith(
        f"Your person approved your request {request.id} for a Master. A Master is starting for it."
    )
    for said in (
        f'"From your Master (request {request.id}):"',
        "`coordinator_master_send`",
        "waits for your person's approval too",
    ):
        assert said in woke
    assert await desk.requests.open() == []


async def test_approve_refused_at_start_leaves_it_open_and_says_why(desk):
    request = await ask(desk)
    desk.masters.refusal = REFUSED

    with pytest.raises(StartRefused, match="Choose the Master's project"):
        await desk.requests.approve(request.id, by=ANN)

    assert await desk.requests.open() == [request]
    assert len(await desk.chat()) == 1 and await desk.woken() == []
    desk.masters.refusal = None  # its person chose one: Approve again
    assert (
        await desk.requests.approve(request.id, by=ANN)
    ).state is RequestState.APPROVED


async def test_approve_never_goes_stale_because_its_task_moved(desk):
    request = await ask(desk, desk.review)
    desk.tasks.change(desk.review, stage="done")

    assert (
        await desk.requests.approve(request.id, by=ANN)
    ).state is RequestState.APPROVED


async def test_approve_after_its_coordinator_was_switched_off_goes_stale_and_starts_nothing(
    desk, caplog
):
    caplog.set_level(logging.INFO)
    request = await ask(desk)
    await switch_off(desk)

    settled = await desk.requests.approve(request.id, by=ANN)

    assert (settled.state, settled.outcome) == (
        RequestState.STALE,
        "its coordinator was switched off",
    )
    assert desk.masters.started == []
    assert (
        (await desk.chat())[-1][1]
        == f"Request {request.id} for a Master went stale: its coordinator was switched off. No Master started."
    )
    assert await desk.woken() == [] and "switched off, so it isn't woken" in caplog.text
    assert (
        await desk.coordinators.state(WEB)
    ).error is None  # off, not refused: no error to show


async def test_the_tick_s_stale_master_request_leaves_a_coordinator_that_is_off_without_an_error(
    desk, caplog
):
    caplog.set_level(logging.INFO)
    await ask(desk)
    await switch_off(desk)

    await desk.requests.tick()

    assert await desk.woken() == [] and "switched off, so it isn't woken" in caplog.text
    assert (await desk.coordinators.state(WEB)).error is None


async def test_a_start_told_at_once_reaches_the_chat_and_the_coordinator_after_the_approval(
    desk,
):
    """An agent session refused at once: its `failed` is told while Approve still runs. It waits for the approval's entry and wake."""
    request = await ask(desk)
    start = desk.masters.start

    async def failing_at_once(place, request_id, reason, by=None):
        started = await start(place, request_id, reason)
        told = asyncio.create_task(
            desk.talk.told(
                place.key, request_id, "failed", "The sandbox refused the session."
            )
        )
        await asyncio.sleep(0)  # it runs now, before Approve goes on
        assert not told.done()  # it waits for the approval
        desk.pending.append(told)
        return started

    desk.masters.start = failing_at_once
    desk.pending = []

    await desk.requests.approve(request.id, by=ANN)
    await asyncio.gather(*desk.pending)

    assert [
        (e[0], (e[3] or e[4]).state if e[3] else e[4].life)
        for e in await desk.full_chat()
    ][1:] == [
        (EntryKind.REQUEST, "approved"),
        (EntryKind.MASTER, "failed"),
    ]
    woke = await desk.woken()
    assert len(woke) == 2
    assert woke[0].startswith(
        f"Your person approved your request {request.id} for a Master."
    )
    assert woke[1].startswith(
        f"Your Master (request {request.id}) didn't start: The sandbox refused the session."
    )


async def test_decline_starts_nothing_and_wakes_it_with_the_reason(desk):
    request = await ask(desk, desk.done)

    declined = await desk.requests.decline(
        request.id, "Fix it by hand: task.note on #1.", by=ANN
    )

    assert (declined.state, declined.outcome) == (
        RequestState.DECLINED,
        "Fix it by hand: task.note on #1.",
    )
    assert desk.masters.started == []
    assert (await desk.chat())[-1][1] == (
        f"Request {request.id} for a Master about #{desk.done}: your person declined it: Fix it by hand: task.note on #1."
    )
    assert await desk.woken() == [
        f"Your person declined your request {request.id} for a Master about #{desk.done}: Fix it by hand: task.note on #1."
    ]
    with pytest.raises(RequestRefused, match="declined already"):
        await desk.requests.approve(request.id, by=ANN)


async def test_the_tick_makes_a_master_request_stale_once_its_coordinator_is_off_and_no_sooner(
    desk,
):
    request = await ask(desk, desk.done)
    desk.tasks.change(desk.done, archived=True)  # its task archived changes nothing

    await desk.requests.tick()
    assert await desk.requests.open() == [request]

    await switch_off(desk)
    await desk.requests.tick()

    settled = await desk.store.get(request.id)
    assert (settled.state, settled.outcome) == (
        RequestState.STALE,
        "its coordinator was switched off",
    )
    assert (await desk.chat())[-1][
        3
    ].by_you is False  # the work service settled it: news to its person


# Talking to its Master


async def test_send_prompts_its_live_master_marked_as_the_coordinator_s_and_logs_it(
    desk,
):
    request = await approved(desk)

    entry = await desk.talk.send(WEB_PLACE, "  Look at the landings of #1.  ")

    assert desk.masters.told == [
        (WEB, "From the acme/web coordinator:\n\nLook at the landings of #1.")
    ]
    assert (entry.kind, entry.text, entry.recipient, entry.author) == (
        EntryKind.MESSAGE,
        "Look at the landings of #1.",
        f"your Master (request {request.id})",
        None,
    )
    assert not entry.addressed  # a message it sent: nothing for it to answer


@pytest.mark.parametrize(
    ("place", "mark"),
    [
        (ACME_PLACE, "From the coordinator of acme:"),
        (ORG_PLACE, "From the organisation coordinator:"),
    ],
)
async def test_send_marks_a_workspace_s_and_the_organisation_s_as_their_messages_are(
    place, mark
):
    desk = Desk(
        CoordinatorConfig(ACME, enabled=True),
        CoordinatorConfig(ORG, enabled=True),
    )
    try:
        await approved(desk, place)

        await desk.talk.send(place, "Hello.")

        assert desk.masters.told == [(place.key, f"{mark}\n\nHello.")]
    finally:
        await desk.coordinators.close()


async def test_send_with_no_live_master_is_refused_saying_what_to_do(desk):
    with pytest.raises(NoMaster, match="no Master running.*coordinator_master_ask"):
        await desk.talk.send(WEB_PLACE, "Hello")
    request = await ask(desk)
    with pytest.raises(NoMaster, match=f"request {request.id} waits for your person"):
        await desk.talk.send(WEB_PLACE, "Hello")
    await desk.requests.approve(request.id, by=ANN)
    with pytest.raises(NoMaster, match="is starting.*coordinator_master_status"):
        await desk.talk.send(WEB_PLACE, "Hello")
    desk.masters.run(WEB)
    desk.masters.end(WEB, "idle")
    with pytest.raises(NoMaster, match=r"ended \(idle\).*coordinator_master_ask"):
        await desk.talk.send(WEB_PLACE, "Hello")
    assert desk.masters.told == []


async def test_send_takes_a_message_within_its_limit(desk):
    await approved(desk)

    with pytest.raises(InvalidRequest, match="empty"):
        await desk.talk.send(WEB_PLACE, " ")
    with pytest.raises(InvalidRequest, match="4,000"):
        await desk.talk.send(WEB_PLACE, "x" * (MAX_MASTER_MESSAGE + 1))


async def test_send_the_agent_session_service_refuses_logs_nothing(desk):
    await approved(desk)

    async def refuse(key, text):
        raise NotDelivered("The agent session service didn't take it.")

    desk.masters.tell = refuse
    entries = len(await desk.chat())
    with pytest.raises(NotDelivered):
        await desk.talk.send(WEB_PLACE, "Hello")
    assert len(await desk.chat()) == entries


async def test_send_to_a_master_waiting_at_a_request_is_not_delivered_and_logs_nothing(
    desk,
):
    await approved(desk)
    desk.masters.sends = False  # its Master waits at a request: the prompt took nothing
    entries = len(await desk.chat())

    with pytest.raises(NotDelivered, match="Not sent: your Master waits at a request"):
        await desk.talk.send(WEB_PLACE, "Hello")

    assert len(await desk.chat()) == entries


async def test_status_shows_its_master_or_its_open_request(desk):
    assert await desk.talk.status(WEB_PLACE) == (None, None)

    request = await ask(desk)
    assert await desk.talk.status(WEB_PLACE) == (None, request)

    await desk.requests.approve(request.id, by=ANN)
    master, open_request = await desk.talk.status(WEB_PLACE)
    assert (master.request_id, master.starting, master.live, open_request) == (
        request.id,
        True,
        False,
        None,
    )

    desk.masters.run(WEB)
    desk.masters.end(WEB, "finished", "Fixed.")
    master, _ = await desk.talk.status(WEB_PLACE)
    assert (master.live, master.ended, master.outcome) == (False, "finished", "Fixed.")


# Its Master's life


@pytest.mark.parametrize(
    ("life", "detail", "entry", "wake"),
    [
        ("started", None, "Its Master (request 7) runs.", None),
        (
            "failed",
            "The sandbox refused the session.",
            "Its Master (request 7) didn't start: The sandbox refused the session.",
            (
                "Your Master (request 7) didn't start: The sandbox refused the session. Ask again with "
                "`coordinator_master_ask` if you still need one."
            ),
        ),
        (
            "finished",
            "Two landings of #1: removed the older.",
            "Its Master (request 7) finished: Two landings of #1: removed the older.",
            "Your Master (request 7) finished. Its outcome:\n\nTwo landings of #1: removed the older.",
        ),
        (
            "idle",
            None,
            "Its Master (request 7) stopped after 15 minutes idle, with none of its writes waiting for your person.",
            (
                "Your Master (request 7) stopped after 15 minutes with nothing to do and none of its writes waiting for your person. "
                "Ask again with `coordinator_master_ask` if you still need one."
            ),
        ),
        (
            "stopped",
            None,
            "Its person stopped its Master (request 7).",
            "Your person stopped your Master (request 7). Ask again with `coordinator_master_ask` if you still need one.",
        ),
        (
            "gone",
            None,
            "Its Master (request 7) is gone: its agent session closed outside the work service.",
            (
                "Your Master (request 7) is gone: its agent session closed outside the work service. It no longer runs. Ask again with "
                "`coordinator_master_ask` if you still need one."
            ),
        ),
    ],
)
async def test_each_life_of_its_master_is_an_entry_with_fields_and_each_ending_wakes_it(
    desk, life, detail, entry, wake
):
    await desk.talk.told(WEB, 7, life, detail)

    [logged] = (await desk.conversations.page(WEB))[0]
    assert (logged.kind, logged.text) == (EntryKind.MASTER, entry)
    assert logged.master == MasterNews(7, life, detail or "", by_you=life == "stopped")
    assert logged.unread is (
        life != "stopped"
    )  # its person's own Stop is no news to them
    assert await desk.woken() == ([wake] if wake else [])
    # None is a message: its request's outcome goes in first, as `wake_after` queued it.
    assert [r.message for r in await desk.parts.reasons.pending(WEB)] == (
        [False] if wake else []
    )


async def test_starting_says_nothing_the_approval_didn_t(desk):
    await desk.talk.told(WEB, 7, "starting", None)

    assert await desk.chat() == [] and await desk.woken() == []


async def test_a_coordinator_switched_off_isn_t_woken_but_its_chat_keeps_the_news(
    desk, caplog
):
    caplog.set_level(logging.INFO)
    await switch_off(desk)

    await desk.talk.told(WEB, 7, "finished", "Fixed.")

    assert [e[0] for e in await desk.chat()] == [EntryKind.MASTER]
    assert await desk.woken() == []
    assert "switched off, so it isn't woken" in caplog.text


async def test_the_idle_stop_it_is_told_of_is_the_master_s():
    assert MASTER_IDLE_MINUTES == IDLE_STOP_MINUTES


async def test_masters_wraps_requests_without_a_second_store(desk):
    assert isinstance(desk.talk, Masters)
    request, replaced = await desk.talk.ask(WEB_PLACE, None, WHY)
    assert (await desk.requests.get(request.id), replaced) == (request, None)


@pytest.mark.parametrize("on_task", [False, True])
async def test_an_approved_master_goes_in_before_its_finished_news_when_both_wait(
    desk, on_task
):
    """A short Master job that ends while the coordinator still works on its brief. The approval
    says how to talk to the Master; its outcome must not go in first, whether the request names a task (ranked by it)
    or not."""
    if on_task:
        desk.parts.progress.put(desk.review, "review")
    request = await ask(desk, task_id=desk.review if on_task else None)
    await desk.requests.approve(request.id, by=ANN)
    desk.masters.run(WEB)
    await desk.talk.told(WEB, request.id, "finished", "Fixed it.")
    assert (
        len(await desk.woken()) == 2
    )  # both wait: the coordinator, just started, works on its brief

    for _ in range(2):
        await idle(desk.parts, desk.coordinators)

    briefs = [text for _, text in desk.parts.launcher.briefs]
    assert len(briefs) == 2
    assert briefs[0].startswith(f"Your person approved your request {request.id}")
    assert briefs[1].startswith(f"Your Master (request {request.id}) finished.")
