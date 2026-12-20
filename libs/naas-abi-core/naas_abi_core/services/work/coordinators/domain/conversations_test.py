from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_conversation_log import (
    InMemoryConversationLog,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.log_open_items import (
    LogOpenItems,
)
from naas_abi_core.services.work.coordinators.domain.conversations import (
    DOWN_ONLY,
    NOT_TO_ORGANISATION,
    Conversations,
)
from naas_abi_core.services.work.coordinators.domain.coordinators import OFF
from naas_abi_core.services.work.coordinators.domain.coordinators_test import (
    ACME,
    ACME_PLACE,
    API,
    ORG,
    ORG_PLACE,
    WEB,
    WEB_PLACE,
    Parts,
    idle,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    MAX_MESSAGE,
    CoordinatorConfig,
    CoordinatorKey,
    CoordinatorNotFound,
    EntryKind,
    InvalidRequest,
    Kind,
    LogCounts,
    NewEntry,
    OutOfScope,
    Place,
    ScopeProject,
    StartRefused,
    project_key,
    workspace_key,
)

pytestmark = pytest.mark.anyio

AT = datetime(2026, 11, 11, 9, 30, tzinfo=UTC)
ALL_ON = (
    CoordinatorConfig(WEB, enabled=True),
    CoordinatorConfig(API, enabled=True),
    CoordinatorConfig(ACME, enabled=True),
    CoordinatorConfig(ORG, enabled=True),
)


class Chat:
    """The coordinators over in-memory parts, with their conversations, whose open items are their unanswered messages."""

    def __init__(self, *configs) -> None:
        self.parts = Parts(*(configs or ALL_ON))
        self.log = InMemoryConversationLog()
        self.parts.items = LogOpenItems(self.log)
        self.coordinators = self.parts.coordinators()
        self.heard: list = []
        self.conversations = Conversations(
            self.log, self.coordinators, self.parts.places, self.parts.items, lambda: AT
        )
        self.conversations.on_entry(self.heard.append)

    @property
    def briefs(self) -> list[str]:
        return [text for _, text in self.parts.launcher.briefs]

    async def entries(self, key=WEB):
        return (await self.conversations.page(key))[0]

    async def settled(self):
        await self.coordinators.settled()


@pytest.fixture
async def chat():
    chat = Chat()
    yield chat
    await chat.coordinators.close()


async def test_its_person_s_message_wakes_a_sleeping_coordinator_with_it_typed_in(chat):
    entry = await chat.conversations.message(
        WEB, "Ada", "  Look at #44, it is stuck.  ", by="ann"
    )
    await chat.settled()

    assert (entry.kind, entry.text, entry.author, entry.at) == (
        EntryKind.YOU,
        "Look at #44, it is stuck.",
        "Ada",
        AT,
    )
    assert [launch.place.key for launch in chat.parts.launcher.launches] == [WEB]
    # A fresh start works on its brief first; the message goes in once it is idle.
    await idle(chat.parts, chat.coordinators)
    assert chat.briefs == ["From Ada:\n\nLook at #44, it is stuck."]
    assert await chat.entries() == [entry]


async def test_only_its_person_s_message_starts_again_a_coordinator_refused_for_good(
    chat,
):
    """Its agent never starts, in a way a retry cannot clear (no login of its person can run its program). A message
    of another agent (its person's Master, the workspace's coordinator, a notice of the organisation's), or one written
    for its person but not in person, queues its text and starts nothing: else each one starts a fresh session that
    fails again. Its person's own message starts it again."""
    chat.parts.launcher.refusing = "No login of yours can run this profile"
    await chat.conversations.message(WEB, "Ada", "Look at #44.", by="ann")
    await chat.settled()
    chat.coordinators.sessions_changed({"session-5"})
    await chat.settled()
    assert len(chat.parts.launcher.launches) == 1
    assert "No login of yours" in ((await chat.coordinators.state(WEB)).error or "")

    await chat.conversations.from_master(WEB, "Stop #45's reviewer.", person="ann")
    await chat.conversations.send(ACME_PLACE, "web", "Hold #44 until api lands.")
    await chat.conversations.notify(
        ORG_PLACE, WEB, "the organisation coordinator", "Added #12 in Incoming.", 12
    )
    # Written for them but not in person (an agent's session key, a personal API key): it waits too.
    await chat.conversations.message(WEB, "Ada", "Any news?", by="ann", in_person=False)
    await chat.settled()
    assert len(chat.parts.launcher.launches) == 1
    assert (await chat.coordinators.state(WEB)).queued == 5

    chat.parts.launcher.refusing = None
    await chat.conversations.message(WEB, "Ada", "Try again.", by="ann")
    await chat.settled()
    assert len(chat.parts.launcher.launches) == 2


async def test_a_person_writes_to_their_own_coordinators_alone(chat):
    """bob writes to none of ann's coordinators, nor finds one; his own chain is his, all off until he switches it on."""
    with pytest.raises(OutOfScope, match="their own coordinators alone"):
        await chat.conversations.message(WEB, "Bob", "Hello", by="bob")
    with pytest.raises(OutOfScope):
        await chat.conversations.from_master(WEB, "Hello", person="bob")
    assert (await chat.conversations.find("web", "bob")).key == WEB.of("bob")
    assert not any(
        state.enabled for state, _ in await chat.conversations.overview("bob")
    )
    assert await chat.entries() == []


async def test_a_message_without_an_author_is_its_person_s(chat):
    entry = await chat.conversations.message(WEB, "  ", "Hello", by="ann")

    assert entry.author == "your person"
    assert (await chat.parts.reasons.pending(WEB))[
        0
    ].text == "From your person:\n\nHello"


async def test_a_message_to_a_coordinator_that_is_off_is_refused_and_not_kept():
    chat = Chat(CoordinatorConfig(WEB, enabled=False))

    with pytest.raises(StartRefused, match=OFF):
        await chat.conversations.message(WEB, "Ada", "Hello", by="ann")

    assert await chat.entries() == [] and chat.heard == []
    assert chat.parts.launcher.launches == []


@pytest.mark.parametrize("text", ["", "   \n ", None, "x" * (MAX_MESSAGE + 1)])
async def test_an_empty_or_overlong_message_is_refused(chat, text):
    with pytest.raises(InvalidRequest):
        await chat.conversations.message(WEB, "Ada", text, by="ann")

    assert await chat.entries() == []


async def test_a_message_to_no_coordinator_is_not_found(chat):
    with pytest.raises(CoordinatorNotFound):
        await chat.conversations.message(
            CoordinatorKey(Kind.PROJECT, 99, "ann"), "Ada", "Hello", by="ann"
        )


async def test_the_owner_s_wake_logs_what_woke_it(chat):
    await chat.conversations.wake(WEB, " #44 is blocked ")

    [entry] = await chat.entries()
    assert (entry.kind, entry.text) == (EntryKind.WOKE, "#44 is blocked")


async def test_the_master_s_instructions_land_in_the_target_s_chat_as_the_master_s_and_wake_it(
    chat,
):
    entry = await chat.conversations.from_master(
        API, "Stop #45's reviewer.", person="ann"
    )
    await chat.settled()

    assert (entry.key, entry.kind, entry.author, entry.recipient) == (
        API,
        EntryKind.MESSAGE,
        "the Master",
        None,
    )
    assert (await chat.parts.reasons.pending(API))[
        0
    ].text == "From the Master:\n\nStop #45's reviewer."
    assert [launch.place.key for launch in chat.parts.launcher.launches] == [API]


async def test_a_workspace_s_coordinator_writes_to_one_of_its_projects_by_name_or_id(
    chat,
):
    sent, target = await chat.conversations.send(
        ACME_PLACE, "Web", "Hold #44 until api lands."
    )

    assert target == WEB_PLACE
    assert (sent.key, sent.kind, sent.recipient, sent.author) == (
        ACME,
        EntryKind.MESSAGE,
        "Coordinator · acme/web",
        None,
    )
    [got] = await chat.entries(WEB)
    assert (got.kind, got.text, got.author, got.recipient) == (
        EntryKind.MESSAGE,
        "Hold #44 until api lands.",
        "Coordinator · acme",
        None,
    )
    assert (await chat.parts.reasons.pending(WEB))[
        0
    ].text == "From the coordinator of acme:\n\nHold #44 until api lands."

    _, by_id = await chat.conversations.send(ACME_PLACE, "4", "And you.")
    assert by_id.key == API


async def test_messages_only_go_down(chat):
    with pytest.raises(OutOfScope, match="only go down"):
        await chat.conversations.send(WEB_PLACE, "api", "Look at #45.")

    assert DOWN_ONLY in str(OutOfScope(DOWN_ONLY))
    assert await chat.entries(API) == [] and chat.parts.launcher.launches == []


async def test_a_workspace_s_coordinator_can_t_write_to_another_workspace_s_project(
    chat,
):
    other = Place(
        workspace_key("w2", "ann"),
        "w2",
        "globex",
        None,
        (ScopeProject(7, "docs", "globex", "w2"),),
        organisation_id="o1",
    )
    docs = Place(
        project_key(7, "ann"),
        "w2",
        "globex",
        "docs",
        other.projects,
        organisation_id="o1",
    )
    chat.parts.places.places_by_key[docs.key.scope] = docs

    with pytest.raises(OutOfScope, match="isn't one of your projects"):
        await chat.conversations.send(other, "web", "Hello")
    with pytest.raises(OutOfScope):
        await chat.conversations.send(ACME_PLACE, "docs", "Hello")


async def test_a_message_down_to_a_coordinator_that_is_off_is_refused_and_kept_nowhere():
    chat = Chat(CoordinatorConfig(ACME, enabled=True))

    with pytest.raises(StartRefused, match=OFF):
        await chat.conversations.send(ACME_PLACE, "web", "Hello")

    assert await chat.entries(ACME) == [] and await chat.entries(WEB) == []


async def test_a_reply_answers_every_message_said_before_it(chat):
    await chat.conversations.message(WEB, "Ada", "One", by="ann")
    await chat.conversations.from_master(WEB, "Two", person="ann")
    assert (await chat.conversations.counts(WEB)).open_items == 2

    reply = await chat.conversations.reply(WEB, "Both handled.", task_id=44)

    assert (reply.kind, reply.text, reply.task_id) == (
        EntryKind.REPLY,
        "Both handled.",
        44,
    )
    assert (await chat.conversations.counts(WEB)).open_items == 0


async def test_unread_counts_what_the_coordinator_says_until_the_owner_reads_it(chat):
    await chat.conversations.message(WEB, "Ada", "One", by="ann")
    first = await chat.conversations.reply(WEB, "Done.")
    await chat.conversations.action(WEB, "Answered #44's prompt.", task_id=44)
    await chat.log.add(
        NewEntry(WEB, EntryKind.ESCALATION, "Task 45 needs you.", AT, task_id=45)
    )

    assert await chat.conversations.counts(WEB) == LogCounts(
        unread=2, escalations=1, open_items=0
    )
    assert await chat.conversations.mark_read(WEB, first.id, "ann") == LogCounts(
        unread=1, escalations=1, open_items=0
    )
    assert chat.heard[-1] is None  # only its counts changed


async def test_another_person_marks_nothing_read(chat):
    newest = await chat.conversations.reply(WEB, "One")

    with pytest.raises(OutOfScope, match="their own coordinators alone"):
        await chat.conversations.mark_read(WEB, newest.id, "bob")
    assert (await chat.conversations.counts(WEB)).unread == 1


async def test_a_read_mark_never_runs_ahead_of_the_newest_entry(chat):
    newest = await chat.conversations.reply(WEB, "One")

    await chat.conversations.mark_read(WEB, newest.id + 100, "ann")
    await chat.conversations.reply(WEB, "Two")

    assert (await chat.conversations.counts(WEB)).unread == 1


async def test_each_entry_is_heard_as_it_is_added_until_the_listener_stops(chat):
    later: list = []
    stop = chat.conversations.on_entry(later.append)
    message = await chat.conversations.message(WEB, "Ada", "One", by="ann")
    stop()
    stop()
    reply = await chat.conversations.reply(WEB, "Done.")

    assert chat.heard == [message, reply]
    assert later == [message]


async def test_the_log_comes_in_pages_newest_first_each_oldest_first(chat):
    added = [await chat.conversations.reply(WEB, f"#{n}") for n in range(5)]

    assert await chat.conversations.page(WEB, limit=2) == (added[3:], True)
    assert await chat.conversations.page(WEB, before=added[3].id, limit=2) == (
        added[1:3],
        True,
    )
    assert await chat.conversations.page(WEB, before=added[1].id, limit=2) == (
        added[:1],
        False,
    )
    assert await chat.conversations.since(WEB, added[2].id) == added[3:]


@pytest.mark.parametrize(
    "before, limit",
    [(0, 10), (True, 10), ("3", 10), (None, 0), (None, 201), (None, True)],
)
async def test_a_page_asked_for_wrongly_is_refused(chat, before, limit):
    with pytest.raises(InvalidRequest):
        await chat.conversations.page(WEB, before=before, limit=limit)


async def test_the_log_of_no_coordinator_is_not_found(chat):
    with pytest.raises(CoordinatorNotFound):
        await chat.conversations.page(CoordinatorKey(Kind.PROJECT, 99, "ann"))


async def test_an_unanswered_message_keeps_its_coordinator_awake(chat):
    await chat.conversations.message(WEB, "Ada", "One", by="ann")
    await chat.settled()
    await idle(chat.parts, chat.coordinators)
    await idle(chat.parts, chat.coordinators, after=60 * 60)

    await chat.coordinators.tick()
    assert (await chat.parts.sessions.get(WEB)).live

    await chat.conversations.reply(WEB, "Done.")
    chat.parts.clock.now += 16 * 60
    await chat.coordinators.tick()
    assert not (await chat.parts.sessions.get(WEB)).live


async def test_the_overview_has_every_coordinator_with_its_counts(chat):
    await chat.conversations.reply(WEB, "Hi")

    overview = {
        state.key: counts
        for state, counts in await chat.conversations.overview(person="ann")
    }

    assert overview[WEB] == LogCounts(unread=1) and overview[ACME] == LogCounts()


@pytest.mark.parametrize(
    "target, key",
    [
        ("web", WEB),
        ("API", API),
        ("acme", ACME),
        ("acme/web", WEB),
        ("project:4", API),
        ("project:api", API),
        ("workspace:w1", ACME),
        ("workspace:acme", ACME),
        ("organisation", ORG),
        ("Organisation", ORG),
        (" ORGANISATION ", ORG),
    ],
)
async def test_the_master_names_a_coordinator_by_name_or_kind_and_id(chat, target, key):
    assert (await chat.conversations.find(target, person="ann")).key == key


@pytest.mark.parametrize(
    "target, why",
    [
        ("", "Name the coordinator"),
        ("globex", "No coordinator"),
        ("3", "No coordinator"),
    ],
)
async def test_a_name_that_matches_none_is_refused_with_the_names(chat, target, why):
    with pytest.raises(InvalidRequest, match=why):
        await chat.conversations.find(target, person="ann")


async def test_a_name_several_answer_to_is_refused(chat):
    chat.parts.places.places_by_key[project_key(5, "ann").scope] = Place(
        project_key(5, "ann"),
        "w1",
        "acme",
        "acme",
        (ScopeProject(5, "acme", "acme", "w1"),),
        organisation_id="o1",
    )

    with pytest.raises(InvalidRequest, match="Several coordinators"):
        await chat.conversations.find("acme", person="ann")
    assert (await chat.conversations.find("workspace:acme", person="ann")).key == ACME


# The organisation coordinator


@pytest.mark.parametrize(
    "target, key",
    [("acme", ACME), ("workspace:w1", ACME), ("acme/api", API), ("project:web", WEB)],
)
async def test_the_organisation_coordinator_writes_to_any_workspace_s_or_project_s_coordinator(
    chat, target, key
):
    sent, place = await chat.conversations.send(
        ORG_PLACE, target, "  Ship #45 first.  "
    )

    assert place.key == key
    assert (sent.key, sent.kind, sent.text, sent.recipient, sent.author) == (
        ORG,
        EntryKind.MESSAGE,
        "Ship #45 first.",
        place.label,
        None,
    )
    [got] = await chat.entries(key)
    assert (got.kind, got.author, got.recipient) == (
        EntryKind.MESSAGE,
        "Organisation coordinator",
        None,
    )
    assert (await chat.parts.reasons.pending(key))[
        0
    ].text == "From the organisation coordinator:\n\nShip #45 first."


async def test_nothing_writes_to_the_organisation_coordinator_but_the_owner_and_the_master(
    chat,
):
    with pytest.raises(
        OutOfScope, match="nothing sends to the organisation coordinator"
    ):
        await chat.conversations.send(ORG_PLACE, "organisation", "Hello me")
    with pytest.raises(OutOfScope, match="isn't one of your projects"):
        await chat.conversations.send(ACME_PLACE, "organisation", "Hello")
    with pytest.raises(OutOfScope, match="only go down"):
        await chat.conversations.send(WEB_PLACE, "organisation", "Hello")
    assert (
        NOT_TO_ORGANISATION
        and await chat.entries(ORG) == []
        and await chat.parts.reasons.pending(ORG) == []
    )

    await chat.conversations.message(ORG, "Ada", "Hello", by="ann")
    await chat.conversations.from_master(ORG, "Hello from the Master", person="ann")
    assert [(e.kind, e.author) for e in await chat.entries(ORG)] == [
        (EntryKind.YOU, "Ada"),
        (EntryKind.MESSAGE, "the Master"),
    ]


async def test_the_organisation_s_message_to_a_coordinator_that_is_off_is_refused_and_kept_nowhere():
    chat = Chat(CoordinatorConfig(ORG, enabled=True))

    with pytest.raises(StartRefused, match=OFF):
        await chat.conversations.send(ORG_PLACE, "api", "Hello")
    with pytest.raises(InvalidRequest, match="No coordinator"):
        await chat.conversations.send(ORG_PLACE, "nowhere", "Hello")

    assert await chat.entries(ORG) == [] and await chat.entries(API) == []
    await chat.coordinators.close()


async def test_the_master_names_the_organisation_coordinator_organisation(chat):
    assert await chat.conversations.name(ORG) == "organisation"
    assert (
        next(state.key for state, _ in await chat.conversations.overview(person="ann"))
        == ORG
    )


async def test_a_bare_organisation_always_names_the_organisation_coordinator(chat):
    named = Place(
        workspace_key("w7", "ann"),
        "w7",
        "organisation",
        None,
        (ScopeProject(8, "organisation", "organisation", "w7"),),
        organisation_id="o1",
    )
    chat.parts.places.places_by_key[named.key.scope] = named
    chat.parts.places.places_by_key[project_key(8, "ann").scope] = Place(
        project_key(8, "ann"),
        "w7",
        "organisation",
        "organisation",
        (ScopeProject(8, "organisation", "organisation", "w7"),),
        organisation_id="o1",
    )

    assert (await chat.conversations.find("organisation", person="ann")).key == ORG
    assert (await chat.conversations.find(" ORGANISATION ", person="ann")).key == ORG
    assert (
        await chat.conversations.find("workspace:organisation", person="ann")
    ).key == named.key
    assert (
        await chat.conversations.find("project:organisation", person="ann")
    ).key == project_key(8, "ann")
    assert (
        await chat.conversations.find("organisation/organisation", person="ann")
    ).key == project_key(8, "ann")
    assert await chat.conversations.name(ORG) == "organisation"


# What another coordinator tells a project's coordinator


async def test_a_notice_wakes_a_coordinator_that_is_on_with_it_marked_and_keeps_it_in_its_chat(
    chat,
):
    entry = await chat.conversations.notify(
        ORG_PLACE,
        API,
        "the organisation coordinator",
        'Added #12 "Export" in Incoming.',
        12,
    )
    await chat.settled()

    assert (entry.kind, entry.author, entry.text, entry.task_id) == (
        EntryKind.MESSAGE,
        "Organisation coordinator",
        'Added #12 "Export" in Incoming.',
        12,
    )
    assert [(e.kind, e.author) for e in await chat.entries(API)] == [
        (EntryKind.MESSAGE, "Organisation coordinator")
    ]
    assert (await chat.parts.sessions.get(API)).live
    assert [r.text for r in await chat.parts.reasons.pending(API)] == [
        'From the organisation coordinator:\n\nAdded #12 "Export" in Incoming.'
    ]
    assert await chat.entries(ORG) == []  # the sender logs what it did itself


async def test_a_notice_to_a_coordinator_that_is_off_is_dropped_and_starts_nothing():
    chat = Chat(CoordinatorConfig(WEB, enabled=True))
    try:
        assert (
            await chat.conversations.notify(
                ACME_PLACE, API, "the acme coordinator", "Added #12."
            )
            is None
        )

        assert (
            await chat.entries(API) == [] and await chat.parts.sessions.get(API) is None
        )
    finally:
        await chat.coordinators.close()


async def test_a_notice_to_a_coordinator_that_can_t_start_is_dropped(chat):
    del chat.parts.places.places_by_key[API.scope]  # api left the catalog

    assert (
        await chat.conversations.notify(
            ORG_PLACE, API, "the organisation coordinator", "Added #12."
        )
        is None
    )
    assert chat.log._of(API) == []


def test_a_master_s_message_is_marked_by_whose_master_it_is():
    """The owner's Master, a coordinator's own Master, another coordinator's Master."""
    from naas_abi_core.services.work.coordinators.domain.conversations import (
        master_author,
    )
    from naas_abi_core.services.work.coordinators.domain.models import MasterSender

    own = MasterSender(WEB, 12, "Coordinator · acme/web")

    assert master_author(None, WEB) == "the Master"
    assert master_author(own, WEB) == "your Master (request 12)"
    assert (
        master_author(own, ACME) == "the Master of Coordinator · acme/web (request 12)"
    )
    assert master_author(MasterSender(WEB), WEB) == "your Master"


async def test_what_it_queues_says_whether_it_is_a_message_and_its_task():
    """Messages go in first, then reasons about the tasks closest to Done. A coordinator's wake is held at its brief,
    so each one waits in its queue as it came."""
    chat = Chat()
    await chat.conversations.message(WEB, "Ada", "Hello", by="ann")
    await chat.conversations.from_master(WEB, "Do this", person="ann")
    await chat.conversations.wake(WEB, "Task 44 waits on a prompt", 44)
    await chat.conversations.wake(
        WEB, "Look at the board", message=True
    )  # what you write in a Wake
    await chat.conversations.send(ACME_PLACE, "web", "From above")
    await chat.conversations.notify(
        ORG_PLACE, WEB, "the organisation coordinator", "Added #12.", 12
    )

    queued = await chat.parts.reasons.pending(WEB)

    assert [(r.message, r.task_id) for r in queued] == [
        (True, None),
        (True, None),
        (False, 44),
        (True, None),
        (True, None),
        (True, 12),
    ]
