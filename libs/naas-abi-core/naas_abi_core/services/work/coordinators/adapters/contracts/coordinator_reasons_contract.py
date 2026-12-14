"""Generic tests every CoordinatorReasons adapter must pass. Provide a `reasons` fixture."""

from naas_abi_core.services.work.coordinators.domain.models import (
    organisation_key,
    project_key,
    workspace_key,
)

WEB = project_key(3, "ann")
ACME = workspace_key("3", "ann")
ORG = organisation_key("o1", "ann")


class CoordinatorReasonsContract:
    async def test_there_are_none_at_first(self, reasons):
        assert await reasons.pending(WEB) == []
        assert await reasons.counts() == {}

    async def test_counts_say_how_many_each_coordinator_has_waiting(self, reasons):
        first = await reasons.add(WEB, "one")
        await reasons.add(WEB, "two")
        await reasons.add(ACME, "three")
        await reasons.remove(first.id)
        await reasons.add(ACME, "four")
        await reasons.add(ORG, "From the owner: hello")

        assert await reasons.counts() == {WEB: 1, ACME: 2, ORG: 1}

    async def test_reasons_come_oldest_first_for_their_coordinator_alone(self, reasons):
        first = await reasons.add(WEB, "Task 44 is blocked")
        await reasons.add(ACME, "the Master says hi")
        second = await reasons.add(WEB, "a message from the owner")

        assert await reasons.pending(WEB) == [first, second]
        assert (first.key, first.text) == (WEB, "Task 44 is blocked")
        assert first.id != second.id

    async def test_a_reason_typed_in_is_removed_and_gone_is_fine(self, reasons):
        first = await reasons.add(WEB, "one")
        second = await reasons.add(WEB, "two")

        await reasons.remove(first.id)
        await reasons.remove(first.id)

        assert await reasons.pending(WEB) == [second]

    async def test_clearing_drops_one_coordinator_s_reasons(self, reasons):
        await reasons.add(WEB, "one")
        other = await reasons.add(ACME, "two")

        await reasons.clear(WEB)

        assert await reasons.pending(WEB) == []
        assert await reasons.pending(ACME) == [other]

    async def test_a_reason_is_kept_as_it_was_written(self, reasons):
        text = "Line one\n\n  indented « quoted » 🚀"

        await reasons.add(WEB, text)

        assert [r.text for r in await reasons.pending(WEB)] == [text]

    async def test_a_thread_s_reasons_wait_apart_from_its_coordinator_s(self, reasons):
        main = await reasons.add(WEB, "Task 44 is blocked")
        thread = await reasons.add(WEB, "From the owner: go on", thread=7)
        other = await reasons.add(WEB, "From the owner: and this", thread=8)

        assert await reasons.pending(WEB) == [main]
        assert await reasons.pending(WEB, 7) == [thread]
        assert thread.thread_id == 7 and main.thread_id is None
        assert await reasons.counts() == {WEB: 1}  # the main sessions' alone

        await reasons.clear(WEB, 7)

        assert await reasons.pending(WEB, 7) == []
        assert await reasons.pending(WEB, 8) == [other]
        assert await reasons.pending(WEB) == [main]

    async def test_clearing_the_main_session_leaves_its_threads(self, reasons):
        thread = await reasons.add(WEB, "From the owner: go on", thread=7)
        await reasons.add(WEB, "one")

        await reasons.clear(WEB)

        assert await reasons.pending(WEB, 7) == [thread]

    async def test_a_reason_keeps_its_task_and_whether_it_is_a_message(self, reasons):
        about = await reasons.add(WEB, "Task 44 is blocked", task_id=44)
        message = await reasons.add(WEB, "From the owner: hello", message=True)
        neither = await reasons.add(WEB, "A proposal")
        in_thread = await reasons.add(
            WEB, "From the owner: go on", 7, task_id=45, message=True
        )

        assert [(r.task_id, r.message) for r in await reasons.pending(WEB)] == [
            (44, False),
            (None, True),
            (None, False),
        ]
        assert await reasons.pending(WEB) == [about, message, neither]
        assert await reasons.pending(WEB, 7) == [in_thread]
        assert (in_thread.thread_id, in_thread.task_id, in_thread.message) == (
            7,
            45,
            True,
        )
