"""The workflows the work service seeds once in each workspace: Standard, and Standard subtasks. Seed data can also
ask for copies of Standard without the Review, Security or QA agent, for the projects that turned them off."""

import dataclasses
import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from naas_abi_core.services.work.workflows.domain.models import (
    Agent,
    By,
    Column,
    Edge,
    Recipe,
    Role,
    SeedData,
    Start,
    Workflow,
)

STANDARD = "Standard"
STANDARD_SUBTASKS = "Standard subtasks"
INCOMING = "incoming"
INCOMING_LABEL = "Incoming"
# The agent Standard's agents start: Claude Code. A recipe names it by the agent provider's id until the seed is given
# the profile the engine maps it to (`SeedData.agent`).
CLAUDE = "claude"
# The `agent_session` profile of Claude Code (its built-in profile), and the map the engine starts from: a recipe that
# names the provider `claude` (Standard, as seeded before recipes named profiles) runs on that profile.
CLAUDE_CODE = "claude-code"
DEFAULT_PROFILES: dict[str, str] = {CLAUDE: CLAUDE_CODE}


def default_recipes(agent: str = CLAUDE) -> dict[str, Recipe]:
    """What Standard's agents start with, for a column without a global recipe saved before workflows: `agent`, the
    agent profile they name."""
    return {
        "scoping": Recipe(agent),
        "in_progress": Recipe(agent),
        "review": Recipe(agent, None, "high", "Use the code-review skill."),
        "security": Recipe(agent, None, "high", "Use the security-review skill."),
        "qa": Recipe(agent),
        "done": Recipe(agent),
    }


DEFAULT_RECIPES = default_recipes()
# The columns a project could run without an agent before workflows, in column order: those projects go on copies.
CAN_TURN_OFF = ("review", "security", "qa")
_LABELS = {"review": "Review", "security": "Security", "qa": "QA"}


def _columns(recipes: Mapping[str, Recipe], profile: str) -> tuple[Column, ...]:
    recipes = {**default_recipes(profile), **recipes}

    def agent(
        column: str,
        agent_id: str,
        label: str,
        role: Role,
        start: Start = Start.ON_ENTRY,
    ) -> tuple[Agent, ...]:
        return (Agent(agent_id, label, role, start, recipes[column]),)

    return (
        Column(INCOMING, INCOMING_LABEL, incoming=True),
        Column(
            "scoping",
            "Scoping",
            agent("scoping", "scoping", "Scoping", Role.PLANS),
            split=True,
        ),
        Column("ready", "Ready"),
        Column(
            "in_progress",
            "In progress",
            agent("in_progress", "build", "Build", Role.BUILDS),
        ),
        Column("review", "Review", agent("review", "review", "Review", Role.REVIEWS)),
        Column(
            "security",
            "Security",
            agent("security", "security", "Security", Role.REVIEWS),
        ),
        Column(
            "qa",
            "QA",
            agent("qa", "qa", "QA helper", Role.HELPS, Start.ON_ENTRY),
            pull_request=True,
        ),
        Column(
            "done",
            "Done",
            agent("done", "landing", "Landing", Role.LANDS, Start.ON_LANDING_REFUSAL),
            lands=True,
            final=True,
        ),
    )


def standard(
    workflow_id: int,
    subtasks_id: int,
    recipes: Mapping[str, Recipe],
    send_back_limit: int,
    agent: str = CLAUDE,
) -> Workflow:
    """Incoming → Scoping → Ready → In progress → Review → Security → QA → Done, the default. Tasks start in Scoping
    unless they come from a source. `agent`: the profile the recipes name where `recipes` gives none."""
    return Workflow(
        workflow_id,
        STANDARD,
        _columns(recipes, agent),
        (
            Edge(INCOMING, "scoping", By.YOU),
            Edge("scoping", "ready"),
            Edge("ready", "in_progress", By.YOU),
            Edge("in_progress", "review"),
            Edge("review", "security"),
            Edge("review", "in_progress", note=True),
            Edge("security", "qa", approves=True),
            Edge("security", "in_progress", note=True),
            Edge("qa", "in_progress", note=True),
            Edge("qa", "done", By.YOU),
            Edge("done", "in_progress"),
        ),
        send_back_limit=send_back_limit,
        subtasks=subtasks_id,
        go="in_progress",
        final_review="review",
        default=True,
    )


def standard_subtasks(
    workflow_id: int,
    recipes: Mapping[str, Recipe],
    send_back_limit: int,
    agent: str = CLAUDE,
) -> Workflow:
    """Ready → In progress → Review → Security → Done: Security's approval lands a subtask."""
    return Workflow(
        workflow_id,
        STANDARD_SUBTASKS,
        tuple(
            column
            for column in _columns(recipes, agent)
            if column.id not in (INCOMING, "scoping", "qa")
        ),
        (
            Edge("ready", "in_progress", By.YOU),
            Edge("in_progress", "review"),
            Edge("review", "security"),
            Edge("review", "in_progress", note=True),
            Edge("security", "done", approves=True),
            Edge("security", "in_progress", note=True),
            Edge("done", "in_progress"),
        ),
        send_back_limit=send_back_limit,
        start="in_progress",
    )


def without_agents(
    workflow: Workflow,
    off: frozenset[str],
    workflow_id: int,
    name: str,
    subtasks: int | None,
) -> Workflow:
    """A copy whose `off` columns have no agent: tasks wait there for you, as with an agent turned off."""
    columns = tuple(
        dataclasses.replace(column, agents=()) if column.id in off else column
        for column in workflow.columns
    )
    return dataclasses.replace(
        workflow,
        id=workflow_id,
        name=name,
        columns=columns,
        subtasks=subtasks,
        default=False,
    )


