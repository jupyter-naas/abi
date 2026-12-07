"""The rules a workflow keeps. Each refusal says what to change."""

import dataclasses
import re
from collections.abc import Sequence

from naas_abi_core.services.work.workflows.domain.models import (
    MAX_AGENTS_PER_COLUMN,
    MAX_COLUMNS,
    WORKFLOW_ELEMENT,
    Agent,
    Column,
    InvalidWorkflow,
    Role,
    Start,
    Workflow,
    agent_element,
    column_element,
    edge_element,
)

MAX_NAME = 60
MAX_LABEL = 40
MAX_ID = 32
MAX_LIMIT = 20
SLUG = re.compile(
    r"[a-z][a-z0-9_]*"
)  # whole ids only: `fullmatch`, as `$` also matches before a final newline


def validate(workflow: Workflow, others: Sequence[Workflow]) -> Workflow:
    """The workflow as it is saved, its name and labels trimmed. `others` are every other saved workflow: names are
    unique among them, exactly one of all is the default, and subtask workflows stay fit for it. Its recipes are checked
    on their own (`RecipeCheck`). Raises InvalidWorkflow."""
    name = workflow.name.strip()
    if not 1 <= len(name) <= MAX_NAME:
        raise InvalidWorkflow(
            f"A workflow's name needs 1 to {MAX_NAME} characters.",
            element=WORKFLOW_ELEMENT,
        )
    if any(other.name.lower() == name.lower() for other in others):
        raise InvalidWorkflow(
            f"A workflow named {name} already exists: choose another name.",
            element=WORKFLOW_ELEMENT,
        )
    if not workflow.columns:
        raise InvalidWorkflow(
            "A workflow needs at least one column.", element=WORKFLOW_ELEMENT
        )
    if len(workflow.columns) > MAX_COLUMNS:
        raise InvalidWorkflow(
            f"A workflow has at most {MAX_COLUMNS} columns: remove {len(workflow.columns) - MAX_COLUMNS}.",
            element=column_element(workflow.columns[MAX_COLUMNS].id),
        )
    _limit(workflow.send_back_limit, "The send-back limit", WORKFLOW_ELEMENT)
    workflow = dataclasses.replace(
        workflow,
        name=name,
        columns=tuple(_column(column) for column in workflow.columns),
    )
    _unique_columns(workflow.columns)
    _agents(workflow)
    _edges(workflow)
    _flags(workflow)
    _subtasks(workflow, {other.id: other for other in others})
    if not workflow.default and not any(other.default for other in others):
        raise InvalidWorkflow(
            f"One workflow must be the default, the one new projects get: {name} is it. Make another one the default instead.",
            element=WORKFLOW_ELEMENT,
        )
    return workflow


def check_fixed_ids(saved: Workflow, workflow: Workflow) -> None:
    """A column's id is fixed once saved: tasks, notes and agents use it. A column that kept its label under another id
    was renamed, which is refused; removing a column and adding another is not."""
    kept = {column.id for column in workflow.columns}
    added = {
        column.label.strip().lower(): column
        for column in workflow.columns
        if saved.column(column.id) is None
    }
    for column in saved.columns:
        if column.id not in kept and (
            renamed := added.get(column.label.strip().lower())
        ):
            raise InvalidWorkflow(
                f"A column's id is fixed once saved: {column.label} keeps the id {column.id}, not {renamed.id}.",
                element=column_element(renamed.id),
            )


def _limit(value: int, what: str, element: str) -> None:
    if not 1 <= value <= MAX_LIMIT:
        raise InvalidWorkflow(f"{what} is 1 to {MAX_LIMIT}.", element=element)


def _slug(value: str, what: str, element: str) -> None:
    if len(value) > MAX_ID or not SLUG.fullmatch(value):
        raise InvalidWorkflow(
            f"{what} id {value!r} must start with a letter a-z, then use a-z, 0-9 and _, up to {MAX_ID} characters.",
            element=element,
        )


