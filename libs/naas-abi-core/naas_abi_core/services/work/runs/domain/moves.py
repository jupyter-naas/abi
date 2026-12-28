"""What an agent may do with its task next, as its workflow's edges let it: where `task.move` takes it, the moves that
need a note first, approving, the moves only you make, splitting and landing. Briefs end with it.

Operations are named as in `operations.OPERATIONS`: the agent's tools, written like a command line with no program."""

from dataclasses import dataclass

from naas_abi_core.services.work.runs.domain.models import (
    By,
    Edge,
    Role,
    StageAgent,
    Workflow,
)

NOTE = "    task.note <your findings, as its text>"
NOTHING = "There is nothing left to move."


@dataclass(frozen=True)
class Stay:
    """Where an agent works: its task's workflow, and the column the agent works in."""

    workflow: Workflow
    column: str
    subtask: bool = False  # the task is a subtask: landing lands it on its own
    branch: bool = False  # the task has a branch of its own, which landing lands
    whole_job: bool = False  # a parent's final review: a builder sent the findings makes the changes itself
    agent_id: str | None = (
        None  # the column's agent it briefs; its first one without it
    )
    # Its project has a repository: each agent session has a clone of its own, and the others see only what is pushed.
    clone: bool = False

    @property
    def here(self) -> str:
        return self.workflow.label(self.column)

    @property
    def agent(self) -> StageAgent | None:
        agents = self.workflow.agents_in(self.column)
        return next(
            (agent for agent in agents if agent.id == self.agent_id),
            agents[0] if agents else None,
        )

    @property
    def beside(self) -> tuple[StageAgent, ...]:
        """The other agents of its column, which may work on the task at the same time."""
        agent = self.agent
        return tuple(
            other
            for other in self.workflow.agents_in(self.column)
            if agent is None or other.id != agent.id
        )

    def edges(self, by: By = By.AGENTS) -> tuple[Edge, ...]:
        return tuple(
            edge for edge in self.workflow.edges_from(self.column) if edge.by is by
        )

    def builds(self, column: str) -> bool:
        return any(
            agent.role is Role.BUILDS for agent in self.workflow.agents_in(column)
        )


def moves(edges: tuple[Edge, ...]) -> str:
    """'`task.move review` or `task.move security`'."""
    return " or ".join(f"`task.move {edge.target}`" for edge in edges)


def listed(labels: list[str]) -> str:
    """ "Review", "Review and Security", "Review, Perf and Security"."""
    return (
        labels[0] if len(labels) == 1 else f"{', '.join(labels[:-1])} and {labels[-1]}"
    )


def lower_first(text: str) -> str:
    """The text with its first letter lowered, to go on after a number: "55 waits for 41…"."""
    return text[:1].lower() + text[1:]


def _labels(stay: Stay, edges: tuple[Edge, ...]) -> str:
    return " or ".join(stay.workflow.label(edge.target) for edge in edges)


def _sending_back(stay: Stay, edge: Edge) -> str:
    """How the agent sends the task back along `edge`, as its role says it."""
    agent = stay.agent
    block = f"{NOTE}\n    task.move {edge.target}"
    to_builder = stay.builds(edge.target)
    if agent is not None and agent.role is Role.LANDS:
        return (
            "If the fix needs a commit (work left uncommitted, an ignore rule to add, a rebase that conflicts), write what "
            f"you found for the builder, then send it back:\n\n{block}"
        )
    if agent is not None and agent.helps:
        then = (
            f"The work service refuses the move without a note written since the task entered {stay.here}. "
            if edge.note
            else ""
        )
        through = stay.workflow.through(edge.target, stay.column)
        again = (
            f"It then goes through {listed([stay.workflow.label(c) for c in through])} again before it comes back to {stay.here}."
            if through
            else ""
        )
        after = f"\n\n{then}{again}".rstrip() if then or again else ""
        return (
            "When we find something that needs a code change and I agree it goes back, write the findings for the builder "
            f"(what you saw, how to reproduce it, and what should change), then send it back:\n\n{block}{after}"
        )
    what = "what the builder needs to change" if to_builder else "what needs to change"
    each = (
        ". Each send-back needs a note written since the task entered this stage; earlier notes stay on the task but don't count:"
        if edge.note
        else ":"
    )
    if stay.whole_job and to_builder:
        where = (
            "in this checkout, on this branch"
            if stay.branch and not stay.clone
            else "in its own sandbox"
        )
        return (
            "If it needs changes, add a new note with this round's findings, saying what needs to change, then send it "
            f"back: the work service starts a builder on it {where}, with your findings and the list of subtasks. That "
            f"builder makes the changes itself, on its own branch{each}\n\n{block}"
        )
    if agent is not None and agent.role is Role.REVIEWS:
        return f"If it needs changes, add a new note with this round's findings, saying {what}, then send it back{each}\n\n{block}"
    needs = (
        f" Each move back needs a note written since the task entered {stay.here}."
        if edge.note
        else ""
    )
    return f"If it has to go back to {stay.workflow.label(edge.target)}, write why with `task.note`, then send it back with `task.move {edge.target}`.{needs}"