def without_columns(
    workflow: Workflow, off: frozenset[str], workflow_id: int, name: str
) -> Workflow:
    """A copy without the `off` columns. An edge into one goes on to the next column kept, as the conductor skipped a
    column turned off; edges out of one go. Edges already there win over the ones moved."""
    kept = [column for column in workflow.columns if column.id not in off]
    order = [column.id for column in workflow.columns]

    def onward(column_id: str) -> str | None:
        return next(
            (later for later in order[order.index(column_id) :] if later not in off),
            None,
        )

    existing = {
        (edge.source, edge.target)
        for edge in workflow.edges
        if edge.source not in off and edge.target not in off
    }
    edges: list[Edge] = []
    seen: set[tuple[str, str]] = set()
    for edge in workflow.edges:
        if (
            edge.source in off
            or (target := onward(edge.target)) is None
            or target == edge.source
        ):
            continue
        pair = (edge.source, target)
        if pair in seen or (target != edge.target and pair in existing):
            continue
        seen.add(pair)
        edges.append(dataclasses.replace(edge, target=target))
    go, final_review, start = (
        onward(value) if value else None
        for value in (workflow.go, workflow.final_review, workflow.start)
    )
    return dataclasses.replace(
        workflow,
        id=workflow_id,
        name=name,
        columns=tuple(kept),
        edges=tuple(edges),
        go=go,
        final_review=final_review,
        start=start,
        default=False,
    )


def _named(base: str, off: tuple[str, ...]) -> str:
    """ "Standard, no Security agent", "Standard, no Review, Security or QA agent"."""
    labels = [_LABELS[column] for column in off]
    listed = (
        labels[0] if len(labels) == 1 else f"{', '.join(labels[:-1])} or {labels[-1]}"
    )
    return f"{base}, no {listed} agent"


def _in_order(columns: frozenset[str]) -> tuple[str, ...]:
    return tuple(column for column in CAN_TURN_OFF if column in columns)


def seed_plan(data: SeedData, first_id: int) -> tuple[list[Workflow], dict[int, int]]:
    """The workflows to seed, numbered from `first_id`, and the copy each project that turned agents off goes on. Every
    other project goes on Standard, the default. Copies dropping the same subtask columns share a subtask workflow."""
    ids = itertools.count(first_id)
    top_id, subtasks_id = next(ids), next(ids)
    top = standard(top_id, subtasks_id, data.recipes, data.send_back_limit, data.agent)
    subtasks = standard_subtasks(
        subtasks_id, data.recipes, data.send_back_limit, data.agent
    )
    workflows = [top, subtasks]
    subtask_copies: dict[tuple[str, ...], int] = {(): subtasks_id}
    copies: dict[tuple[str, ...], int] = {}
    offs = {
        project_id: _in_order(columns)
        for project_id, columns in data.turned_off.items()
    }
    for off in sorted(
        {off for off in offs.values() if off},
        key=lambda off: (len(off), [CAN_TURN_OFF.index(c) for c in off]),
    ):
        dropped = tuple(column for column in off if subtasks.column(column) is not None)
        copies[off] = next(ids)
        new_subtasks = None
        if dropped not in subtask_copies:
            subtask_copies[dropped] = next(ids)
            new_subtasks = without_columns(
                subtasks,
                frozenset(dropped),
                subtask_copies[dropped],
                _named(STANDARD_SUBTASKS, dropped),
            )
        workflows.append(
            without_agents(
                top,
                frozenset(off),
                copies[off],
                _named(STANDARD, off),
                subtask_copies[dropped],
            )
        )
        if new_subtasks:
            workflows.append(new_subtasks)
    return workflows, {
        project_id: copies[off] for project_id, off in offs.items() if off
    }


def _offs() -> list[tuple[str, ...]]:
    """Every set of columns a project could turn the agent off in, in column order."""
    return [
        off
        for n in range(1, len(CAN_TURN_OFF) + 1)
        for off in itertools.combinations(CAN_TURN_OFF, n)
    ]


@dataclass(frozen=True)
class Family:
    """The workflows seeded from Standard: Standard, the copies for projects that turned agents off (by those columns),
    and the subtask workflows they name."""

    standard: Workflow
    tops: dict[tuple[str, ...], Workflow]  # () is Standard
    members: tuple[Workflow, ...]

    @property
    def subtasks(self) -> Workflow | None:
        return next((w for w in self.members if w.id == self.standard.subtasks), None)

    def subtask_copy(self, dropped: tuple[str, ...]) -> Workflow | None:
        """Standard subtasks, or its copy without the `dropped` columns."""
        name = _named(STANDARD_SUBTASKS, dropped) if dropped else None
        return (
            self.subtasks
            if not dropped
            else next((w for w in self.members if w.name == name), None)
        )


def family_of(workflows: Sequence[Workflow]) -> Family | None:
    """Standard's family among `workflows`, found by the names seeding gave them (Standard by its name, or the default
    once it is renamed); None before seeding."""
    by_name = {workflow.name: workflow for workflow in workflows}
    standard_ = by_name.get(STANDARD) or next((w for w in workflows if w.default), None)
    if standard_ is None:
        return None
    tops = {(): standard_} | {
        off: by_name[_named(STANDARD, off)]
        for off in _offs()
        if _named(STANDARD, off) in by_name
    }
    by_id = {workflow.id: workflow for workflow in workflows}
    members = {workflow.id: workflow for workflow in tops.values()}
    for top in tops.values():
        if top.subtasks in by_id:
            members[top.subtasks] = by_id[top.subtasks]
    for off in _offs():
        if (copy := by_name.get(_named(STANDARD_SUBTASKS, off))) is not None:
            members[copy.id] = copy
    return Family(standard_, tops, tuple(members.values()))
