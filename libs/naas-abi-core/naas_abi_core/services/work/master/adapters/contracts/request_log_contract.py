"""Generic tests every RequestLog adapter must pass. Provide a `requests` fixture: the log of organisation o1."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.master.domain.models import (
    ApiAction,
    GitAction,
    MasterKey,
    MasterKind,
    MasterRequest,
    Outcome,
    Place,
    RequestChanged,
    RequestState,
    person_key,
)

OWNER = person_key("o1", "ann")
ACME = MasterKey(MasterKind.WORKSPACE, "w1", "ann")
T0 = datetime(2026, 10, 15, 9, 0, tzinfo=UTC)
API = ApiAction(
    "POST", "/api/work/tasks/44/move", {"stage": "ready", "nested": [1, None, "x"]}
)
GIT = GitAction(Place(2, 44, "task 44's sandbox (api)"), ("branch", "-f", "x"))
ADA, BOB = Actor("user:ada", "Ada"), Actor("user:bob", "Bob")


def asked(action=API, why="why", **kwargs) -> MasterRequest:
    return MasterRequest(
        0, action, why, T0, master=kwargs.pop("master", OWNER), **kwargs
    )


class RequestLogContract:
    @pytest.mark.parametrize(
        "action",
        [
            API,
            GIT,
            ApiAction("DELETE", "/api/work/tasks/9"),
            GitAction(Place(1), ("fetch",)),
            # A checkout: the clone in the asking Master's own sandbox.
            GitAction(
                Place(1, None, "project web's checkout", "session-9"), ("fetch",)
            ),
        ],
    )
    async def test_each_kind_of_request_comes_back_as_it_was_asked(
        self, requests, action
    ):
        added = await requests.add(
            asked(action, "the subtask builds on the wrong branch")
        )

        assert added.id > 0 and added.version > 0
        assert await requests.get(added.id) == replace(
            asked(action, "the subtask builds on the wrong branch"), id=added.id
        )

    async def test_ids_never_repeat(self, requests):
        first = await requests.add(asked(why="a"))
        second = await requests.add(asked(why="b"))

        assert second.id > first.id

    async def test_an_unknown_request_is_none(self, requests):
        assert await requests.get(99) is None

    async def test_answers_and_outcomes_are_kept(self, requests):
        request = await requests.add(asked())
        decided = await requests.save(
            request.decided(RequestState.APPROVED, "go", T0 + timedelta(minutes=1))
        )
        done = decided.finished(
            Outcome(output="{}", status=200), T0 + timedelta(minutes=2)
        )

        saved = await requests.save(done)

        assert saved.version > decided.version > request.version
        read = await requests.get(request.id)
        assert read == done and read.version == saved.version

    async def test_the_hold_of_the_process_that_runs_it_is_kept(self, requests):
        request = await requests.add(asked())
        held = await requests.save(
            replace(
                request.decided(RequestState.APPROVED, None, T0),
                running_until=T0 + timedelta(minutes=2),
            )
        )

        assert (await requests.get(request.id)).running_until == T0 + timedelta(
            minutes=2
        )
        await requests.save(held.finished(Outcome(status=204), T0))
        assert (await requests.get(request.id)).running_until is None

    async def test_a_save_on_an_old_version_is_refused(self, requests):
        request = await requests.add(asked())
        await requests.save(request.decided(RequestState.APPROVED, None, T0))

        with pytest.raises(RequestChanged):
            await requests.save(request.decided(RequestState.DENIED, "no", T0))

        assert (await requests.get(request.id)).state is RequestState.APPROVED

    async def test_who_answered_a_request_is_kept(self, requests):
        approved = await requests.add(asked())
        denied = await requests.add(asked(GIT))

        await requests.save(approved.decided(RequestState.APPROVED, None, T0, ADA))
        await requests.save(denied.decided(RequestState.DENIED, "no", T0, BOB))

        assert [(await requests.get(r.id)).decided_by for r in (approved, denied)] == [
            ADA,
            BOB,
        ]
        assert [r.decided_by for r in await requests.latest(5, outputs=False)] == [
            BOB,
            ADA,
        ]

    async def test_failures_are_kept_with_their_details(self, requests):
        request = await requests.add(asked(GIT))
        decided = await requests.save(request.decided(RequestState.APPROVED, None, T0))

        await requests.save(
            decided.finished(
                Outcome(output="fatal", code=128, error="x", status=500), T0
            )
        )

        assert (await requests.get(request.id)).outcome == Outcome(
            output="fatal", code=128, error="x", status=500
        )

    async def test_pending_lists_the_requests_waiting_for_an_answer_oldest_first(
        self, requests
    ):
        first = await requests.add(asked(why="1"))
        denied = await requests.add(asked(why="2"))
        third = await requests.add(asked(GIT, "3"))
        await requests.save(denied.decided(RequestState.DENIED, "no", T0))

        assert [r.id for r in await requests.pending()] == [first.id, third.id]

    async def test_unfinished_lists_the_approved_requests_with_no_outcome(
        self, requests
    ):
        running = await requests.add(asked(why="1"))
        finished = await requests.add(asked(why="2"))
        await requests.add(asked(why="3"))
        await requests.save(running.decided(RequestState.APPROVED, None, T0))
        decided = await requests.save(finished.decided(RequestState.APPROVED, None, T0))
        await requests.save(decided.finished(Outcome(status=204), T0))

        assert [r.id for r in await requests.unfinished()] == [running.id]

    async def test_latest_can_leave_the_outputs_out(self, requests):
        with_output = await requests.add(asked(why="1"))
        without = await requests.add(asked(why="2"))
        pending = await requests.add(asked(why="3"))
        for request, outcome in (
            (with_output, Outcome(output="x" * 1000, status=200)),
            (without, Outcome(status=204)),
        ):
            decided = await requests.save(
                request.decided(RequestState.APPROVED, None, T0)
            )
            await requests.save(decided.finished(outcome, T0))

        newest = await requests.latest(10, outputs=False)

        assert [r.outcome for r in newest] == [
            None,
            Outcome(status=204),
            Outcome(status=200, output_omitted=True),
        ]
        assert [r.id for r in newest] == [pending.id, without.id, with_output.id]
        assert (await requests.latest(10))[2].outcome.output == "x" * 1000

    async def test_latest_lists_the_newest_first(self, requests):
        ids = [(await requests.add(asked(why=str(i)))).id for i in range(4)]

        assert [r.id for r in await requests.latest(3)] == ids[::-1][:3]

    async def test_latest_of_a_person_counts_their_masters_requests_alone(
        self, requests
    ):
        mine = [
            (await requests.add(asked(why="ann's"))).id,
            (await requests.add(asked(why="ann's coordinator", master=ACME))).id,
        ]
        for i in range(5):
            await requests.add(asked(why=str(i), master=person_key("o1", "bob")))
        decided = await requests.save(
            (await requests.get(mine[0])).decided(RequestState.APPROVED, None, T0)
        )
        await requests.save(decided.finished(Outcome(output="done", status=200), T0))

        newest = await requests.latest_of("ann", 2, outputs=False)

        assert [r.id for r in newest] == mine[::-1]
        assert newest[1].outcome.output_omitted
        assert [r.id for r in await requests.latest_of("ann", 1)] == [mine[1]]
        assert (await requests.latest_of("ann", 2))[1].outcome.output == "done"
        assert len(await requests.latest_of("bob", 10)) == 5
        assert await requests.latest_of("cy", 10) == []

    async def test_which_master_asked_is_kept_and_never_changes(self, requests):
        added = await requests.add(
            asked(master=ACME, master_label="Coordinator · acme", master_run="r12")
        )
        # A save carries the request as read: which Master asked was set when it was added.
        await requests.save(
            replace(
                added.decided(RequestState.DENIED, "no", T0),
                master=OWNER,
                master_label=None,
                master_run=None,
            )
        )

        for request in (
            await requests.get(added.id),
            (await requests.latest(1))[0],
            (await requests.latest(1, outputs=False))[0],
        ):
            assert (request.master, request.master_label, request.master_run) == (
                ACME,
                "Coordinator · acme",
                "r12",
            )

    async def test_pending_lists_every_master_s_requests(self, requests):
        org = MasterKey(MasterKind.ORGANISATION, "o1", "ann")
        first = await requests.add(asked(why="1"))
        second = await requests.add(
            asked(why="2", master=org, master_label="Organisation coordinator")
        )

        assert [(r.id, r.master) for r in await requests.pending()] == [
            (first.id, OWNER),
            (second.id, org),
        ]

    async def test_saving_a_request_never_added_changes_nothing(self, requests):
        await requests.save(replace(asked(), id=41, state=RequestState.DENIED))

        assert await requests.get(41) is None and await requests.latest(10) == []
