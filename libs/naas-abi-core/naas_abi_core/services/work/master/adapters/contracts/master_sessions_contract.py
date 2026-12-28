"""Generic tests every MasterSessions adapter must pass. Provide a `sessions` fixture: the Masters of organisation o1."""

from dataclasses import replace
from datetime import UTC, datetime

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.master.domain.models import (
    AfterLoss,
    MasterEnd,
    MasterKey,
    MasterKind,
    MasterSession,
    person_key,
)

OWNER = person_key("o1", "ann")
MASTER = MasterSession(
    OWNER, 3, "claude", "opus", "high", session_id="session-9", live=True, run_id="r9"
)
ACME = MasterKey(MasterKind.WORKSPACE, "w1", "ann")
WEB = MasterKey(MasterKind.PROJECT, 3, "ann")
ORG = MasterKey(MasterKind.ORGANISATION, "o1", "ann")
T0 = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
FOR_ACME = MasterSession(
    ACME,
    3,
    "claude",
    session_id="session-10",
    live=True,
    run_id="r10",
    label="Coordinator · acme",
    sender="the acme coordinator",
    request_id=12,
    reason="The landing of task 44 keeps failing: I need git in its sandbox.",
    started_at=T0,
)


class MasterSessionsContract:
    async def test_there_is_none_before_one_is_set_up(self, sessions):
        assert await sessions.get(OWNER) is None
        assert await sessions.all() == []

    async def test_the_master_is_kept_whole(self, sessions):
        await sessions.save(MASTER)

        assert await sessions.get(OWNER) == MASTER

    async def test_there_is_one_master_at_a_time_per_key(self, sessions):
        await sessions.save(MASTER)
        await sessions.save(
            replace(
                MASTER,
                model=None,
                effort=None,
                session_id=None,
                live=False,
                run_id=None,
            )
        )

        assert await sessions.get(OWNER) == MasterSession(OWNER, 3, "claude")
        assert len(await sessions.all()) == 1

    async def test_a_master_being_launched_is_kept_with_its_run_and_no_session_yet(
        self, sessions
    ):
        await sessions.save(
            MasterSession(
                OWNER,
                3,
                "claude",
                session_id="session-9",
                run_id="r9",
                launching=True,
                resume=True,
            )
        )

        saved = await sessions.get(OWNER)
        assert (saved.live, saved.launching, saved.run_id, saved.resume) == (
            False,
            True,
            "r9",
            True,
        )

    async def test_what_its_panel_says_of_a_lost_conversation_is_kept(self, sessions):
        lost = replace(
            MASTER,
            session_id=None,
            live=False,
            notice="Your Master lost its conversation.",
            kept_sessions=("session-9", "session-8"),
            after_loss=AfterLoss.OWED,
        )
        await sessions.save(lost)

        assert await sessions.get(OWNER) == lost

    async def test_the_admin_it_runs_for_is_kept(self, sessions):
        await sessions.save(
            MasterSession(
                OWNER,
                3,
                "claude",
                run_id="r9",
                launching=True,
                by=Actor("user:ada", "Ada"),
            )
        )

        assert (await sessions.get(OWNER)).by == Actor("user:ada", "Ada")

    async def test_a_coordinator_s_master_is_kept_whole_with_its_request_and_reason(
        self, sessions
    ):
        await sessions.save(FOR_ACME)

        assert await sessions.get(ACME) == FOR_ACME
        assert await sessions.get(OWNER) is None

    async def test_how_it_ended_is_kept(self, sessions):
        ended = replace(
            FOR_ACME,
            live=False,
            ended=MasterEnd.FINISHED,
            outcome="Fixed the base of task 44.",
        )
        await sessions.save(ended)

        assert await sessions.get(ACME) == ended

    async def test_each_master_is_kept_apart_the_owner_s_first(self, sessions):
        org = replace(
            FOR_ACME,
            key=ORG,
            label="Organisation coordinator",
            session_id="session-11",
            request_id=13,
        )
        web = replace(
            FOR_ACME,
            key=WEB,
            label="Coordinator · acme/web",
            session_id="session-12",
            request_id=14,
        )
        for session in (web, org, FOR_ACME, MASTER):
            await sessions.save(session)
        await sessions.save(replace(FOR_ACME, live=False))

        everyone = await sessions.all()
        assert everyone[0] == MASTER
        assert sorted(everyone[1:], key=lambda s: s.key) == sorted(
            [web, org, replace(FOR_ACME, live=False)], key=lambda s: s.key
        )
        assert await sessions.get(WEB) == web