def late_subtasks(stay: Stay) -> str:
    """What the agents of a top-level task are told of adding a subtask late: a fix to what the job already did goes to
    the builder as usual, a self-contained piece of work becomes a subtask, with the operation and what follows. Empty
    for a subtask's agents, which add siblings instead (`subtask_context`), and on a workflow with no subtask
    workflow."""
    workflow = stay.workflow
    if stay.subtask or workflow.subtasks is None or workflow.go is None:
        return ""
    agent = stay.agent
    builds = agent is not None and agent.role is Role.BUILDS
    fix = (
        "A fix to what the job already did (glue, a missed file, a test) you make yourself, on this branch."
        if builds
        else "A fix to what the job already did (glue, a missed file, a test) goes back to its builder, as usual."
    )
    review = workflow.final_review
    landing = next(
        (i for i, column in enumerate(workflow.columns) if column.lands),
        len(workflow.columns),
    )
    again = (
        [column.label for column in workflow.columns[workflow.index(review) : landing]]
        if review
        else []
    )
    final = (
        f"gives the task its final review again ({' → '.join(again)})"
        if again
        else "carries the task on"
    )
    end = (
        f"{'Commit and push' if stay.clone else 'Commit'} your work first: your session ends once the subtask is added."
        if builds
        else "Your session ends once the subtask is added."
    )
    return f"""{fix} A self-contained piece of work that can be built and reviewed on its own becomes a subtask instead:

    task.subtask, with this text:

    === <title>
    <description, in Markdown>

An optional line `after: #32, #34` under the title names the siblings it comes after (`task.family` lists them). The work service takes the task back to {workflow.label(workflow.go)}, where it waits, builds the subtask in a sandbox of its own, lands it on the task's family branch (a task that built on a branch of its own makes it that, with its first subtask), and then {final}. {end}"""


def send_backs(stay: Stay) -> str:
    """The moves back agents may make, a paragraph each."""
    return "\n\n".join(
        _sending_back(stay, edge)
        for edge in stay.edges()
        if stay.workflow.backward(edge)
    )


def pinning(stay: Stay) -> str:
    """How a reviewer pins a finding to code lines: empty for the agents that don't send work back with findings."""
    agent = stay.agent
    if (
        agent is None
        or agent.role is not Role.REVIEWS
        or not any(stay.workflow.backward(edge) for edge in stay.edges())
    ):
        return ""
    return (
        "To pin a finding to code, write it with `task.note --at <path>:<line>[-<end>]` instead (the path starts at "
        "the repository's root; quote lines the task removed in the text): the builder reads it as `path:line` with the code "
        "quoted, and it counts as this round's findings like any note."
    )


def _after_approval(stay: Stay, edge: Edge) -> str:
    """What happens once the task is where approving moved it: it lands, or waits there for you."""
    target = stay.workflow.column(edge.target)
    if target is not None and target.lands:
        return f", which lands it{' on its own' if stay.subtask else ''}"
    onward = stay.workflow.edges_from(edge.target)
    yours = tuple(e for e in onward if e.by is By.YOU and not stay.workflow.backward(e))
    if yours and not any(
        e.by is By.AGENTS and not stay.workflow.backward(e) for e in onward
    ):
        lands = any(stay.workflow.lands_in(e.target) for e in yours) and stay.branch
        return f", where I check the result before I move it to {_labels(stay, yours)} myself{', which lands its branch' if lands else ''}"
    return ""


