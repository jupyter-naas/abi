"""Generic tests every CoordinatorRequests adapter must pass. Provide an empty `store` fixture."""

from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.coordinators.domain.request_models import (
    FollowUp,
    RequestDraft,
    RequestKind,
    RequestState,
    Step,
    StepKind,
)

T0 = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
API = project_key(3, "ann")
GLOBEX = workspace_key("3", "ann")
ADA = Actor("user:ada", "Ada")
STEPS = (Step(StepKind.LANDING_OFF), Step(StepKind.MOVE, "done", "Done"))


def draft(task_id: int = 662, key: CoordinatorKey = API, steps=STEPS) -> RequestDraft:
    return RequestDraft(
        key,
        task_id,
        steps,
        "No commits between main and the branch.\n\n« quoted » 🚀",
        "done",
        T0,
    )


class CoordinatorRequestsContract:
    async def test_there_are_none_at_first(self, store):
        assert await store.open() == []
        assert await store.get(1) is None
        assert await store.open_counts([API]) == {API: 0}

    async def test_a_request_is_kept_open_as_it_was_asked(self, store):
        kept = await store.add(draft(), T0 + timedelta(minutes=1))

        assert await store.get(kept.id) == kept
        assert (kept.key, kept.task_id, kept.steps, kept.stage, kept.changed_at) == (
            API,
            662,
            STEPS,
            "done",
            T0,
        )
        assert kept.reason == "No commits between main and the branch.\n\n« quoted » 🚀"
        assert (kept.at, kept.state, kept.settled_at, kept.outcome, kept.ran) == (
            T0 + timedelta(minutes=1),
            RequestState.OPEN,
            None,
            None,
            0,
        )

    async def test_a_thread_s_request_keeps_its_thread_and_the_main_session_s_none(
        self, store
    ):
        from dataclasses import replace

        mine = await store.add(draft(), T0)
        threads = await store.add(replace(draft(663), thread_id=4), T0)

        assert (await store.get(mine.id)).thread_id is None
        assert threads.thread_id == 4
        assert (await store.get(threads.id)).thread_id == 4
        settled = await store.settle(threads.id, RequestState.APPROVED, T0, "done", 2)
        assert settled.thread_id == 4

    async def test_every_step_kind_is_kept_in_order(self, store):
        steps = (
            Step(StepKind.LIFT_HOLD),
            Step(StepKind.LANDING_ON),
            Step(StepKind.LAND),
        )

        kept = await store.add(draft(steps=steps), T0)

        assert (await store.get(kept.id)).steps == steps

    async def test_ids_grow(self, store):
        first = await store.add(draft(), T0)
        second = await store.add(draft(), T0)

        assert second.id > first.id

    async def test_open_ones_come_oldest_first_by_coordinator_or_all(self, store):
        first = await store.add(draft(1), T0)
        other = await store.add(draft(2, key=GLOBEX), T0 + timedelta(minutes=1))
        second = await store.add(draft(3), T0 + timedelta(minutes=2))

        assert await store.open(API) == [first, second]
        assert await store.open(GLOBEX) == [other]
        assert await store.open() == [first, other, second]
        assert await store.open_counts([API, GLOBEX, project_key(9, "ann")]) == {
            API: 2,
            GLOBEX: 1,
            project_key(9, "ann"): 0,
        }
        assert await store.open_counts([]) == {}

    async def test_settling_keeps_how_and_leaves_the_open_ones(self, store):
        settled = await store.add(draft(1), T0)
        kept = await store.add(draft(2), T0)

        done = await store.settle(
            settled.id,
            RequestState.FAILED,
            T0 + timedelta(minutes=3),
            "Step 2 was refused.",
            1,
        )

        assert done is not None
        assert (done.state, done.settled_at, done.outcome, done.ran) == (
            RequestState.FAILED,
            T0 + timedelta(minutes=3),
            "Step 2 was refused.",
            1,
        )
        assert await store.get(settled.id) == done
        assert await store.open() == [kept]
        assert await store.open_counts([API]) == {API: 1}

    async def test_the_settled_ones_come_last_settled_first_of_those_coordinators(
        self, store
    ):
        first = await store.add(draft(1), T0)
        second = await store.add(draft(2), T0)
        other = await store.add(draft(3, key=GLOBEX), T0)
        await store.add(draft(4), T0)  # open: never one of them
        # Asked first, settled last.
        for minutes, request, state in (
            (1, second, RequestState.STALE),
            (2, other, RequestState.APPROVED),
            (3, first, RequestState.DECLINED),
        ):
            await store.settle(
                request.id, state, T0 + timedelta(minutes=minutes), "So.", 0
            )

        async def ids(keys, limit) -> list[int]:
            return [r.id for r in await store.settled(keys, limit)]

        assert await ids([API], 10) == [first.id, second.id]
        assert await ids([API, GLOBEX], 10) == [first.id, other.id, second.id]
        assert await ids([API, GLOBEX], 2) == [first.id, other.id]
        assert await ids([GLOBEX, GLOBEX], 10) == [other.id]
        assert await ids([API], 0) == await ids([], 10) == []
        assert await ids([project_key(9, "ann")], 10) == []
        assert (await store.settled([API], 1))[0] == await store.get(first.id)

    async def test_a_request_is_settled_once(self, store):
        kept = await store.add(draft(), T0)
        first = await store.settle(kept.id, RequestState.DECLINED, T0, "Not now.", 0)

        assert await store.settle(kept.id, RequestState.APPROVED, T0, "Ran.", 2) is None
        assert await store.settle(999, RequestState.APPROVED, T0, "Ran.", 2) is None
        assert await store.get(kept.id) == first

    async def test_a_master_request_is_kept_with_its_kind_and_no_steps(self, store):
        named = await store.add(
            RequestDraft(
                API,
                662,
                (),
                "Two landings of task 662.",
                "done",
                None,
                RequestKind.MASTER,
            ),
            T0,
        )
        bare = await store.add(
            RequestDraft(
                GLOBEX,
                None,
                (),
                "The database is locked.",
                None,
                None,
                RequestKind.MASTER,
            ),
            T0,
        )

        assert await store.get(named.id) == named
        assert (
            named.kind,
            named.task_id,
            named.steps,
            named.stage,
            named.changed_at,
        ) == (RequestKind.MASTER, 662, (), "done", None)
        assert await store.get(bare.id) == bare
        assert (bare.kind, bare.task_id, bare.stage, bare.changed_at, bare.state) == (
            RequestKind.MASTER,
            None,
            None,
            None,
            RequestState.OPEN,
        )

    async def test_master_requests_count_open_and_settle_as_the_others_do(self, store):
        steps = await store.add(draft(1), T0)
        master = await store.add(
            RequestDraft(API, None, (), "Locked.", None, None, RequestKind.MASTER),
            T0 + timedelta(minutes=1),
        )

        assert await store.open(API) == [steps, master]
        assert await store.open_counts([API]) == {API: 2}
        done = await store.settle(
            master.id, RequestState.APPROVED, T0, "A Master is starting.", 0
        )
        assert (done.kind, done.state, done.outcome) == (
            RequestKind.MASTER,
            RequestState.APPROVED,
            "A Master is starting.",
        )
        assert await store.open(API) == [steps]

    async def test_a_steps_request_keeps_its_kind(self, store):
        assert (
            await store.get((await store.add(draft(), T0)).id)
        ).kind is RequestKind.STEPS

    async def test_a_settle_keeps_what_it_owes_and_who_settled_it(self, store):
        kept = await store.add(draft(), T0)

        done = await store.settle(
            kept.id,
            RequestState.APPROVED,
            T0,
            "Ran.",
            2,
            (FollowUp.NOTE, FollowUp.ENTRY, FollowUp.WAKE),
            ADA,
        )

        assert (done.follow_ups, done.settled_by) == (
            (FollowUp.NOTE, FollowUp.ENTRY, FollowUp.WAKE),
            ADA,
        )
        assert await store.get(kept.id) == done
        assert (await store.add(draft(), T0)).follow_ups == ()

    async def test_each_follow_up_done_is_marked_once_and_owed_lists_what_is_left(
        self, store
    ):
        first = await store.add(draft(1), T0)
        second = await store.add(draft(2), T0)
        await store.add(draft(3), T0)  # open: owes nothing yet
        await store.settle(
            second.id,
            RequestState.DECLINED,
            T0 + timedelta(minutes=2),
            "Not now.",
            0,
            (FollowUp.ENTRY, FollowUp.WAKE),
        )
        await store.settle(
            first.id,
            RequestState.STALE,
            T0 + timedelta(minutes=1),
            "It moved.",
            0,
            (FollowUp.ENTRY,),
        )

        assert [r.id for r in await store.owed()] == [first.id, second.id]

        await store.followed(second.id, FollowUp.ENTRY)
        await store.followed(second.id, FollowUp.ENTRY)
        await store.followed(first.id, FollowUp.ENTRY)
        await store.followed(999, FollowUp.WAKE)

        assert (await store.get(second.id)).follow_ups == (FollowUp.WAKE,)
        assert [r.id for r in await store.owed()] == [second.id]

    async def test_asking_again_replaces_the_open_one_naming_the_new_one(self, store):
        old = await store.add(draft(), T0)

        new, replaced = await store.replace(old.id, draft(), T0 + timedelta(minutes=1))

        assert new.id > old.id and new.state is RequestState.OPEN
        assert replaced is not None and replaced.state is RequestState.REPLACED
        assert str(new.id) in (replaced.outcome or "")
        assert await store.get(old.id) == replaced
        assert await store.open(API) == [new]

    async def test_asking_again_after_a_settle_keeps_the_new_one_alone(self, store):
        old = await store.add(draft(), T0)
        declined = await store.settle(old.id, RequestState.DECLINED, T0, "No.", 0)

        new, replaced = await store.replace(old.id, draft(), T0)

        assert replaced is None and await store.get(old.id) == declined
        assert await store.open(API) == [new]
