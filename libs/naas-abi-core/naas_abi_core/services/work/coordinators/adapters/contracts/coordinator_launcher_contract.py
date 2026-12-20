"""Generic tests every CoordinatorLauncher adapter must pass.

Provide a `make` fixture: `make(answers=True)` builds the adapter on an agent session service that starts the sessions
it is asked for and takes the prompts it is given; with `answers` False, the service doesn't answer."""

import pytest

from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorLaunch,
    NotDelivered,
    Place,
    ScopeProject,
    StartRefused,
    project_key,
)

PLACE = Place(
    project_key(4, "ann"),
    "w1",
    "acme",
    "web",
    (ScopeProject(4, "web", "acme", "w1"),),
    organisation_id="o1",
)
FRESH = CoordinatorLaunch("r1", PLACE, "claude", "opus", "high")


class CoordinatorLauncherContract:
    async def test_a_coordinator_starts_in_an_agent_session_of_its_own(self, make):
        launched = await make().launch(FRESH)

        assert launched.session_id and launched.waiting is False

    async def test_a_repeat_of_a_start_gives_the_same_session(self, make):
        launcher = make()
        first = await launcher.launch(FRESH)

        assert await launcher.launch(FRESH) == first
        assert (
            await launcher.launch(CoordinatorLaunch("r2", PLACE, "claude"))
        ).session_id != first.session_id

    async def test_a_resumed_coordinator_keeps_its_session(self, make):
        launcher = make()
        first = await launcher.launch(FRESH)
        await launcher.stop(first.session_id)

        resumed = await launcher.launch(
            CoordinatorLaunch("r2", PLACE, "claude", resume=first.session_id)
        )

        assert resumed.session_id == first.session_id

    async def test_a_started_session_is_seen_and_an_unknown_one_is_not(self, make):
        launcher = make()
        launched = await launcher.launch(FRESH)

        seen = await launcher.seen(launched.session_id)

        assert seen is not None and not seen.ended
        assert await launcher.seen("session-unknown") is None

    async def test_a_stopped_session_has_ended(self, make):
        launcher = make()
        launched = await launcher.launch(FRESH)

        await launcher.stop(launched.session_id)
        await launcher.stop(launched.session_id)

        seen = await launcher.seen(launched.session_id)
        assert seen is None or seen.ended

    async def test_a_close_ends_a_session_stopped_before_and_then_closes_nothing(
        self, make
    ):
        launcher = make()
        launched = await launcher.launch(FRESH)
        await launcher.stop(launched.session_id)

        assert await launcher.close_session(launched.session_id) is True
        assert await launcher.close_session(launched.session_id) is False
        seen = await launcher.seen(launched.session_id)
        assert seen is None or seen.ended

    async def test_what_woke_it_is_sent_as_a_prompt(self, make):
        launcher = make()
        launched = await launcher.launch(FRESH)

        assert await launcher.brief(launched.session_id, "Task 44 is blocked") is True
        seen = await launcher.seen(launched.session_id)
        assert seen is not None and seen.working

    async def test_a_service_that_doesn_t_answer_is_refused(self, make):
        launcher = make(answers=False)

        with pytest.raises(StartRefused):
            await launcher.launch(FRESH)
        with pytest.raises(StartRefused):
            await launcher.stop("session-1")
        with pytest.raises(StartRefused):
            await launcher.close_session("session-1")
        with pytest.raises(NotDelivered):
            await launcher.brief("session-1", "Task 44 is blocked")