def _label(value: str, what: str, element: str) -> str:
    label = value.strip()
    if not 1 <= len(label) <= MAX_LABEL:
        raise InvalidWorkflow(
            f"{what}'s label needs 1 to {MAX_LABEL} characters.", element=element
        )
    return label


def _column(column: Column) -> Column:
    element = column_element(column.id)
    _slug(column.id, "A column's", element)
    label = _label(column.label, f"Column {column.id}", element)
    if len(column.agents) > MAX_AGENTS_PER_COLUMN:
        raise InvalidWorkflow(
            f"A column has at most {MAX_AGENTS_PER_COLUMN} agents: remove one from {label}.",
            element=agent_element(column.agents[MAX_AGENTS_PER_COLUMN].id),
        )
    _limit(column.landing_refusal_limit, f"{label}'s landing refusal limit", element)
    agents = tuple(_agent(agent) for agent in column.agents)
    return dataclasses.replace(column, label=label, agents=agents)


# Signatures that aren't an agent's: notes, summaries and files signed `you` are yours, `work` the work service's own.
RESERVED_AGENT_IDS = {
    "you": "notes, summaries and files signed you are yours",
    "work": "notes signed work are the work service's own",
}


def _agent(agent: Agent) -> Agent:
    element = agent_element(agent.id)
    _slug(agent.id, "An agent's", element)
    if (why := RESERVED_AGENT_IDS.get(agent.id)) is not None:
        raise InvalidWorkflow(
            f"An agent's id can't be {agent.id}: {why}. Give it another id.",
            element=element,
        )
    return dataclasses.replace(
        agent, label=_label(agent.label, f"Agent {agent.id}", element)
    )


def _unique_columns(columns: tuple[Column, ...]) -> None:
    ids: set[str] = set()
    labels: set[str] = set()
    for column in columns:
        if column.id in ids:
            raise InvalidWorkflow(
                f"Two columns use the id {column.id}: give one another id.",
                element=column_element(column.id),
            )
        if column.label.lower() in labels:
            raise InvalidWorkflow(
                f"Two columns are labeled {column.label}: give one another label.",
                element=column_element(column.id),
            )
        ids.add(column.id)
        labels.add(column.label.lower())


def _agents(workflow: Workflow) -> None:
    ids: set[str] = set()
    for column in workflow.columns:
        _one_of(
            column,
            Role.BUILDS,
            "build",
            ": they would edit the task's branch at once. Keep one, or make the other review.",
        )
        _one_of(column, Role.LANDS, "land", ": keep one.")
        for agent in column.agents:
            if agent.id in ids:
                raise InvalidWorkflow(
                    f"Two agents use the id {agent.id}: give one another id.",
                    element=agent_element(agent.id),
                )
            ids.add(agent.id)
            if agent.role is Role.LANDS and not column.lands:
                raise InvalidWorkflow(
                    f"{agent.label} lands tasks, so it belongs in the column that lands: move it there, or give it another role.",
                    element=agent_element(agent.id),
                )
            if agent.role is Role.LANDS and agent.start is not Start.ON_LANDING_REFUSAL:
                raise InvalidWorkflow(
                    f"{agent.label} lands tasks, so it starts when git refuses a landing.",
                    element=agent_element(agent.id),
                )
            if agent.role is not Role.LANDS and agent.start is Start.ON_LANDING_REFUSAL:
                raise InvalidWorkflow(
                    f"Only an agent that lands starts when git refuses a landing: {agent.label} starts on entry or by hand.",
                    element=agent_element(agent.id),
                )


def _one_of(column: Column, role: Role, verb: str, then: str) -> None:
    """Agents side by side in a column share the task's worktree: one may write to it."""
    agents = [agent.label for agent in column.agents if agent.role is role]
    if len(agents) > 1:
        raise InvalidWorkflow(
            f"{column.label} has {_count(len(agents))} agents that {verb}, {', '.join(agents[:-1])} and {agents[-1]}{then}",
            element=column_element(column.id),
        )


