import asyncio
import contextlib
import dataclasses
from collections.abc import AsyncIterator, Callable

from naas_abi_core.services.work.workflows.domain.models import (
    Column,
    DefaultNotYours,
    InvalidWorkflow,
    PlacedSchedule,
    PlacedTask,
    ProjectNotFound,
    Workflow,
    WorkflowChanged,
    WorkflowError,
    WorkflowInUse,
    WorkflowNotFound,
    agent_element,
)
from naas_abi_core.services.work.workflows.domain.standard import seed_plan
from naas_abi_core.services.work.workflows.domain.validation import (
    MAX_NAME,
    check_fixed_ids,
    validate,
)
from naas_abi_core.services.work.workflows.ports import (
    ProjectWorkflows,
    RecipeCheck,
    SchedulePlaces,
    SeedSource,
    TaskPlaces,
    WorkflowRepository,
)

BLANK = "New workflow"
BLANK_COLUMNS = (Column("todo", "To do"), Column("done", "Done", final=True))
NAMED_TASKS = 5  # a refusal names this many tasks at most


def _tasks(tasks: list[PlacedTask] | list[PlacedSchedule]) -> str:
    """Tasks or schedules, by number and title."""
    named = ", ".join(f"#{task.id} {task.title}" for task in tasks[:NAMED_TASKS])
    return (
        f"{named} and {len(tasks) - NAMED_TASKS} more"
        if len(tasks) > NAMED_TASKS
        else named
    )


