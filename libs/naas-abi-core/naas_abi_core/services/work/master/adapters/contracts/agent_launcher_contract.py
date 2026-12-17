"""Generic tests every AgentLauncher adapter must pass.

Provide a `make` fixture: `make(answers=True)` builds the adapter for the Master's project 4 (web, in workspace acme), on
an agent session service that starts the sessions it is asked for and takes the prompts it is given; with `answers`
False, the service doesn't answer."""

import pytest

from naas_abi_core.services.work.master.domain.models import MasterLaunch, StartRefused

FRESH = MasterLaunch("r1", 4, "claude", "opus", "high")


class AgentLauncherContract:
    async def test_the_master_starts_in_an_agent_session_of_its_own(self, make):
        launched = await make().launch(FRESH)

        assert launched.session_id and launched.waiting is False

    async def test_a_repeat_of_a_start_gives_the_same_session(self, make):
        launcher = make()
        first = await launcher.launch(FRESH)

        assert await launcher.launch(FRESH) == first
        assert (
            await launcher.launch(MasterLaunch("r2", 4, "claude"))
        ).session_id != first.session_id

    async def test_a_resumed_master_keeps_its_session(self, make):
        launcher = make()
        first = await launcher.launch(FRESH)
        await launcher.stop(first.session_id)

        resumed = await launcher.launch(
            MasterLaunch("r2", 4, "claude", resume=first.session_id)
        )

        assert resumed.session_id == first.session_id
        seen = await launcher.seen(resumed.session_id)
        assert seen is not None and not seen.ended

    async def test_a_started_session_is_seen_and_an_unknown_one_is_not(self, make):
        launcher = make()
        launched = await launcher.launch(FRESH)

        seen = await launcher.seen(launched.session_id)

        assert seen is not None and not seen.ended
        assert await launcher.seen("session-unknown") is None

    async def test_a_stopped_session_has_ended_and_a_second_stop_is_fine(self, make):
        launcher = make()
        launched = await launcher.launch(FRESH)

        await launcher.stop(launched.session_id)
        await launcher.stop(launched.session_id)

        seen = await launcher.seen(launched.session_id)
        assert seen is None or seen.ended

    async def test_a_closed_session_has_ended_and_a_second_close_is_fine(self, make):
        launcher = make()
        launched = await launcher.launch(FRESH)

        assert await launcher.close(launched.session_id) is True
        assert await launcher.close(launched.session_id) is False

        seen = await launcher.seen(launched.session_id)
        assert seen is None or seen.ended

    async def test_a_stopped_session_is_still_open_and_its_close_closes_it(self, make):
        """A stop leaves the session open for a resume, though it is reported ended: a close ends it for good."""
        launcher = make()
        launched = await launcher.launch(FRESH)
        await launcher.stop(launched.session_id)

        assert await launcher.close(launched.session_id) is True
        assert await launcher.close(launched.session_id) is False

    async def test_a_prompt_is_taken(self, make):
        launcher = make()
        launched = await launcher.launch(FRESH)

        assert (
            await launcher.brief(
                launched.session_id, "The acme coordinator asks for task 44's base."
            )
            is True
        )
        seen = await launcher.seen(launched.session_id)
        assert seen is not None and not seen.ready and not seen.ended

    async def test_a_service_that_doesn_t_answer_is_refused(self, make):
        launcher = make(answers=False)

        with pytest.raises(StartRefused):
            await launcher.launch(FRESH)
        with pytest.raises(StartRefused):
            await launcher.stop("session-1")
        with pytest.raises(StartRefused):
            await launcher.brief("session-1", "Hello")
