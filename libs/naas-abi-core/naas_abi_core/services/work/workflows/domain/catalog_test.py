import asyncio
from dataclasses import replace

import pytest

from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_agent_profiles import (
    InMemoryAgentProfiles,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_project_workflows import (
    InMemoryProjectWorkflows,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_recipe_check import (
    InMemoryRecipeCheck,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_schedule_places import (
    InMemorySchedulePlaces,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_seed_source import (
    InMemorySeedSource,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_task_places import (
    InMemoryTaskPlaces,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_workflow_repository import (
    InMemoryWorkflowRepository,
)
from naas_abi_core.services.work.workflows.domain.catalog import WorkflowCatalog
from naas_abi_core.services.work.workflows.domain.models import (
    Agent,
    Column,
    DefaultNotYours,
    InvalidWorkflow,
    PlacedSchedule,
    PlacedTask,
    ProfileChoice,
    ProjectNotFound,
    Recipe,
    Role,
    SeedData,
    WorkflowChanged,
    WorkflowError,
    WorkflowInUse,
    WorkflowNotFound,
)
from naas_abi_core.services.work.workflows.domain.recipes import (
    ProfileNames,
    ProfileRecipeCheck,
)

pytestmark = pytest.mark.anyio

LISTED = {("claude", "claude-opus-5-5")}


class YieldingRepository(InMemoryWorkflowRepository):
    """Gives other requests a turn after every read, as SQLite off the event loop does; `fail_seed` fails the next seed."""

    fail_seed = False

    async def workflows(self):
        read = await super().workflows()
        await asyncio.sleep(0)
        return read

    async def workflow(self, workflow_id):
        read = await super().workflow(workflow_id)
        await asyncio.sleep(0)
        return read

    async def seed(self, workflows):
        if self.fail_seed:
            self.fail_seed = False
            raise OSError("disk full")
        return await super().seed(workflows)


class FailingProjectWorkflows(InMemoryProjectWorkflows):
    """Fails the assign after `fail_after` more of them."""

    fail_after: int | None = None

    async def assign(self, project_id, workflow_id):
        if self.fail_after == 0:
            self.fail_after = None
            raise OSError("disk full")
        if self.fail_after is not None:
            self.fail_after -= 1
        await super().assign(project_id, workflow_id)


class Setup:
    def __init__(self, projects=(10, 11), tasks=()):
        self.repository = YieldingRepository()
        self.projects = FailingProjectWorkflows(projects)
        self.places = InMemoryTaskPlaces(tasks)
        self.catalog = WorkflowCatalog(
            self.repository, self.projects, InMemoryRecipeCheck(LISTED), self.places
        )
        self.changes = 0
        self.catalog.on_change(self._changed)

    def _changed(self):
        self.changes += 1

    async def seeded(self, data=SeedData()):
        await self.catalog.seed(InMemorySeedSource(data))
        return self


async def seeded(data=SeedData(), **options) -> Setup:
    return await Setup(**options).seeded(data)


# Seeding


async def test_seeding_creates_standard_once_and_puts_every_project_on_it_or_its_copy():
    setup = Setup(projects=(10, 11, 12))
    data = SeedData({"review": Recipe("codex")}, 3, {11: frozenset({"security"})})

    assert await setup.catalog.seed(InMemorySeedSource(data)) is True
    assert (
        await setup.catalog.seed(
            InMemorySeedSource(SeedData(turned_off={10: frozenset({"qa"})}))
        )
        is False
    )

    names = {w.id: w.name for w in await setup.catalog.workflows()}
    assert names == {
        1: "Standard",
        2: "Standard subtasks",
        3: "Standard, no Security agent",
        4: "Standard subtasks, no Security agent",
    }
    assert await setup.projects.workflow_ids() == {10: 1, 11: 3, 12: 1}
    assert (await setup.catalog.default()).name == "Standard"
    assert setup.changes == 1


@pytest.mark.parametrize("fails", ["storing the workflows", "placing the projects"])
async def test_seeding_that_stops_partway_seeds_the_same_on_the_next_start(fails):
    data = SeedData(turned_off={11: frozenset({"security"})})
    setup = Setup(projects=(10, 11, 12))
    if fails == "storing the workflows":
        setup.repository.fail_seed = True
    else:
        setup.projects.fail_after = 1

    with pytest.raises(OSError):
        await setup.catalog.seed(InMemorySeedSource(data))
    assert await setup.catalog.seed(InMemorySeedSource(data)) is True

    names = {w.id: w.name for w in await setup.catalog.workflows()}
    assert {
        project: names[workflow]
        for project, workflow in (await setup.projects.workflow_ids()).items()
    } == {10: "Standard", 11: "Standard, no Security agent", 12: "Standard"}


async def test_a_seed_whose_ids_are_taken_moves_no_project():
    setup = Setup(projects=(10, 11))
    lean = await setup.catalog.create("Lean")  # takes id 1, before the seed

    with pytest.raises(WorkflowError, match="Seed before creating workflows"):
        await setup.catalog.seed(InMemorySeedSource())

    assert await setup.projects.workflow_ids() == {10: None, 11: None}
    assert [w.id for w in await setup.catalog.workflows()] == [lean.id]


async def test_projects_without_a_workflow_go_on_the_default_at_every_start():
    setup = await seeded()
    setup.projects.add_project(20)

    assert await setup.catalog.seed(InMemorySeedSource()) is False
    assert (await setup.projects.workflow_ids())[20] == 1


async def test_a_blank_workflow_waits_for_you_from_to_do_to_done():
    setup = await seeded()

    blank = await setup.catalog.create()

    assert (blank.id, blank.name, blank.default, blank.edges) == (
        3,
        "New workflow",
        False,
        (),
    )
    assert [(c.id, c.label, c.final) for c in blank.columns] == [
        ("todo", "To do", False),
        ("done", "Done", True),
    ]
    assert (await setup.catalog.create()).name == "New workflow 2"
    assert (await setup.catalog.create("  Lean ")).name == "Lean"
    assert setup.changes == 4


async def test_a_copy_keeps_everything_but_its_name_and_the_default():
    setup = await seeded()
    standard = await setup.catalog.workflow(1)

    copy = await setup.catalog.create(copy_of=1)

    assert copy == replace(standard, id=3, name="Standard copy", default=False)
    assert (await setup.catalog.create(copy_of=1)).name == "Standard copy 2"
    assert (await setup.catalog.create("Mine", copy_of=2)).start == "in_progress"


async def test_a_copy_shares_the_subtask_workflow_unless_it_is_asked_to_copy_it_too():
    setup = await seeded()
    standard = await setup.catalog.workflow(1)

    shared = await setup.catalog.create(copy_of=1)
    both = await setup.catalog.create(copy_of=1, copy_subtasks=True)

    assert shared.subtasks == standard.subtasks == 2
    subtasks = await setup.catalog.workflow(2)
    subtask_copy = await setup.catalog.workflow(both.subtasks)
    assert both == replace(
        standard, id=5, name="Standard copy 2", subtasks=4, default=False
    )
    assert subtask_copy == replace(
        subtasks, id=4, name="Standard subtasks copy", default=False
    )
    assert [w.name for w in await setup.catalog.workflows()] == [
        "Standard",
        "Standard subtasks",
        "Standard copy",
        "Standard subtasks copy",
        "Standard copy 2",
    ]
    assert (
        await setup.catalog.workflow(1) == standard
        and await setup.catalog.workflow(2) == subtasks
    )


async def test_copying_both_gives_the_subtask_copy_a_free_name_and_tells_the_board_once():
    setup = await seeded()
    await setup.catalog.create("Standard subtasks copy")
    changes = setup.changes

    both = await setup.catalog.create("Mine", copy_of=1, copy_subtasks=True)

    assert (
        await setup.catalog.workflow(both.subtasks)
    ).name == "Standard subtasks copy 2"
    assert setup.changes == changes + 1


async def test_copying_both_never_gives_the_subtask_copy_the_name_chosen_for_the_copy():
    setup = await seeded()

    both = await setup.catalog.create(
        "Standard subtasks copy", copy_of=1, copy_subtasks=True
    )

    assert both.name == "Standard subtasks copy"
    assert (
        await setup.catalog.workflow(both.subtasks)
    ).name == "Standard subtasks copy 2"


async def test_copying_both_leaves_neither_when_the_copy_is_refused():
    setup = await seeded()
    before = await setup.catalog.workflows()
    changes = setup.changes

    with pytest.raises(
        InvalidWorkflow, match="A workflow named standard already exists"
    ):
        await setup.catalog.create("standard", copy_of=1, copy_subtasks=True)
    with pytest.raises(InvalidWorkflow, match="1 to 60 characters"):
        await setup.catalog.create("x" * 61, copy_of=1, copy_subtasks=True)

    assert await setup.catalog.workflows() == before
    assert setup.changes == changes


async def test_copying_both_leaves_neither_when_the_copy_cannot_be_stored():
    setup = await seeded()
    before = await setup.catalog.workflows()
    adding = setup.repository.add

    async def add(workflow):
        if workflow.name == "Standard copy":
            raise OSError("disk full")
        return await adding(workflow)

    setup.repository.add = add
    with pytest.raises(OSError, match="disk full"):
        await setup.catalog.create(copy_of=1, copy_subtasks=True)

    assert await setup.catalog.workflows() == before


async def test_copying_the_subtask_workflow_too_changes_nothing_without_one_to_copy():
    setup = await seeded()

    subtask_workflow = await setup.catalog.create(copy_of=2, copy_subtasks=True)
    blank_copy = await setup.catalog.create(
        "Plain", copy_of=subtask_workflow.id, copy_subtasks=True
    )

    assert (subtask_workflow.name, subtask_workflow.subtasks) == (
        "Standard subtasks copy",
        None,
    )
    assert (blank_copy.name, blank_copy.subtasks) == ("Plain", None)
    assert len(await setup.catalog.workflows()) == 4


async def test_copying_the_subtask_workflow_too_is_refused_without_a_workflow_to_copy():
    setup = await seeded()

    with pytest.raises(
        InvalidWorkflow, match="copy_subtasks.*copy_of|copy_of.*copy_subtasks"
    ):
        await setup.catalog.create(copy_subtasks=True)
    assert len(await setup.catalog.workflows()) == 2


async def test_creating_is_refused_with_the_reason():
    setup = await seeded()

    with pytest.raises(InvalidWorkflow, match="There is no workflow 9 to copy"):
        await setup.catalog.create(copy_of=9)
    with pytest.raises(
        InvalidWorkflow, match="A workflow named standard already exists"
    ):
        await setup.catalog.create("standard")
    with pytest.raises(InvalidWorkflow, match="1 to 60 characters"):
        await setup.catalog.create("x" * 61)


async def test_the_first_workflow_is_the_default():
    setup = Setup()

    assert (await setup.catalog.create()).default is True


# Updating


async def test_updating_saves_the_workflow_trimmed():
    setup = await seeded()
    standard = await setup.catalog.workflow(1)

    saved = await setup.catalog.update(
        replace(standard, name=" Standard flow ", send_back_limit=7)
    )

    assert (saved.name, saved.send_back_limit) == ("Standard flow", 7)
    assert await setup.catalog.workflow(1) == saved
    assert setup.changes == 2


async def test_updating_an_unknown_workflow_is_refused():
    setup = await seeded()

    with pytest.raises(WorkflowNotFound):
        await setup.catalog.update(replace(await setup.catalog.workflow(1), id=9))


async def test_making_a_workflow_the_default_takes_it_over_and_the_only_default_stays_one():
    setup = await seeded()
    lean = await setup.catalog.create("Lean")

    await setup.catalog.update(replace(lean, default=True), chooses_default=True)

    assert [w.name for w in await setup.catalog.workflows() if w.default] == ["Lean"]
    with pytest.raises(InvalidWorkflow, match="One workflow must be the default"):
        await setup.catalog.update(
            replace(await setup.catalog.workflow(lean.id), default=False)
        )


async def test_recipes_are_checked_and_a_new_model_must_be_listed():
    setup = await seeded()
    standard = await setup.catalog.workflow(1)
    review = standard.column("review")

    def with_review_recipe(recipe):
        agent = replace(review.agents[0], recipe=recipe)
        return replace(
            standard,
            columns=tuple(
                replace(c, agents=(agent,)) if c.id == "review" else c
                for c in standard.columns
            ),
        )

    with pytest.raises(
        InvalidWorkflow, match="Review's recipe: 'gpt-x' isn't a model offered"
    ):
        await setup.catalog.update(with_review_recipe(Recipe("claude", "gpt-x")))
    with pytest.raises(
        InvalidWorkflow, match="Review's recipe: Unknown provider 'gemini'"
    ) as refused:
        await setup.catalog.update(with_review_recipe(Recipe("gemini")))
    assert refused.value.element == "agent:review"
    saved = await setup.catalog.update(
        with_review_recipe(Recipe("claude", "claude-opus-5-5", None, " Be terse. "))
    )
    assert saved.column("review").agents[0].recipe == Recipe(
        "claude", "claude-opus-5-5", None, "Be terse."
    )


async def test_a_model_already_saved_is_not_checked_again():
    setup = await seeded(SeedData({"review": Recipe("claude", "gone-model")}))
    standard = await setup.catalog.workflow(1)

    assert await setup.catalog.update(replace(standard, send_back_limit=4)) is not None
    standard = await setup.catalog.workflow(1)
    # A new agent choosing it is checked.
    lint = Agent("lint", "Lint", Role.REVIEWS, recipe=Recipe("claude", "gone-model"))
    with_lint = replace(
        standard,
        columns=(
            *standard.columns[:5],
            Column("lint", "Lint", (lint,)),
            *standard.columns[5:],
        ),
    )
    with pytest.raises(InvalidWorkflow, match="Lint's recipe"):
        await setup.catalog.update(with_lint)


async def test_column_ids_are_fixed_once_saved():
    setup = await seeded()
    standard = await setup.catalog.workflow(1)
    renamed = replace(
        standard,
        columns=tuple(
            replace(c, id="checks") if c.id == "qa" else c for c in standard.columns
        ),
        edges=(),
    )

    with pytest.raises(InvalidWorkflow, match="QA keeps the id qa"):
        await setup.catalog.update(renamed)


def without(workflow, column_id):
    return replace(
        workflow,
        columns=tuple(c for c in workflow.columns if c.id != column_id),
        edges=tuple(e for e in workflow.edges if column_id not in (e.source, e.target)),
    )


async def test_removing_a_column_is_refused_while_tasks_on_the_workflow_sit_there_naming_five():
    tasks = [PlacedTask(task_id, f"Task {task_id}", 1, "qa") for task_id in range(1, 8)]
    setup = await seeded(tasks=(*tasks, PlacedTask(20, "Elsewhere", 1, "security")))
    standard = await setup.catalog.workflow(1)

    with pytest.raises(WorkflowInUse) as refusal:
        await setup.catalog.update(without(standard, "qa"))
    assert str(refusal.value) == (
        "Tasks sit in QA: #1 Task 1, #2 Task 2, #3 Task 3, #4 Task 4, #5 Task 5 and 2 more. Move them out before removing the column."
    )


async def test_a_column_goes_once_no_task_on_the_workflow_sits_there():
    # Tasks keep the workflow they were created on, whatever their project follows now.
    setup = await seeded(
        projects=(10, 11),
        tasks=(PlacedTask(1, "Sub", 2, "qa"), PlacedTask(2, "Other", 3, "qa")),
    )
    lean = await setup.catalog.create("Lean")
    await setup.catalog.assign(10, lean.id)

    saved = await setup.catalog.update(without(await setup.catalog.workflow(1), "qa"))

    assert saved.column("qa") is None


async def test_no_task_moves_between_checking_a_removed_column_and_saving():
    setup = await seeded(tasks=(PlacedTask(1, "Fix login", 1, "review"),))
    saving = setup.repository.save
    held = []

    async def save(workflows):
        held.append(setup.places.lock.locked())
        await saving(workflows)

    setup.repository.save = save
    await setup.catalog.update(without(await setup.catalog.workflow(1), "qa"))

    assert held == [True]


async def test_removing_a_subtask_column_is_refused_while_subtasks_on_it_sit_there():
    setup = await seeded(
        tasks=(
            PlacedTask(1, "Parent", 1, "security"),
            PlacedTask(2, "Sub", 2, "security"),
        )
    )
    subtasks = await setup.catalog.workflow(2)

    with pytest.raises(
        WorkflowInUse, match="Tasks sit in Security: #2 Sub. Move them out"
    ):
        await setup.catalog.update(without(subtasks, "security"))


async def test_saving_breaks_no_rule_for_the_workflows_naming_it_for_subtasks():
    setup = await seeded()

    with pytest.raises(
        InvalidWorkflow,
        match="Standard subtasks is a subtask workflow: it needs a start column",
    ):
        await setup.catalog.update(replace(await setup.catalog.workflow(2), start=None))


async def test_a_save_of_a_workflow_saved_since_it_was_read_is_refused():
    """Two admins read version v; the second save names v too, and the first one changed it since."""
    setup = await seeded()
    first, second = await setup.catalog.workflow(1), await setup.catalog.workflow(1)

    await setup.catalog.update(replace(first, send_back_limit=7))
    with pytest.raises(WorkflowChanged, match="saved since you read it"):
        await setup.catalog.update(replace(second, send_back_limit=9))

    assert (await setup.catalog.workflow(1)).send_back_limit == 7
    again = await setup.catalog.workflow(1)
    assert (
        await setup.catalog.update(replace(again, send_back_limit=9))
    ).send_back_limit == 9


async def test_concurrent_default_changes_leave_exactly_one_default():
    setup = await seeded()
    lean, mine = await setup.catalog.create("Lean"), await setup.catalog.create("Mine")

    await asyncio.gather(
        setup.catalog.update(replace(lean, default=True), chooses_default=True),
        setup.catalog.update(replace(mine, default=True), chooses_default=True),
    )

    assert [w.name for w in await setup.catalog.workflows() if w.default] == ["Mine"]


async def test_an_edit_made_while_another_workflow_takes_the_default_over_is_kept():
    setup = await seeded()
    lean = await setup.catalog.create("Lean")
    standard = await setup.catalog.workflow(1)

    await asyncio.gather(
        setup.catalog.update(replace(lean, default=True), chooses_default=True),
        setup.catalog.update(
            replace(standard, send_back_limit=9), chooses_default=True
        ),
    )

    saved = await setup.catalog.workflow(1)
    # An admin's edit read Standard as the default, saved after Lean took the default over: it keeps both. Anyone
    # else's is refused (test_only_who_chooses_the_default_takes_it…).
    assert saved.send_back_limit == 9
    assert [w.name for w in await setup.catalog.workflows() if w.default] == [
        "Standard"
    ]


async def test_deleting_while_a_save_runs_never_saves_a_deleted_workflow():
    setup = await seeded()
    lean = await setup.catalog.create("Lean")

    deleted, saved = await asyncio.gather(
        setup.catalog.delete(lean.id),
        setup.catalog.update(replace(lean, send_back_limit=2)),
        return_exceptions=True,
    )

    assert deleted is None and isinstance(saved, WorkflowNotFound)
    assert [w.name for w in await setup.catalog.workflows()] == [
        "Standard",
        "Standard subtasks",
    ]


async def test_a_workflow_kept_for_a_project_s_change_is_deleted_only_after_it():
    """A project's change puts it on the workflow in one write, while the workflow is kept: a delete waits for it,
    then sees the project on it."""
    setup = await seeded(projects=(10,))
    lean = await setup.catalog.create("Lean")
    deleting: asyncio.Task[None] | None = None

    async with setup.catalog.kept(lean.id) as kept:
        assert kept.id == lean.id
        deleting = asyncio.create_task(setup.catalog.delete(lean.id))
        await asyncio.sleep(0.01)
        assert not deleting.done()
        await setup.projects.assign(10, lean.id)  # the project's one write

    with pytest.raises(WorkflowInUse):
        await deleting
    with pytest.raises(WorkflowNotFound):
        async with setup.catalog.kept(999):
            pass


# Deleting


async def test_deleting_a_workflow_nobody_uses():
    setup = await seeded()
    lean = await setup.catalog.create("Lean")

    await setup.catalog.delete(lean.id)

    assert [w.name for w in await setup.catalog.workflows()] == [
        "Standard",
        "Standard subtasks",
    ]
    with pytest.raises(WorkflowNotFound):
        await setup.catalog.delete(lean.id)


async def test_deleting_is_refused_while_it_is_the_default_projects_use_it_or_it_serves_subtasks():
    setup = await seeded(projects=(10,))
    lean = await setup.catalog.create("Lean")
    await setup.catalog.assign(10, lean.id)

    with pytest.raises(
        WorkflowInUse,
        match="Standard is the default workflow: make another one the default first",
    ):
        await setup.catalog.delete(1)
    with pytest.raises(
        WorkflowInUse, match="1 project follows Lean: put it on another workflow first"
    ):
        await setup.catalog.delete(lean.id)
    with pytest.raises(
        WorkflowInUse,
        match="Standard names Standard subtasks for its subtasks: choose another subtask workflow there first",
    ):
        await setup.catalog.delete(2)


async def test_deleting_is_refused_while_tasks_follow_it_naming_five():
    setup = await seeded(projects=(10,))
    lean = await setup.catalog.create("Lean")
    setup.places.placed = [
        PlacedTask(task_id, f"Task {task_id}", lean.id, "done")
        for task_id in range(1, 7)
    ]

    with pytest.raises(WorkflowInUse) as refusal:
        await setup.catalog.delete(lean.id)
    assert str(refusal.value) == (
        "Tasks follow Lean: #1 Task 1, #2 Task 2, #3 Task 3, #4 Task 4, #5 Task 5 and 1 more. A task keeps the workflow it "
        "was created on, archived or not: delete them first."
    )

    setup.places.placed = []
    await setup.catalog.delete(lean.id)


# Projects


async def test_a_project_goes_on_another_workflow():
    setup = await seeded()
    lean = await setup.catalog.create("Lean")

    await setup.catalog.assign(10, lean.id)

    assert (await setup.projects.workflow_ids())[10] == lean.id
    with pytest.raises(InvalidWorkflow, match="There is no workflow 9"):
        await setup.catalog.assign(10, 9)
    with pytest.raises(ProjectNotFound):
        await setup.catalog.assign(99, lean.id)


# Schedules


class SchedulesSetup(Setup):
    def __init__(self, schedules=(), **options):
        super().__init__(**options)
        self.schedule_places = InMemorySchedulePlaces(schedules)
        self.catalog = WorkflowCatalog(
            self.repository,
            self.projects,
            InMemoryRecipeCheck(LISTED),
            self.places,
            self.schedule_places,
        )
        self.catalog.on_change(self._changed)


async def seeded_with_schedules(*schedules) -> SchedulesSetup:
    setup = SchedulesSetup(schedules)
    await setup.catalog.seed(InMemorySeedSource(SeedData()))
    return setup


async def test_deleting_a_workflow_is_refused_while_schedules_follow_it_naming_five():
    setup = await seeded_with_schedules()
    lean = await setup.catalog.create("Lean")
    setup.schedule_places.placed = [
        PlacedSchedule(n, f"Audit {n}", lean.id, "done") for n in range(1, 7)
    ]

    with pytest.raises(WorkflowInUse) as refusal:
        await setup.catalog.delete(lean.id)
    assert str(refusal.value) == (
        "Schedules follow Lean: #1 Audit 1, #2 Audit 2, #3 Audit 3, #4 Audit 4, #5 Audit 5 and 1 more. Each run makes its "
        "task on the workflow: put them on another one, or delete them, first."
    )

    setup.schedule_places.placed = [PlacedSchedule(9, "Elsewhere", 1, "done")]
    await setup.catalog.delete(lean.id)
    assert [w.name for w in await setup.catalog.workflows()] == [
        "Standard",
        "Standard subtasks",
    ]


async def test_removing_a_column_is_refused_while_a_schedule_starts_there():
    setup = await seeded_with_schedules(
        PlacedSchedule(4, "Weekly audit", 1, "security"),
        PlacedSchedule(5, "Elsewhere", 2, "security"),
    )
    standard = await setup.catalog.workflow(1)

    with pytest.raises(WorkflowInUse) as refusal:
        await setup.catalog.update(without(standard, "security"))
    assert str(refusal.value) == (
        "Schedules start in Security: #4 Weekly audit. Start them in another column, or delete them, before removing the column."
    )
    assert (await setup.catalog.workflow(1)).column("security") is not None

    setup.schedule_places.placed = [
        PlacedSchedule(5, "Elsewhere", 2, "security"),
        PlacedSchedule(6, "Other column", 1, "qa"),
    ]
    assert (await setup.catalog.update(without(standard, "security"))).column(
        "security"
    ) is None


async def test_the_tasks_that_sit_in_a_column_are_named_before_the_schedules_that_start_there():
    setup = SchedulesSetup(
        (PlacedSchedule(4, "Weekly audit", 1, "qa"),),
        tasks=(PlacedTask(1, "Fix login", 1, "qa"),),
    )
    await setup.catalog.seed(InMemorySeedSource(SeedData()))

    with pytest.raises(WorkflowInUse, match="Tasks sit in QA: #1 Fix login"):
        await setup.catalog.update(without(await setup.catalog.workflow(1), "qa"))


async def test_schedules_are_held_still_before_tasks_while_a_workflow_is_saved_or_deleted():
    setup = await seeded_with_schedules()
    held = []
    saving = setup.repository.save

    async def save(workflows):
        held.append((setup.schedule_places.lock.locked(), setup.places.lock.locked()))
        await saving(workflows)

    setup.repository.save = save
    await setup.catalog.update(without(await setup.catalog.workflow(1), "qa"))

    assert held == [(True, True)]


async def test_without_schedule_places_nothing_is_refused_for_schedules():
    setup = await seeded()
    lean = await setup.catalog.create("Lean")

    await setup.catalog.delete(lean.id)


# Whose each workflow is


async def test_a_workflow_is_its_creator_s_and_both_copies_are_and_seeded_ones_are_no_one_s_yet():
    setup = await seeded()

    blank = await setup.catalog.create(owner_id="user:3")
    both = await setup.catalog.create(
        "Mine", copy_of=1, copy_subtasks=True, owner_id="user:4"
    )

    assert blank.owner_id == "user:3"
    assert (both.owner_id, (await setup.catalog.workflow(both.subtasks)).owner_id) == (
        "user:4",
        "user:4",
    )
    assert {w.owner_id for w in await setup.catalog.workflows() if w.id in (1, 2)} == {
        None
    }


async def test_an_edit_keeps_its_owner_whatever_it_sends_and_taking_the_default_keeps_the_other_s():
    setup = await seeded()
    await setup.catalog.give_unowned("user:1")
    mine = await setup.catalog.create(owner_id="user:3")

    saved = await setup.catalog.update(
        replace(mine, name="Lean", owner_id="user:9", default=True),
        chooses_default=True,
    )

    assert (saved.owner_id, (await setup.catalog.workflow(mine.id)).owner_id) == (
        "user:3",
        "user:3",
    )
    assert (await setup.catalog.workflow(1)).owner_id == "user:1"


async def test_only_who_chooses_the_default_takes_it_and_the_default_keeps_it_saved_as_it_is():
    """Decided as it saves, under the catalog's lock: an edit sent while it was the default, saved after
    an admin made another one the default, doesn't take it back."""
    setup = await seeded()
    standard = await setup.catalog.workflow(1)
    lean = await setup.catalog.create(owner_id="user:3")

    with pytest.raises(
        DefaultNotYours, match="Only admins choose the default workflow"
    ):
        await setup.catalog.update(replace(lean, default=True))
    assert (await setup.catalog.default()).id == standard.id
    # Saving the default as the default, its other changes too, is anyone's who may change it.
    assert (await setup.catalog.update(replace(standard, send_back_limit=9))).default
    # Its owner's editor sends `default: true` back; meanwhile an admin made Lean the default.
    stale = replace(await setup.catalog.workflow(1), send_back_limit=8)
    await setup.catalog.update(replace(lean, default=True), chooses_default=True)
    with pytest.raises(DefaultNotYours):
        await setup.catalog.update(stale)
    assert (await setup.catalog.default()).id == lean.id


async def test_workflows_no_one_owns_go_to_one_user_and_a_user_s_go_on_one_by_one():
    setup = await seeded()
    mine = await setup.catalog.create(owner_id="user:3")
    changes = setup.changes

    await setup.catalog.give_unowned("user:1")
    assert [w.owner_id for w in await setup.catalog.workflows()] == [
        "user:1",
        "user:1",
        "user:3",
    ]
    assert await setup.catalog.owners() == {"user:1", "user:3"}
    assert [w.id for w in await setup.catalog.owned_by("user:3")] == [mine.id]

    await setup.catalog.hand_over(mine.id, "user:1")
    assert (await setup.catalog.workflow(mine.id)).owner_id == "user:1"
    assert setup.changes == changes + 2
    with pytest.raises(WorkflowNotFound):
        await setup.catalog.hand_over(404, "user:1")


async def test_recipes_on_agent_profiles_name_the_agent_refused():
    """The catalog with `ProfileRecipeCheck`: a seed on the engine's profile, a model the workspace does not offer."""
    profiles = InMemoryAgentProfiles(
        [ProfileChoice("claude-code", "Claude Code", "claude-sonnet-5", True, False)]
    )
    catalog = WorkflowCatalog(
        InMemoryWorkflowRepository(),
        InMemoryProjectWorkflows({}),
        ProfileRecipeCheck(profiles, ProfileNames({"claude": "claude-code"})),
    )
    await catalog.seed(InMemorySeedSource(SeedData(agent="claude-code")))
    standard = await catalog.workflow(1)
    assert {a.recipe.provider for a in standard.agents} == {"claude-code"}
    # Saved as seeded: the profile is there, and no model is chosen.
    assert await catalog.update(replace(standard, send_back_limit=4)) is not None
    standard = await catalog.workflow(1)
    qa = standard.column("qa")
    assert qa is not None
    chosen = replace(qa.agents[0], recipe=Recipe("claude-code", "claude-sonnet-5"))
    with pytest.raises(
        InvalidWorkflow, match="does not offer claude-sonnet-5"
    ) as refused:
        await catalog.update(
            replace(
                standard,
                columns=tuple(
                    replace(c, agents=(chosen,)) if c.id == "qa" else c
                    for c in standard.columns
                ),
            )
        )
    assert refused.value.element == "agent:qa"
