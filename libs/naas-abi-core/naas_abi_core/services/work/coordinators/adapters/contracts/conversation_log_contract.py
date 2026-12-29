"""Generic tests every ConversationLog adapter must pass. Provide a `log` fixture."""

from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.coordinators.domain.models import (
    UNREAD_KINDS,
    EntryKind,
    LogTally,
    LostSession,
    MasterNews,
    NewEntry,
    ProposalOutcome,
    RequestOutcome,
    ThreadEvent,
    ThreadEventKind,
    organisation_key,
    project_key,
    workspace_key,
)

WEB = project_key(3, "ann")
ACME = workspace_key("3", "ann")
ORG = organisation_key("o1", "ann")
AT = datetime(2026, 11, 11, 9, 30, tzinfo=UTC)


def entry(
    kind=EntryKind.REPLY, text="On it.", key=WEB, minutes=0, **fields
) -> NewEntry:
    return NewEntry(key, kind, text, AT + timedelta(minutes=minutes), **fields)


class ConversationLogContract:
    async def test_it_is_empty_at_first(self, log):
        assert await log.page(WEB, None, 50) == []
        assert await log.after(WEB, 0, 50) == []
        assert await log.last(WEB, EntryKind.REPLY) == 0
        assert await log.read_up_to(WEB) == 0
        assert await log.count(WEB, 0, UNREAD_KINDS) == 0
        assert await log.addressed(WEB, 0) == 0

    async def test_an_entry_is_kept_whole(self, log):
        added = await log.add(
            entry(
                EntryKind.YOU,
                "Line one\n\n  « quoted » 🚀",
                author="Ada",
                task_id=44,
                minutes=3,
            )
        )

        assert (
            added.key,
            added.kind,
            added.text,
            added.author,
            added.recipient,
            added.task_id,
        ) == (
            WEB,
            EntryKind.YOU,
            "Line one\n\n  « quoted » 🚀",
            "Ada",
            None,
            44,
        )
        assert added.at == AT + timedelta(minutes=3)
        assert await log.page(WEB, None, 50) == [added]

    async def test_a_proposal_entry_keeps_how_it_settled_its_proposal(self, log):
        outcome = ProposalOutcome(7, "folded", True, 'into task 44: same "bug".')
        added = await log.add(
            entry(EntryKind.PROPOSAL, "web folded …", task_id=44, settled=outcome)
        )
        plain = await log.add(entry())

        assert [e.settled for e in await log.page(WEB, None, 50)] == [outcome, None]
        assert (added.settled, plain.settled) == (outcome, None)

    async def test_a_request_entry_keeps_its_request_as_fields(self, log):
        asked = RequestOutcome(
            3,
            ("landing:off", "move:done"),
            "open",
            0,
            'No commits: "fix" is in task 1444.',
        )
        ended = RequestOutcome(
            3, ("landing:off", "move:done"), "failed", 1, "Step 2 was refused."
        )
        first = await log.add(
            entry(EntryKind.REQUEST, "Asks to …", task_id=662, request=asked)
        )
        second = await log.add(
            entry(EntryKind.REQUEST, "Request 3 …", task_id=662, request=ended)
        )
        plain = await log.add(entry())

        assert [e.request for e in await log.page(WEB, None, 50)] == [
            asked,
            ended,
            None,
        ]
        assert (first.request, second.request, plain.request, first.settled) == (
            asked,
            ended,
            None,
            None,
        )

    async def test_a_request_entry_of_the_owner_s_own_click_isn_t_unread(self, log):
        steps = ("landing:off", "move:done")
        await log.add(
            entry(
                EntryKind.REQUEST,
                "Asks to …",
                task_id=662,
                request=RequestOutcome(3, steps, "open"),
            )
        )
        mine = await log.add(
            entry(
                EntryKind.REQUEST,
                "Approved …",
                task_id=662,
                request=RequestOutcome(3, steps, "approved", 2, by_you=True),
            )
        )
        await log.add(
            entry(
                EntryKind.REQUEST,
                "Stale …",
                task_id=663,
                request=RequestOutcome(4, steps, "stale"),
            )
        )

        assert (await log.page(WEB, None, 50))[1].request == mine.request
        assert mine.request.by_you and not mine.unread
        assert (await log.tallies([WEB]))[WEB].unread == 2

    async def test_a_master_request_entry_keeps_its_kind(self, log):
        asked = RequestOutcome(
            5,
            (),
            "open",
            0,
            "The database says task 44 has two landings.",
            kind="master",
        )
        approved = RequestOutcome(
            5, (), "approved", 0, "A Master is starting.", True, "master"
        )
        await log.add(entry(EntryKind.REQUEST, "Asks for a Master …", request=asked))
        await log.add(entry(EntryKind.REQUEST, "Request 5 …", request=approved))

        assert [e.request for e in await log.page(WEB, None, 50)] == [asked, approved]

    async def test_a_master_entry_keeps_its_master_s_news_as_fields(self, log):
        started = MasterNews(5, "started")
        finished = MasterNews(5, "finished", 'Two landings: "kept" the newer one. 🚀')
        first = await log.add(
            entry(EntryKind.MASTER, "Its Master runs.", master=started)
        )
        await log.add(entry(EntryKind.MASTER, "Its Master finished.", master=finished))
        plain = await log.add(entry())

        assert [e.master for e in await log.page(WEB, None, 50)] == [
            started,
            finished,
            None,
        ]
        assert (first.master, plain.master, first.request) == (started, None, None)

    async def test_a_master_entry_of_the_owner_s_own_stop_isn_t_unread(self, log):
        await log.add(
            entry(EntryKind.MASTER, "Its Master runs.", master=MasterNews(5, "started"))
        )
        mine = await log.add(
            entry(
                EntryKind.MASTER,
                "The owner stopped it.",
                master=MasterNews(5, "stopped", by_you=True),
            )
        )

        assert (await log.page(WEB, None, 50))[1].master == mine.master
        assert not mine.unread
        assert (await log.tallies([WEB]))[WEB].unread == 1

    async def test_a_lost_entry_keeps_its_session_and_is_unread(self, log):
        """It is news to its person, and nothing the coordinator has to answer."""
        kept = LostSession("session-5", replaced=False)
        gone = LostSession("session-6", replaced=True)
        first = await log.add(entry(EntryKind.LOST, "It lost …", lost=kept))
        await log.add(entry(EntryKind.LOST, "It lost …", lost=gone))
        tally = (await log.tallies([WEB]))[WEB]
        plain = await log.add(entry())

        assert [e.lost for e in await log.page(WEB, None, 50)] == [kept, gone, None]
        assert (first.lost, plain.lost) == (kept, None)
        assert tally.unread == 2
        assert not first.addressed

    async def test_a_message_keeps_whom_it_went_to(self, log):
        sent = await log.add(
            entry(
                EntryKind.MESSAGE,
                "Look at task 44.",
                key=ACME,
                recipient="Coordinator · acme/web",
            )
        )

        assert (await log.page(ACME, None, 50))[0].recipient == "Coordinator · acme/web"
        assert sent.author is None

    async def test_the_organisation_coordinator_s_chat_is_its_own(self, log):
        sent = await log.add(
            entry(
                EntryKind.MESSAGE,
                "Look at api.",
                key=ORG,
                recipient="Coordinator · acme/api",
            )
        )
        await log.add(
            entry(
                EntryKind.MESSAGE,
                "Look at api.",
                key=ACME,
                author="Organisation coordinator",
            )
        )

        assert await log.page(ORG, None, 50) == [sent]
        assert (await log.tallies([ORG]))[ORG] == LogTally(
            unread=1, escalations=0, unanswered=0
        )

    async def test_ids_grow_across_every_coordinator(self, log):
        first = await log.add(entry())
        other = await log.add(entry(key=ACME))
        second = await log.add(entry())

        assert first.id < other.id < second.id

    async def test_a_page_is_the_newest_before_an_id_oldest_first_for_its_coordinator_alone(
        self, log
    ):
        added = [await log.add(entry(text=f"entry {n}")) for n in range(5)]
        await log.add(entry(key=ACME, text="elsewhere"))

        assert await log.page(WEB, None, 2) == added[3:]
        assert await log.page(WEB, added[3].id, 2) == added[1:3]
        assert await log.page(WEB, added[1].id, 2) == added[:1]
        assert await log.page(WEB, added[0].id, 2) == []

    async def test_after_an_id_comes_the_oldest_first(self, log):
        added = [await log.add(entry(text=f"entry {n}")) for n in range(4)]

        assert await log.after(WEB, added[0].id, 2) == added[1:3]
        assert await log.after(WEB, added[3].id, 2) == []
        assert await log.after(ACME, 0, 2) == []

    async def test_counts_take_the_kinds_asked_for_after_an_id(self, log):
        first = await log.add(entry(EntryKind.REPLY))
        await log.add(entry(EntryKind.ACTION))
        await log.add(entry(EntryKind.ESCALATION))
        await log.add(entry(EntryKind.REPLY, key=ACME))

        assert await log.count(WEB, 0, UNREAD_KINDS) == 2
        assert await log.count(WEB, first.id, UNREAD_KINDS) == 1
        assert await log.count(WEB, 0, frozenset({EntryKind.ESCALATION})) == 1

    async def test_what_was_said_to_it_is_the_owner_s_and_the_messages_it_got(
        self, log
    ):
        await log.add(entry(EntryKind.YOU, author="Ada"))
        got = await log.add(entry(EntryKind.MESSAGE, author="the Master"))
        await log.add(entry(EntryKind.MESSAGE, recipient="Coordinator · acme/api"))
        await log.add(entry(EntryKind.REPLY))
        await log.add(entry(EntryKind.YOU, key=ACME, author="Ada"))

        assert await log.addressed(WEB, 0) == 2
        assert await log.addressed(WEB, got.id) == 0

    async def test_last_is_the_latest_of_a_kind(self, log):
        await log.add(entry(EntryKind.REPLY))
        latest = await log.add(entry(EntryKind.REPLY))
        await log.add(entry(EntryKind.ACTION))
        await log.add(entry(EntryKind.REPLY, key=ACME))

        assert await log.last(WEB, EntryKind.REPLY) == latest.id
        assert await log.last(WEB, EntryKind.YOU) == 0

    async def test_tallies_count_as_the_single_reads_do_for_every_coordinator_at_once(
        self, log
    ):
        await log.add(entry(EntryKind.YOU, author="Ada"))
        reply = await log.add(entry(EntryKind.REPLY))
        await log.add(entry(EntryKind.ESCALATION, task_id=44))
        await log.add(entry(EntryKind.MESSAGE, author="the Master"))
        await log.add(entry(EntryKind.MESSAGE, recipient="Coordinator · x/y"))
        await log.add(entry(EntryKind.ACTION))
        await log.add(entry(EntryKind.REPLY, key=ACME))
        await log.mark_read(WEB, reply.id)
        nobody = project_key(99, "ann")

        tallies = await log.tallies([WEB, ACME, nobody])

        assert tallies == {
            WEB: LogTally(unread=3, escalations=1, unanswered=1),
            ACME: LogTally(unread=1, escalations=0, unanswered=0),
            nobody: LogTally(),
        }
        read = await log.read_up_to(WEB)
        assert tallies[WEB] == LogTally(
            await log.count(WEB, read, UNREAD_KINDS),
            await log.count(WEB, read, frozenset({EntryKind.ESCALATION})),
            await log.addressed(WEB, await log.last(WEB, EntryKind.REPLY)),
        )
        assert await log.tallies([]) == {}

    async def test_the_read_mark_only_moves_forward_per_coordinator(self, log):
        await log.mark_read(WEB, 7)
        await log.mark_read(WEB, 4)
        await log.mark_read(ACME, 2)

        assert await log.read_up_to(WEB) == 7
        assert await log.read_up_to(ACME) == 2

    # Threads

    async def test_a_thread_s_log_is_apart_from_its_coordinator_s_main_chat(self, log):
        main = await log.add(entry(EntryKind.YOU, "Hello", author="Ada"))
        opening = await log.add(
            entry(EntryKind.YOU, "Fix the CI", author="Ada", thread_id=7)
        )
        other = await log.add(
            entry(EntryKind.YOU, "Clear task 44", author="Ada", thread_id=8)
        )
        answer = await log.add(entry(EntryKind.REPLY, "On it.", thread_id=7))

        assert (opening.thread_id, main.thread_id) == (7, None)
        assert await log.page(WEB, None, 50) == [main]
        assert await log.page(WEB, None, 50, thread=7) == [opening, answer]
        assert await log.after(WEB, opening.id, 50, thread=7) == [answer]
        assert await log.after(WEB, 0, 50, thread=8) == [other]
        assert await log.last(WEB, EntryKind.REPLY) == 0
        assert await log.last(WEB, EntryKind.REPLY, thread=7) == answer.id
        assert await log.addressed(WEB, 0) == 1
        assert await log.addressed(WEB, 0, thread=8) == 1
        assert await log.count(WEB, 0, frozenset({EntryKind.REPLY}), thread=7) == 1
        assert await log.count(WEB, 0, frozenset({EntryKind.REPLY})) == 0

    async def test_a_thread_has_a_read_mark_of_its_own(self, log):
        await log.add(entry(EntryKind.REPLY, "main"))
        first = await log.add(entry(EntryKind.REPLY, "one", thread_id=7))
        await log.add(entry(EntryKind.REPLY, "two", thread_id=7))
        await log.add(entry(EntryKind.YOU, "go on", author="Ada", thread_id=7))

        await log.mark_read(WEB, first.id, thread=7)
        await log.mark_read(WEB, 0, thread=7)  # an older mark never moves it back

        assert await log.read_up_to(WEB, thread=7) == first.id
        assert await log.read_up_to(WEB) == 0
        assert await log.thread_tallies([(WEB, 7), (WEB, 9)]) == {
            7: LogTally(1, 0, 1),
            9: LogTally(),
        }
        assert (await log.tallies([WEB]))[WEB] == LogTally(
            1, 0, 0
        )  # the main chat's alone

    async def test_a_thread_entry_keeps_what_happened_to_its_thread_as_fields(
        self, log
    ):
        opened = ThreadEvent(
            7, ThreadEventKind.OPENED, "Fix the CI", "Ada", by_you=True
        )
        wrapped = ThreadEvent(
            7,
            ThreadEventKind.WRAPPED_UP,
            "Fix the CI",
            "Coordinator · acme/web",
            "Green again.",
        )
        first = await log.add(entry(EntryKind.THREAD, "Ada opened …", thread=opened))
        await log.add(entry(EntryKind.THREAD, "Wrapped up …", thread=wrapped))

        assert [e.thread for e in await log.page(WEB, None, 50)] == [opened, wrapped]
        assert first.thread == opened
        # One I opened myself is no news to me; a wrap-up is.
        assert (await log.tallies([WEB]))[WEB].unread == 1
