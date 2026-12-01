"""Generic tests every WorkflowRepository adapter must pass. Subclass and provide a `repository` fixture: a repository
bound to a workspace, and, for the tests of two workspaces, a `repository_of` fixture: a function that gives the
repository of another workspace on the same storage."""

from dataclasses import replace

import pytest

from naas_abi_core.services.work.workflows.domain.models import (
    Column,
    Recipe,
    Workflow,
    WorkflowChanged,
    WorkflowError,
)
from naas_abi_core.services.work.workflows.domain.standard import (
    DEFAULT_RECIPES,
    standard,
    standard_subtasks,
)

STANDARD = standard(
    1,
    2,
    {
        **DEFAULT_RECIPES,
        "review": Recipe("codex", "gpt-6.1-sol", "high", "Be terse.\nShip it."),
    },
    3,
)
SUBTASKS = standard_subtasks(2, DEFAULT_RECIPES, 3)
LEAN = Workflow(
    0, "Lean", (Column("todo", "To do"), Column("done", "Done", final=True))
)


class WorkflowRepositoryContract:
    async def test_seeding_stores_the_workflows_with_their_ids_once(self, repository):
        assert await repository.workflows() == []
        assert await repository.seeded() is False

        assert await repository.seed([STANDARD, SUBTASKS]) is True
        assert await repository.seed([replace(LEAN, id=3)]) is False

        assert await repository.seeded() is True
        assert await repository.workflows() == [STANDARD, SUBTASKS]
        assert await repository.workflow(1) == STANDARD
        assert await repository.workflow(3) is None

    async def test_new_workflows_get_ids_after_the_seeded_ones(self, repository):
        await repository.seed([STANDARD, SUBTASKS])

        lean = await repository.add(replace(LEAN, id=1))
        other = await repository.add(replace(LEAN, name="Other"))

        assert (lean.id, other.id) == (3, 4)
        assert await repository.workflows() == [
            STANDARD,
            SUBTASKS,
            replace(LEAN, id=3),
            replace(LEAN, id=4, name="Other"),
        ]

    async def test_the_seed_is_checked_by_its_marker_only(self, repository):
        await repository.seed([STANDARD, SUBTASKS])
        await repository.delete(1)
        await repository.delete(2)

        assert await repository.seed([STANDARD, SUBTASKS]) is False
        assert await repository.workflows() == []

    async def test_a_seed_whose_ids_hold_other_workflows_is_refused(self, repository):
        await repository.add(LEAN)

        with pytest.raises(WorkflowError):
            await repository.seed([STANDARD, SUBTASKS])
        assert await repository.seeded() is False

    async def test_one_workflow_is_the_default_and_taking_it_over_leaves_one(
        self, repository
    ):
        await repository.seed([STANDARD, SUBTASKS])
        lean = await repository.add(LEAN)

        await repository.save([replace(lean, default=True)])

        assert [w.id for w in await repository.workflows() if w.default] == [lean.id]
        await repository.save(
            [replace(await repository.workflow(lean.id), default=False)]
        )
        assert [w.default for w in await repository.workflows()] == [
            False,
            False,
            False,
        ]

    async def test_a_workflow_added_as_the_default_is_the_only_default(
        self, repository
    ):
        lean = await repository.add(replace(LEAN, default=True))
        other = await repository.add(replace(LEAN, name="Other", default=True))

        assert [(w.id, w.default) for w in await repository.workflows()] == [
            (lean.id, False),
            (other.id, True),
        ]

    async def test_taking_the_default_over_leaves_each_workflow_s_version(
        self, repository
    ):
        await repository.seed([STANDARD, SUBTASKS])
        standard, subtasks = await repository.workflows()

        await repository.save(
            [replace(standard, default=False), replace(subtasks, default=True)]
        )

        assert [w.version for w in await repository.workflows()] == [
            standard.version,
            subtasks.version,
        ]

    async def test_saving_replaces_every_field_of_each_workflow(self, repository):
        await repository.seed([STANDARD, SUBTASKS])
        changed = replace(
            STANDARD,
            name="Ours",
            send_back_limit=7,
            default=False,
            edges=STANDARD.edges[:2],
            columns=STANDARD.columns[:5],
        )

        await repository.save([changed, replace(SUBTASKS, default=True)])

        assert await repository.workflows() == [
            changed,
            replace(SUBTASKS, default=True),
        ]

    async def test_saving_an_unknown_workflow_saves_nothing(self, repository):
        await repository.seed([STANDARD, SUBTASKS])

        with pytest.raises(LookupError):
            await repository.save([replace(STANDARD, name="Ours"), replace(LEAN, id=9)])

        assert await repository.workflow(1) == STANDARD

    async def test_a_workflow_saved_since_it_was_read_is_not_saved_over(
        self, repository
    ):
        await repository.seed([STANDARD, SUBTASKS])
        read = await repository.workflow(1)
        await repository.save([replace(read, name="First")])

        with pytest.raises(WorkflowChanged):
            await repository.save([replace(read, name="Second")])

        assert (await repository.workflow(1)).name == "First"
        await repository.save([replace(await repository.workflow(1), name="Second")])
        assert (await repository.workflow(1)).name == "Second"

    async def test_deleting_forgets_the_workflow_and_its_id_is_not_reused(
        self, repository
    ):
        lean = await repository.add(LEAN)
        await repository.delete(lean.id)
        await repository.delete(99)

        assert await repository.workflows() == []
        assert (await repository.add(LEAN)).id == lean.id + 1

    async def test_each_workflow_keeps_its_owner_through_adding_and_saving(
        self, repository
    ):
        """Its owner: its creator, or who got it when they left; none for one seeded."""
        await repository.seed([STANDARD, SUBTASKS])
        mine = await repository.add(replace(LEAN, owner_id="user:3"))

        await repository.save(
            [
                replace(await repository.workflow(1), owner_id="user:1"),
                replace(mine, owner_id="user:4"),
            ]
        )

        assert [w.owner_id for w in await repository.workflows()] == [
            "user:1",
            None,
            "user:4",
        ]
        assert (await repository.workflow(mine.id)).owner_id == "user:4"

    async def test_workflows_with_one_name_ignoring_case_are_refused(self, repository):
        await repository.add(LEAN)

        with pytest.raises(WorkflowError):
            await repository.add(replace(LEAN, name="LEAN"))
        assert [w.name for w in await repository.workflows()] == ["Lean"]

    async def test_each_workspace_has_its_own_workflows(
        self, repository, repository_of
    ):
        other = repository_of("w-other")
        await repository.seed([STANDARD, SUBTASKS])

        assert await other.workflows() == []
        assert await other.seeded() is False
        assert await other.seed([STANDARD, SUBTASKS]) is True
        await other.add(LEAN)
        assert (await repository.add(LEAN)).id == 3
        assert [w.name for w in await repository.workflows()] == [
            "Standard",
            "Standard subtasks",
            "Lean",
        ]
