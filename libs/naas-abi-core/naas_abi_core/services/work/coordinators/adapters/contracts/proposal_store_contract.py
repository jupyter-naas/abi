"""Generic tests every ProposalStore adapter must pass. Provide an empty `store` fixture."""

from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.coordinators.domain.models import (
    organisation_key,
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.coordinators.domain.proposal_models import (
    ProposalDraft,
    Settled,
)

T0 = datetime(2026, 11, 13, 9, 0, tzinfo=UTC)
WEB = project_key(3, "ann")
API = project_key(4, "ann")
ACME = workspace_key("w1", "ann")
ORG = organisation_key("o1", "ann")


def draft(
    title: str = "Fix the login redirect",
    project_id: int = 3,
    origin_id: int = 42,
    person: str = "ann",
) -> ProposalDraft:
    return ProposalDraft(
        project_id,
        origin_id,
        "the Builder agent of task 42",
        title,
        "It loops on /login.\n\n« quoted » 🚀",
        person,
    )


class ProposalStoreContract:
    async def test_there_are_none_at_first(self, store):
        assert await store.open() == []
        assert await store.get(1) is None
        assert await store.made_from(42) == 0
        assert await store.open_counts([WEB]) == {WEB: 0}

    async def test_each_person_s_coordinator_of_a_project_reads_their_proposals_alone(
        self, store
    ):
        ann = await store.add(draft(), T0)
        bob = await store.add(draft("Bob's", person="bob"), T0)

        assert (ann.person, bob.person) == ("ann", "bob")
        assert await store.open(WEB) == [ann]
        assert await store.open(project_key(3, "bob")) == [bob]
        assert await store.open_counts([WEB, project_key(3, "bob"), API]) == {
            WEB: 1,
            project_key(3, "bob"): 1,
            API: 0,
        }

    async def test_a_proposal_is_kept_open_as_it_was_written(self, store):
        kept = await store.add(draft(), T0)

        assert await store.get(kept.id) == kept
        assert (kept.project_id, kept.origin_id, kept.by) == (
            3,
            42,
            "the Builder agent of task 42",
        )
        assert (kept.title, kept.description) == (
            "Fix the login redirect",
            "It loops on /login.\n\n« quoted » 🚀",
        )
        assert (
            kept.at,
            kept.state,
            kept.settled_at,
            kept.task_id,
            kept.reason,
            kept.by_work,
        ) == (T0, Settled.OPEN, None, None, None, False)
        assert kept.key == WEB

    async def test_ids_grow(self, store):
        first = await store.add(draft("one"), T0)
        second = await store.add(draft("two"), T0)

        assert second.id > first.id

    async def test_open_ones_come_oldest_first_by_coordinator_or_all(self, store):
        first = await store.add(draft("one"), T0)
        other = await store.add(draft("other", project_id=4), T0 + timedelta(minutes=1))
        second = await store.add(draft("two"), T0 + timedelta(minutes=2))

        assert await store.open(WEB) == [first, second]
        assert await store.open(API) == [other]
        assert await store.open() == [first, other, second]
        # the organisation coordinator has no proposals, nor has a workspace's
        assert await store.open_counts([WEB, API, ACME, ORG]) == {
            WEB: 2,
            API: 1,
            ACME: 0,
            ORG: 0,
        }
        assert await store.open(ORG) == []
        assert await store.open_counts([]) == {}

    async def test_settling_keeps_how_and_leaves_the_open_ones(self, store):
        settled = await store.add(draft("one"), T0)
        kept = await store.add(draft("two"), T0)

        done = await store.settle(
            settled.id,
            Settled.FOLDED,
            T0 + timedelta(minutes=3),
            55,
            "Same bug as task 55",
            False,
        )

        assert done is not None
        assert (
            done.state,
            done.settled_at,
            done.task_id,
            done.reason,
            done.by_work,
        ) == (
            Settled.FOLDED,
            T0 + timedelta(minutes=3),
            55,
            "Same bug as task 55",
            False,
        )
        assert await store.get(settled.id) == done
        assert await store.open() == [kept]

    async def test_a_proposal_is_settled_once(self, store):
        kept = await store.add(draft(), T0)
        first = await store.settle(kept.id, Settled.DROPPED, T0, None, "No", False)

        assert await store.settle(kept.id, Settled.FILED, T0, 88, None, True) is None
        assert await store.settle(999, Settled.FILED, T0, 88, None, True) is None
        assert await store.get(kept.id) == first

    async def test_a_proposal_settled_by_work_says_so(self, store):
        kept = await store.add(draft(), T0)

        done = await store.settle(kept.id, Settled.FILED, T0, 88, None, True)

        assert done is not None and done.by_work and done.reason is None

    async def test_made_from_counts_every_proposal_of_the_task_but_the_filed_ones(
        self, store
    ):
        for state in (
            Settled.FILED,
            Settled.FOLDED,
            Settled.SUBTASK,
            Settled.DROPPED,
            None,
        ):
            kept = await store.add(draft(), T0)
            if state is not None:
                await store.settle(kept.id, state, T0, None, None, False)
        await store.add(draft(origin_id=43), T0)

        assert await store.made_from(42) == 4
        assert await store.made_from(43) == 1
