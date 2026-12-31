"""Generic tests every CoordinatorSessions adapter must pass. Provide a `sessions` fixture."""

from dataclasses import replace

from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorSession,
    organisation_key,
    project_key,
    workspace_key,
)

WEB = project_key(3, "ann")
ACME = workspace_key("3", "ann")  # the same id as a project: another coordinator
ORG = organisation_key("o1", "ann")
LIVE = CoordinatorSession(
    WEB,
    "claude",
    "opus",
    "high",
    session_id="session-9",
    live=True,
    run_id="r9",
    label="Coordinator · acme/web",
)


class CoordinatorSessionsContract:
    async def test_there_is_none_before_it_ever_started(self, sessions):
        assert await sessions.get(WEB) is None
        assert await sessions.all() == []

    async def test_a_session_is_kept_whole(self, sessions):
        await sessions.save(LIVE)

        assert await sessions.get(WEB) == LIVE

    async def test_that_a_start_is_owed_is_kept(self, sessions):
        owed = replace(LIVE, live=False, session_id=None, owed=True)
        await sessions.save(owed)

        assert await sessions.get(WEB) == owed

    async def test_that_a_halt_cut_it_is_kept(self, sessions):
        cut = replace(LIVE, live=False, owed=True, cut=True)
        await sessions.save(cut)

        assert await sessions.get(WEB) == cut

    async def test_there_is_one_session_per_coordinator(self, sessions):
        await sessions.save(LIVE)
        bare = CoordinatorSession(WEB, "codex")
        await sessions.save(bare)
        workspace = replace(LIVE, key=ACME, label="Coordinator · acme")
        await sessions.save(workspace)

        assert await sessions.get(WEB) == bare
        assert await sessions.all() == [
            workspace,
            bare,
        ]  # by key: workspaces, then projects

    async def test_one_being_started_is_kept_with_its_run_id_and_no_session_yet(
        self, sessions
    ):
        await sessions.save(replace(LIVE, session_id=None, live=False, launching=True))

        saved = await sessions.get(WEB)
        assert (saved.session_id, saved.live, saved.launching, saved.run_id) == (
            None,
            False,
            True,
            "r9",
        )

    async def test_a_resume_under_way_is_kept_with_the_session_it_resumes(
        self, sessions
    ):
        await sessions.save(replace(LIVE, live=False, launching=True, resume=True))

        saved = await sessions.get(WEB)
        assert (saved.session_id, saved.launching, saved.resume) == (
            "session-9",
            True,
            True,
        )

    async def test_the_organisation_coordinator_s_is_kept_before_the_others(
        self, sessions
    ):
        organisation = replace(LIVE, key=ORG, label="Organisation coordinator")
        await sessions.save(LIVE)
        await sessions.save(organisation)

        assert await sessions.get(ORG) == organisation
        assert await sessions.all() == [
            organisation,
            LIVE,
        ]  # by key: the organisation, workspaces, then projects

    async def test_a_thread_s_session_is_kept_beside_its_coordinator_s_main_one(
        self, sessions
    ):
        thread = replace(
            LIVE, session_id="session-10", label="Thread · Fix the CI", thread_id=7
        )
        other = replace(thread, session_id="session-11", thread_id=2)
        await sessions.save(thread)
        await sessions.save(LIVE)
        await sessions.save(other)

        assert await sessions.get(WEB) == LIVE
        assert await sessions.get(WEB, 7) == thread
        assert await sessions.get(WEB, 3) is None
        assert await sessions.all() == [
            LIVE,
            other,
            thread,
        ]  # the main session, then its threads by id

    async def test_a_thread_s_session_is_replaced_alone(self, sessions):
        thread = replace(LIVE, session_id="session-10", thread_id=7)
        await sessions.save(LIVE)
        await sessions.save(thread)

        await sessions.save(replace(thread, live=False))

        assert (await sessions.get(WEB, 7)).live is False
        assert await sessions.get(WEB) == LIVE