def _count(number: int) -> str:
    return {2: "two", 3: "three", 4: "four"}.get(number, str(number))


def _edges(workflow: Workflow) -> None:
    order = {column.id: index for index, column in enumerate(workflow.columns)}
    labels = {column.id: column.label for column in workflow.columns}
    pairs: set[tuple[str, str]] = set()
    for edge in workflow.edges:
        element = edge_element(edge.source, edge.target)
        for end in (edge.source, edge.target):
            if end not in order:
                raise InvalidWorkflow(
                    f"An edge joins {end}, which is not a column of {workflow.name}: remove the edge.",
                    element=element,
                )
        source, target = labels[edge.source], labels[edge.target]
        if edge.source == edge.target:
            raise InvalidWorkflow(
                f"An edge can't go from {source} to itself: remove it.",
                element=element,
            )
        if (edge.source, edge.target) in pairs:
            raise InvalidWorkflow(
                f"The edge {source} → {target} appears twice: keep one.",
                element=element,
            )
        pairs.add((edge.source, edge.target))
        if edge.approves and order[edge.target] < order[edge.source]:
            raise InvalidWorkflow(
                f"Only forward edges approve: {source} → {target} goes backward.",
                element=element,
            )
        if edge.limit is not None:
            _limit(edge.limit, f"The limit of {source} → {target}", element)


def _flags(workflow: Workflow) -> None:
    _incoming(workflow)
    landing = [column for column in workflow.columns if column.lands]
    if len(landing) > 1:
        raise InvalidWorkflow(
            f"Only one column lands tasks: {' and '.join(column.label for column in landing)} both do."
            if len(landing) == 2
            else f"Only one column lands tasks: {', '.join(column.label for column in landing)} all do.",
            element=column_element(landing[1].id),
        )
    if not any(column.final for column in workflow.columns):
        raise InvalidWorkflow(
            "Mark at least one column final, so tasks there can be archived.",
            element=column_element(workflow.columns[-1].id),
        )
    _pull_request(workflow)
    for value, what in (
        (workflow.go, "go"),
        (workflow.final_review, "final review"),
        (workflow.start, "start"),
    ):
        if value is not None and workflow.column(value) is None:
            raise InvalidWorkflow(
                f"The {what} column {value} is not a column of {workflow.name}: choose one of its columns.",
                element=WORKFLOW_ELEMENT,
            )
    for column in workflow.columns:
        if not column.split:
            continue
        if workflow.subtasks is None:
            raise InvalidWorkflow(
                f"{column.label} splits tasks: choose the workflow its subtasks follow.",
                element=WORKFLOW_ELEMENT,
            )
        if workflow.go is None:
            raise InvalidWorkflow(
                f"{column.label} splits tasks: choose the go column, where entering releases the subtasks.",
                element=WORKFLOW_ELEMENT,
            )
        if workflow.final_review is None:
            raise InvalidWorkflow(
                f"{column.label} splits tasks: choose the final review column, where a parent goes once its subtasks landed.",
                element=WORKFLOW_ELEMENT,
            )


def _pull_request(workflow: Workflow) -> None:
    """One column at most opens the pull request, and a column after it lands the task."""
    opening = [column for column in workflow.columns if column.pull_request]
    if len(opening) > 1:
        raise InvalidWorkflow(
            f"Only one column opens a pull request: {' and '.join(column.label for column in opening)} both do."
            if len(opening) == 2
            else f"Only one column opens a pull request: {', '.join(column.label for column in opening)} all do.",
            element=column_element(opening[1].id),
        )
    if not opening:
        return
    column = opening[0]
    columns = list(workflow.columns)
    landing = next((later for later in columns if later.lands), None)
    if landing is None:
        raise InvalidWorkflow(
            f"{column.label} opens a pull request, so a column after it must land the task: none lands.",
            element=column_element(column.id),
        )
    if columns.index(landing) <= columns.index(column):
        raise InvalidWorkflow(
            f"{column.label} opens a pull request, so it comes before {landing.label}, the column that lands: move it left of {landing.label}.",
            element=column_element(column.id),
        )