class WorkflowCatalog:
    """The workflows of one workspace, which its admins build: each project of the workspace follows one, and editing
    a workflow changes it for every project on it. Each task keeps the workflow it was created on, whose rules move it.
    Standard is seeded once per workspace. Each task's agents start, stop and resume by its workflow.

    In one process, changes run one at a time: each one reads what it checks against and saves, with no other change
    in between. Across processes, each save names the version it read (CAS): an edit is never saved over with what was
    read before it, and the default is one workspace document, so there is always one default at most."""

    def __init__(
        self,
        repository: WorkflowRepository,
        projects: ProjectWorkflows,
        recipes: RecipeCheck,
        tasks: TaskPlaces | None = None,
        schedules: SchedulePlaces | None = None,
    ) -> None:
        """Without `tasks`, removing a column or deleting a workflow is never refused for the tasks on it; without
        `schedules`, never for the schedules that make tasks on it."""
        self._repository = repository
        self._projects = projects
        self._recipes = recipes
        self._tasks = tasks
        self._schedules = schedules
        self._listeners: list[Callable[[], None]] = []
        self._writing = asyncio.Lock()

    def on_change(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    async def workflows(self) -> list[Workflow]:
        return await self._repository.workflows()

    async def workflow(self, workflow_id: int) -> Workflow:
        if (workflow := await self._repository.workflow(workflow_id)) is None:
            raise WorkflowNotFound(workflow_id)
        return workflow

    async def default(self) -> Workflow | None:
        """The workflow new projects follow; None before seeding."""
        return next(
            (
                workflow
                for workflow in await self._repository.workflows()
                if workflow.default
            ),
            None,
        )

    async def seed(self, source: SeedSource) -> bool:
        """Once: Standard and Standard subtasks, from the saved recipes and send-back limit, and a copy for each set of
        columns projects turned the agent off in, which those projects go on. Then, at every start, projects without a
        workflow go on the default. Whether it seeded.

        Every project is put on its planned workflow before the workflows are stored, then the seed's marker. The
        plan's ids are fixed, and the seed checks its marker only, so a start that stopped in between plans and places
        the same again next time. A planned id that holds another workflow (one created before the seed) is refused
        with WorkflowError before any project moves."""
        async with self._writing:
            seeded = False
            if not await self._repository.seeded():
                workflows, placed = seed_plan(await source.seed_data(), first_id=1)
                stored = {w.id: w for w in await self._repository.workflows()}
                if taken := [
                    w.id
                    for w in workflows
                    if w.id in stored
                    and dataclasses.replace(stored[w.id], default=False)
                    != dataclasses.replace(w, default=False)
                ]:
                    raise WorkflowError(
                        f"Workflow {taken[0]} exists already: the seed needs its id. Seed before creating workflows."
                    )
                default_id = next(
                    workflow.id for workflow in workflows if workflow.default
                )
                for project_id in await self._projects.workflow_ids():
                    await self._projects.assign(
                        project_id, placed.get(project_id, default_id)
                    )
                seeded = await self._repository.seed(workflows)
            if default := await self.default():
                for project_id, workflow_id in (
                    await self._projects.workflow_ids()
                ).items():
                    if workflow_id is None:
                        await self._projects.assign(project_id, default.id)
        if seeded:
            self._changed()
        return seeded

    async def create(
        self,
        name: str | None = None,
        copy_of: int | None = None,
        copy_subtasks: bool = False,
        owner_id: str | None = None,
    ) -> Workflow:
        """A blank workflow, To do → Done, or a copy of another; never the default unless it is the first. With
        `copy_subtasks`, a source that names a subtask workflow has that one copied too and the copy names the new one:
        both are stored or neither. It needs a source to copy, and changes nothing for one without a subtask workflow.
        Both are `owner_id`'s, who made them."""
        async with self._writing:
            workflow = await self._create(name, copy_of, copy_subtasks, owner_id)
        self._changed()
        return workflow

    async def _create(
        self,
        name: str | None,
        copy_of: int | None,
        copy_subtasks: bool,
        owner_id: str | None,
    ) -> Workflow:
        existing = await self._repository.workflows()
        if copy_of is None:
            if copy_subtasks:
                raise InvalidWorkflow(
                    "copy_subtasks copies the subtask workflow of a workflow: give the copy_of to copy."
                )
            source = Workflow(0, BLANK, BLANK_COLUMNS)
        elif (copied := next((w for w in existing if w.id == copy_of), None)) is None:
            raise InvalidWorkflow(f"There is no workflow {copy_of} to copy.")
        else:
            source = copied
        if name is None:
            name = _free_name(
                BLANK if copy_of is None else f"{source.name} copy", existing
            )
        draft = dataclasses.replace(
            source,
            id=0,
            name=name,
            default=not any(w.default for w in existing),
            owner_id=owner_id,
        )
        subtasks = (
            next((w for w in existing if w.id == source.subtasks), None)
            if copy_subtasks
            else None
        )
        if subtasks is None:
            return await self._repository.add(validate(draft, existing))
        # The copy is checked against the subtask copy it will name, which is stored first and removed if it fails.
        taken = [*existing, draft]
        subtask_draft = dataclasses.replace(
            subtasks,
            id=0,
            name=_free_name(f"{subtasks.name} copy", taken),
            default=False,
            owner_id=owner_id,
        )
        subtask_copy = await self._repository.add(validate(subtask_draft, existing))
        try:
            return await self._repository.add(
                validate(
                    dataclasses.replace(draft, subtasks=subtask_copy.id),
                    [*existing, subtask_copy],
                )
            )
        except BaseException:
            await self._repository.delete(subtask_copy.id)
            raise

    async def update(
        self, workflow: Workflow, *, chooses_default: bool = False
    ) -> Workflow:
        """Raises WorkflowNotFound, InvalidWorkflow with what to change, or WorkflowInUse when tasks on it sit in a column
        it removes. Making it the default takes the default over, for whoever `chooses_default` (an admin), and is
        DefaultNotYours for anyone else: a workflow that is the default when this saves stays so. It keeps its owner,
        whatever `workflow` says."""
        async with self._writing:
            return await self._update(workflow, chooses_default)

    async def _update(
        self, workflow: Workflow, chooses_default: bool = False
    ) -> Workflow:
        everything = await self._repository.workflows()
        if (
            saved := next((w for w in everything if w.id == workflow.id), None)
        ) is None:
            raise WorkflowNotFound(workflow.id)
        if workflow.default and not saved.default and not chooses_default:
            raise DefaultNotYours()
        if workflow.version and workflow.version != saved.version:
            raise WorkflowChanged(
                f"{saved.name} was saved since you read it: read it again, then change it."
            )
        others = [other for other in everything if other.id != saved.id]
        # A workflow sent without a version (0) is saved over the version read now.
        workflow = dataclasses.replace(
            workflow, owner_id=saved.owner_id, version=saved.version
        )
        check_fixed_ids(saved, workflow)
        workflow = validate(workflow, others)
        workflow = await self._checked_recipes(workflow, saved)
        undefaulted = [
            dataclasses.replace(other, default=False)
            for other in others
            if other.default and workflow.default
        ]
        # No task enters a column it removes between the check and the save, nor before its listeners hear of it.
        async with self._still():
            await self._check_removed(saved, workflow)
            await self._repository.save([workflow, *undefaulted])
            self._changed()
        return workflow

    # Whose each one is

    async def give_unowned(self, owner_id: str) -> None:
        """Every workflow no one owns (Standard, and the copies seeded with it) becomes `owner_id`'s."""
        await self._give(lambda workflow: workflow.owner_id is None, owner_id)

    async def hand_over(self, workflow_id: int, owner_id: str) -> None:
        """Raises WorkflowNotFound."""
        if not await self._give(
            lambda workflow: workflow.id == workflow_id, owner_id, every=False
        ):
            raise WorkflowNotFound(workflow_id)

    async def owned_by(self, owner_id: str) -> list[Workflow]:
        return [
            workflow
            for workflow in await self._repository.workflows()
            if workflow.owner_id == owner_id
        ]

    async def owners(self) -> set[str]:
        return {
            w.owner_id
            for w in await self._repository.workflows()
            if w.owner_id is not None
        }

    async def _give(
        self, which: Callable[[Workflow], bool], owner_id: str, every: bool = True
    ) -> bool:
        """Whether there was one to give (`every` False: the workflow it names, even when it is theirs already)."""
        async with self._writing:
            chosen = [w for w in await self._repository.workflows() if which(w)]
            given = [
                dataclasses.replace(w, owner_id=owner_id)
                for w in chosen
                if w.owner_id != owner_id
            ]
            if given:
                await self._repository.save(given)
        if given:
            self._changed()
        return bool(chosen) if not every else bool(given)

    async def delete(self, workflow_id: int) -> None:
        """Refused while it is the default, a project follows it, another workflow names it for subtasks, or tasks follow
        it, archived ones included."""
        async with self._writing:
            await self._delete(workflow_id)

    async def _delete(self, workflow_id: int) -> None:
        workflow = await self.workflow(workflow_id)
        if workflow.default:
            raise WorkflowInUse(
                f"{workflow.name} is the default workflow: make another one the default first."
            )
        following = sum(
            1
            for followed in (await self._projects.workflow_ids()).values()
            if followed == workflow_id
        )
        if following:
            raise WorkflowInUse(
                f"1 project follows {workflow.name}: put it on another workflow first."
                if following == 1
                else f"{following} projects follow {workflow.name}: put them on another workflow first."
            )
        if naming := next(
            (
                w
                for w in await self._repository.workflows()
                if w.subtasks == workflow_id
            ),
            None,
        ):
            raise WorkflowInUse(
                f"{naming.name} names {workflow.name} for its subtasks: choose another subtask workflow there first."
            )
        async with self._still():  # no task goes on it between the check and the delete
            if self._tasks is not None and (
                on_it := [
                    t for t in await self._tasks.tasks() if t.workflow_id == workflow_id
                ]
            ):
                raise WorkflowInUse(
                    f"Tasks follow {workflow.name}: {_tasks(on_it)}. A task keeps the workflow it was created on, "
                    "archived or not: delete them first."
                )
            if self._schedules is not None and (
                making := [
                    s
                    for s in await self._schedules.schedules()
                    if s.workflow_id == workflow_id
                ]
            ):
                raise WorkflowInUse(
                    f"Schedules follow {workflow.name}: {_tasks(making)}. Each run makes its task on the workflow: "
                    "put them on another one, or delete them, first."
                )
            await self._repository.delete(workflow_id)
            self._changed()

    @contextlib.asynccontextmanager
    async def kept(self, workflow_id: int) -> AsyncIterator[Workflow]:
        """The workflow, which no one deletes or changes while the block runs: a project's change that puts it on
        the workflow is one write inside it, never refused after another field was stored. Raises WorkflowNotFound.
        In one process only, as every write of the catalog."""
        async with self._writing:
            yield await self.workflow(workflow_id)

    async def assign(self, project_id: int, workflow_id: int) -> None:
        """The project's new tasks follow it. Raises InvalidWorkflow for an unknown workflow,
        ProjectNotFound for an unknown project."""
        async with self._writing:
            if await self._repository.workflow(workflow_id) is None:
                raise InvalidWorkflow(
                    f"There is no workflow {workflow_id}: choose a saved one."
                )
            try:
                await self._projects.assign(project_id, workflow_id)
            except LookupError as missing:
                raise ProjectNotFound(project_id) from missing

    async def _checked_recipes(self, workflow: Workflow, saved: Workflow) -> Workflow:
        """Every agent's recipe checked; a model the same agent chose before is not checked again. A refusal names
        the agent."""
        before = {agent.id: agent.recipe for agent in saved.agents}

        async def checked(column: Column) -> Column:
            agents = []
            for agent in column.agents:
                try:
                    recipe = await self._recipes.check(
                        agent.recipe, before.get(agent.id)
                    )
                except InvalidWorkflow as invalid:
                    raise InvalidWorkflow(
                        f"{agent.label}'s recipe: {invalid}",
                        element=agent_element(agent.id),
                    ) from invalid
                agents.append(dataclasses.replace(agent, recipe=recipe))
            return dataclasses.replace(column, agents=tuple(agents))

        return dataclasses.replace(
            workflow,
            columns=tuple([await checked(column) for column in workflow.columns]),
        )

    async def _check_removed(self, saved: Workflow, workflow: Workflow) -> None:
        """A column goes only once no task on the workflow sits in it, archived ones included."""
        removed = [
            column for column in saved.columns if workflow.column(column.id) is None
        ]
        if not removed:
            return
        tasks = (
            [task for task in await self._tasks.tasks() if task.workflow_id == saved.id]
            if self._tasks
            else []
        )
        starting = (
            [s for s in await self._schedules.schedules() if s.workflow_id == saved.id]
            if self._schedules
            else []
        )
        for column in removed:
            if sitting := [task for task in tasks if task.column == column.id]:
                raise WorkflowInUse(
                    f"Tasks sit in {column.label}: {_tasks(sitting)}. Move them out before removing the column."
                )
            if starts := [
                schedule for schedule in starting if schedule.column == column.id
            ]:
                raise WorkflowInUse(
                    f"Schedules start in {column.label}: {_tasks(starts)}. Start them in another column, or delete "
                    "them, before removing the column."
                )

    @contextlib.asynccontextmanager
    async def _still(self) -> AsyncIterator[None]:
        """Schedules first, then tasks: a schedule's run holds the schedules while it creates its task."""
        async with contextlib.AsyncExitStack() as stack:
            for places in (self._schedules, self._tasks):
                if places is not None:
                    await stack.enter_async_context(places.still())
            yield

    def _changed(self) -> None:
        for listener in self._listeners:
            listener()


def _free_name(base: str, existing: list[Workflow]) -> str:
    """`base`, or `base 2`, `base 3`… : a name no workflow has."""
    taken = {workflow.name.lower() for workflow in existing}
    base = base[:MAX_NAME]
    number = 1
    name = base
    while name.lower() in taken:
        number += 1
        suffix = f" {number}"
        name = f"{base[: MAX_NAME - len(suffix)]}{suffix}"
    return name