def onward(stay: Stay, lead: str) -> str:
    """The moves on agents may make, after `lead` ("If it's good,", "Then"): `task.move`, or `task.approve` on the
    approving edge. Empty when agents can't move the task on."""
    edges = tuple(edge for edge in stay.edges() if not stay.workflow.backward(edge))
    plain = tuple(edge for edge in edges if not edge.approves)
    approving = tuple(edge for edge in edges if edge.approves)
    sentences = []
    if plain:
        noted = any(edge.note for edge in plain)
        first = "write your findings with `task.note`, then " if noted else ""
        sentences.append(f"{lead} {first}run {moves(plain)}.")
    if len(approving) == 1:
        [edge] = approving
        first = "write your findings with `task.note`, then " if edge.note else ""
        approve = f"{lead} {first}run `task.approve` and leave the task where it is: the work service moves it to "
        sentences.append(
            f"{approve}{stay.workflow.label(edge.target)}{_after_approval(stay, edge)}."
        )
    elif approving:
        sentences.append(f"{lead} approve it by moving it on: {moves(approving)}.")
    if sentences and (votes := voting(stay)):
        sentences.append(votes)
    return " ".join(sentences)


def voting(stay: Stay) -> str:
    """What an agent is told of the others beside it in its column: moving on is its vote. Empty when alone."""
    others = [agent.label for agent in stay.beside if agent.role is not Role.LANDS]
    if not others:
        return ""
    return (
        f"{listed(others)} {'works' if len(others) == 1 else 'work'} on this task beside you in {stay.here}: moving "
        f"it on is your vote, and it moves once {'it votes' if len(others) == 1 else 'every one of them votes'} for "
        "the same column, if started. After your vote, stay idle until it moves."
        + (
            " Sending it back moves it at once."
            if any(stay.workflow.backward(edge) for edge in stay.edges())
            else ""
        )
    )


def yours(stay: Stay) -> str:
    """The moves only you make from the column."""
    edges = tuple(
        edge for edge in stay.edges(By.YOU) if not stay.workflow.backward(edge)
    )
    if not edges:
        return ""
    labels = _labels(stay, edges)
    agent = stay.agent
    if agent is not None and agent.helps:
        return f"You can't approve the task or move it to {labels}: when the result is right, I move it to {labels} myself, and that is my validation."
    if agent is None and not stay.edges():
        return f"It isn't started yet: wait until I tell you to start, then I move it to {labels}."
    return f"I move it to {labels} myself."


def splitting(stay: Stay) -> str:
    """How the task is split, where its column lets it be: empty elsewhere."""
    column = stay.workflow.column(stay.column)
    if column is None or not column.split or stay.workflow.subtasks is None:
        return ""
    plain = tuple(
        edge
        for edge in stay.edges()
        if not stay.workflow.backward(edge) and not edge.approves
    )
    then = (
        f"Then run {moves(plain)}." if plain else "Then tell me: I move it on myself."
    )
    return f"""A big job can be split into subtasks: the work service builds them side by side, each in its own sandbox, and lands each one by itself once it is approved, on a branch of the whole job's own, its family branch. A subtask starts once the ones it comes after have landed. Then the whole job gets a final review, and lands on this task's branch as one, once it is approved: nothing lands there one subtask at a time. Only split work whose parts can be built and reviewed on their own. Propose the split here first: the titles, what each one does, and what comes after what. Once I agree, write this task's description for the whole job with `task.describe`, then give the plan to `task.split` as its text, one section per subtask:

    === <title>
    after: 1, 3
    <its description, in Markdown>

The `after:` line is optional: it lists the positions in the plan of the subtasks this one comes after. Each subtask's builder gets its description and the whole job's, so make each description stand on its own.

Running `task.split` again gives the job a new plan, and replaces only the subtasks that haven't started. The ones that have started stay as they are, whether they landed, are in flight, are held, were moved back to Ready by hand or had a session: `task.family` lists the subtasks and where each stands. Write only the new subtasks. In `after:`, a bare number is a position in the plan and `#<id>` is a kept subtask, like `after: 1, #283`. A new subtask waits for a kept one only when its `after:` line names it. A subtask that hasn't started can't be named with `#`: give its position in the plan. A kept subtask that came after a replaced one loses that link, and a note on the task says so. A task has at most 20 subtasks, kept and new together. {then}"""


# An agent has no tool that lands a task: a person does it, with Retry, and only an administrator may (`LandTask`).
WAY_IS_CLEAR = (
    "When the way is clear, write a note that says so with `task.note`, then stop: I land the task again "
    "with Retry, or an administrator of its workspace does when I may not land it."
)


def landing_again(stay: Stay) -> str:
    """What the agent does in the column that lands once the task can land again: empty elsewhere."""
    return WAY_IS_CLEAR if stay.workflow.lands_in(stay.column) else ""