# What the Incoming column can't also be, in the words of its refusal.
_NOT_INCOMING = (
    ("lands", "land tasks"),
    ("final", "be final"),
    ("pull_request", "open a pull request"),
    ("split", "split tasks"),
)


def _incoming(workflow: Workflow) -> None:
    """One column at most is Incoming, the first, where tasks from sources wait for you: no agent starts there and
    nothing happens on entry. Subtasks never come from sources: a workflow with a start column is a subtask workflow."""
    incoming = [column for column in workflow.columns if column.incoming]
    if len(incoming) > 1:
        raise InvalidWorkflow(
            f"Only one column can be the Incoming column: {' and '.join(column.label for column in incoming)} both are."
            if len(incoming) == 2
            else f"Only one column can be the Incoming column: {', '.join(column.label for column in incoming)} all are.",
            element=column_element(incoming[1].id),
        )
    if not incoming:
        return
    column = incoming[0]
    element = column_element(column.id)
    if column is not workflow.columns[0]:
        raise InvalidWorkflow(
            f"{column.label} is the Incoming column, so it comes first: move it left of {workflow.columns[0].label}.",
            element=element,
        )
    if column.agents:
        raise InvalidWorkflow(
            f"{column.label} is the Incoming column, where no agent starts: remove its agents.",
            element=element,
        )
    for flag, what in _NOT_INCOMING:
        if getattr(column, flag):
            raise InvalidWorkflow(
                f"{column.label} is the Incoming column, where tasks wait for you: it can't {what}.",
                element=element,
            )
    if workflow.start is not None:
        raise InvalidWorkflow(
            f"{workflow.name} has a start column, as a subtask workflow does, and subtasks never come from sources: "
            f"{column.label} can't be the Incoming column.",
            element=element,
        )


def _subtasks(workflow: Workflow, others: dict[int, Workflow]) -> None:
    if workflow.subtasks is not None:
        if workflow.subtasks == workflow.id:
            raise InvalidWorkflow(
                f"{workflow.name} can't be its own subtask workflow: choose another one.",
                element=WORKFLOW_ELEMENT,
            )
        if (named := others.get(workflow.subtasks)) is None:
            raise InvalidWorkflow(
                f"There is no workflow {workflow.subtasks} for subtasks: choose a saved one.",
                element=WORKFLOW_ELEMENT,
            )
        _fit_for_subtasks(named)
    if any(other.subtasks == workflow.id for other in others.values()):
        _fit_for_subtasks(workflow)


def _fit_for_subtasks(workflow: Workflow) -> None:
    what = f"{workflow.name} is a subtask workflow: it"
    if (incoming := workflow.incoming) is not None:
        raise InvalidWorkflow(
            f"{workflow.name} is a subtask workflow, and subtasks never come from sources: {incoming.label} can't be the Incoming column."
        )
    if opening := next(
        (column for column in workflow.columns if column.pull_request), None
    ):
        raise InvalidWorkflow(
            f"{workflow.name} is a subtask workflow, and subtasks land on their family branch with no pull request: "
            f"{opening.label} can't open one."
        )
    if not any(column.lands for column in workflow.columns):
        raise InvalidWorkflow(
            f"{what} needs a column that lands, so its subtasks land."
        )
    if workflow.start is None:
        raise InvalidWorkflow(
            f"{what} needs a start column, where released subtasks go."
        )
    if workflow.start == workflow.columns[0].id:
        first = workflow.columns[0].label
        raise InvalidWorkflow(
            f"{workflow.name} is a subtask workflow: its start column must come after {first}, where subtasks wait to be released."
        )
    if workflow.subtasks is not None:
        raise InvalidWorkflow(f"{what} can't name a subtask workflow of its own.")
