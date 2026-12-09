from dataclasses import replace

import pytest

from naas_abi_core.services.work.workflows.domain.models import (
    Agent,
    By,
    Column,
    Edge,
    InvalidWorkflow,
    Recipe,
    Role,
    Start,
    Workflow,
)
from naas_abi_core.services.work.workflows.domain.validation import (
    check_fixed_ids,
    validate,
)

BUILD = Agent("build", "Build", Role.BUILDS)
REVIEW = Agent(
    "review",
    "Review",
    Role.REVIEWS,
    recipe=Recipe("claude", None, "high", "Use the code-review skill."),
)
LANDING = Agent("landing", "Landing", Role.LANDS, Start.ON_LANDING_REFUSAL)
LEAN = Workflow(
    1,
    "Lean",
    (
        Column("todo", "To do", split=True),
        Column("doing", "Doing", (BUILD,)),
        Column("review", "Review", (REVIEW,)),
        Column("done", "Done", (LANDING,), lands=True, final=True),
    ),
    (
        Edge("todo", "doing", By.YOU),
        Edge("doing", "review"),
        Edge("review", "done", approves=True),
        Edge("review", "doing", note=True, limit=3),
        Edge("done", "doing"),
    ),
    subtasks=2,
    go="doing",
    final_review="review",
    default=True,
)
LEAN_SUBTASKS = Workflow(
    2,
    "Lean subtasks",
    (
        Column("todo", "To do"),
        Column("doing", "Doing", (BUILD,)),
        Column("done", "Done", (LANDING,), lands=True, final=True),
    ),
    (Edge("doing", "done", approves=True),),
    start="doing",
)


def columns(workflow: Workflow, *changed: Column) -> Workflow:
    by_id = {column.id: column for column in changed}
    return replace(
        workflow,
        columns=tuple(by_id.get(column.id, column) for column in workflow.columns),
    )


def refused(workflow: Workflow, others: tuple[Workflow, ...] = (LEAN_SUBTASKS,)) -> str:
    with pytest.raises(InvalidWorkflow) as refusal:
        validate(workflow, others)
    return str(refusal.value)


def test_a_valid_workflow_comes_back_with_its_names_and_labels_trimmed():
    untidy = replace(
        columns(LEAN, Column("todo", " To do ", split=True)), name=" Lean "
    )

    assert validate(untidy, (LEAN_SUBTASKS,)) == LEAN
    assert validate(LEAN_SUBTASKS, (LEAN,)) == LEAN_SUBTASKS


# Workflow


def test_names_have_one_to_sixty_characters_and_are_unique_ignoring_case():
    assert "1 to 60 characters" in refused(replace(LEAN, name="  "))
    assert "1 to 60 characters" in refused(replace(LEAN, name="x" * 61))
    assert "A workflow named lean subtasks already exists" in refused(
        replace(LEAN, name="lean subtasks")
    )


def test_workflows_have_one_to_fifteen_columns():
    assert "at least one column" in refused(
        replace(LEAN, columns=(), edges=(), go=None, final_review=None)
    )
    many = tuple(Column(f"c{index}", f"C{index}", final=True) for index in range(16))
    assert "at most 15 columns" in refused(Workflow(1, "Wide", many, default=True))


def test_the_send_back_limit_is_one_to_twenty():
    assert "send-back limit" in refused(replace(LEAN, send_back_limit=0))
    assert "send-back limit" in refused(replace(LEAN, send_back_limit=21))
    assert (
        validate(replace(LEAN, send_back_limit=20), (LEAN_SUBTASKS,)).send_back_limit
        == 20
    )


# Columns


@pytest.mark.parametrize(
    "column_id",
    ["", "Todo", "1st", "to-do", "to do", "x" * 33, "todo\n", "todo\r", " todo"],
)
def test_column_ids_are_short_lowercase_slugs(column_id):
    message = refused(
        replace(
            LEAN,
            columns=(Column(column_id, "To do", split=True), *LEAN.columns[1:]),
            edges=LEAN.edges[1:],
        )
    )
    assert "a-z" in message


def test_column_ids_and_labels_are_unique():
    twice = replace(
        LEAN, columns=(*LEAN.columns, Column("done", "Shipped", final=True))
    )
    assert "Two columns use the id done" in refused(twice)
    same_label = replace(
        LEAN, columns=(*LEAN.columns, Column("shipped", "done", final=True))
    )
    assert "Two columns are labeled done" in refused(same_label)


def test_column_labels_have_one_to_forty_characters():
    assert "1 to 40 characters" in refused(
        columns(LEAN, Column("doing", " ", (BUILD,)))
    )
    assert "1 to 40 characters" in refused(
        columns(LEAN, Column("doing", "x" * 41, (BUILD,)))
    )


def test_the_landing_refusal_limit_is_one_to_twenty():
    assert "landing refusal limit" in refused(
        columns(
            LEAN,
            Column(
                "done",
                "Done",
                (LANDING,),
                lands=True,
                final=True,
                landing_refusal_limit=0,
            ),
        )
    )
    assert "landing refusal limit" in refused(
        columns(
            LEAN,
            Column(
                "done",
                "Done",
                (LANDING,),
                lands=True,
                final=True,
                landing_refusal_limit=21,
            ),
        )
    )


def test_ids_are_fixed_once_saved_a_relabeled_id_is_refused():
    renamed = replace(
        LEAN,
        columns=(
            LEAN.columns[0],
            Column("building", "Doing", (BUILD,)),
            *LEAN.columns[2:],
        ),
        edges=tuple(
            replace(
                e,
                source="building" if e.source == "doing" else e.source,
                target="building" if e.target == "doing" else e.target,
            )
            for e in LEAN.edges
        ),
        go="building",
    )
    with pytest.raises(InvalidWorkflow, match="Doing keeps the id doing"):
        check_fixed_ids(LEAN, renamed)
    # Removing a column and adding another is no renaming.
    check_fixed_ids(
        LEAN,
        replace(
            renamed,
            columns=(
                LEAN.columns[0],
                Column("building", "Building", (BUILD,)),
                *LEAN.columns[2:],
            ),
        ),
    )


# Agents


def test_a_column_holds_up_to_four_agents():
    lint, docs, perf, more = (
        Agent(id, id.title(), Role.REVIEWS) for id in ("lint", "docs", "perf", "more")
    )
    four = validate(
        columns(LEAN, Column("review", "Review", (REVIEW, lint, docs, perf))),
        [LEAN_SUBTASKS],
    )

    assert [agent.id for agent in four.column("review").agents] == [
        "review",
        "lint",
        "docs",
        "perf",
    ]
    assert refused(
        columns(LEAN, Column("review", "Review", (REVIEW, lint, docs, perf, more)))
    ) == ("A column has at most 4 agents: remove one from Review.")


def test_a_column_holds_one_agent_that_builds_and_one_that_lands_at_most():
    twin = Agent("twin", "Twin", Role.BUILDS)
    assert refused(columns(LEAN, Column("doing", "Doing", (BUILD, twin)))) == (
        "Doing has two agents that build, Build and Twin: they would edit the task's branch at once. Keep one, or make "
        "the other review."
    )
    lander = Agent("lander", "Lander", Role.LANDS, Start.ON_LANDING_REFUSAL)
    assert refused(
        columns(LEAN, Column("done", "Done", (LANDING, lander), lands=True, final=True))
    ) == ("Done has two agents that land, Landing and Lander: keep one.")


def test_agent_ids_are_slugs_unique_in_the_workflow():
    assert "Two agents use the id build" in refused(
        columns(LEAN, Column("review", "Review", (replace(REVIEW, id="build"),)))
    )
    assert "a-z" in refused(
        columns(LEAN, Column("review", "Review", (replace(REVIEW, id="Code review"),)))
    )
    assert "a-z" in refused(
        columns(LEAN, Column("review", "Review", (replace(REVIEW, id="review\n"),)))
    )


def test_an_agent_never_takes_an_id_that_signs_for_me_or_for_the_work_service():
    """An agent `you` would sign its notes and files as mine, and replace my files."""
    assert refused(
        columns(LEAN, Column("review", "Review", (replace(REVIEW, id="you"),)))
    ) == (
        "An agent's id can't be you: notes, summaries and files signed you are yours. Give it another id."
    )
    assert "An agent's id can't be work" in refused(
        columns(LEAN, Column("review", "Review", (replace(REVIEW, id="work"),)))
    )


def test_agent_labels_have_one_to_forty_characters():
    assert "1 to 40 characters" in refused(
        columns(LEAN, Column("review", "Review", (replace(REVIEW, label=""),)))
    )


def test_lands_agents_only_in_the_column_that_lands_and_starting_on_a_landing_refusal():
    assert "belongs in the column that lands" in refused(
        columns(
            LEAN,
            Column("review", "Review", (LANDING,)),
            Column("done", "Done", lands=True, final=True),
        )
    )
    assert "starts when git refuses a landing" in refused(
        columns(
            LEAN,
            Column(
                "done",
                "Done",
                (replace(LANDING, start=Start.ON_ENTRY),),
                lands=True,
                final=True,
            ),
        )
    )


def test_a_helper_starts_on_entry_or_by_hand_in_any_column_and_never_on_a_landing_refusal():
    helper = Agent("qa", "QA helper", Role.HELPS)

    for start in (Start.ON_ENTRY, Start.BY_HAND):
        validate(
            columns(
                LEAN, Column("review", "Review", (REVIEW, replace(helper, start=start)))
            ),
            (LEAN_SUBTASKS,),
        )
    message = refused(
        columns(
            LEAN,
            Column(
                "review", "Review", (replace(helper, start=Start.ON_LANDING_REFUSAL),)
            ),
        )
    )
    assert (
        "Only an agent that lands starts when git refuses a landing: QA helper starts on entry or by hand."
        in message
    )


def test_only_lands_agents_start_on_a_landing_refusal():
    message = refused(
        columns(
            LEAN,
            Column(
                "review", "Review", (replace(REVIEW, start=Start.ON_LANDING_REFUSAL),)
            ),
        )
    )
    assert "Only an agent that lands starts when git refuses a landing" in message


# Edges


def test_edges_join_two_columns_of_the_workflow():
    assert "qa, which is not a column" in refused(
        replace(LEAN, edges=(*LEAN.edges, Edge("review", "qa")))
    )
    assert "qa, which is not a column" in refused(
        replace(LEAN, edges=(*LEAN.edges, Edge("qa", "review")))
    )


def test_no_edge_to_its_own_column():
    assert "can't go from Review to itself" in refused(
        replace(LEAN, edges=(*LEAN.edges, Edge("review", "review")))
    )


def test_each_pair_of_columns_has_one_edge():
    assert "Review → Done appears twice" in refused(
        replace(LEAN, edges=(*LEAN.edges, Edge("review", "done", By.YOU)))
    )


def test_only_forward_edges_approve():
    assert "Only forward edges approve" in refused(
        replace(
            LEAN,
            edges=(
                *LEAN.edges[:3],
                Edge("review", "doing", approves=True),
                LEAN.edges[4],
            ),
        )
    )


def test_edge_limits_are_one_to_twenty():
    assert "1 to 20" in refused(
        replace(
            LEAN,
            edges=(*LEAN.edges[:3], Edge("review", "doing", limit=0), LEAN.edges[4]),
        )
    )
    assert "1 to 20" in refused(
        replace(
            LEAN,
            edges=(*LEAN.edges[:3], Edge("review", "doing", limit=21), LEAN.edges[4]),
        )
    )


# Column flags


def test_at_most_one_column_lands():
    assert "Only one column lands tasks: Review and Done both do" in refused(
        columns(LEAN, Column("review", "Review", (REVIEW,), lands=True))
    )


def test_at_most_one_column_opens_a_pull_request():
    columns = tuple(
        replace(c, pull_request=c.id in ("doing", "review")) for c in LEAN.columns
    )

    with pytest.raises(
        InvalidWorkflow,
        match="Only one column opens a pull request: Doing and Review both do.",
    ):
        validate(replace(LEAN, columns=columns), [LEAN_SUBTASKS])


def test_the_column_opening_a_pull_request_comes_before_the_column_that_lands():
    review_opens = replace(
        LEAN,
        columns=tuple(replace(c, pull_request=c.id == "review") for c in LEAN.columns),
    )
    assert validate(review_opens, [LEAN_SUBTASKS]).column("review").pull_request is True

    landing_opens = replace(
        LEAN,
        columns=tuple(replace(c, pull_request=c.id == "done") for c in LEAN.columns),
    )
    with pytest.raises(
        InvalidWorkflow,
        match="Done opens a pull request, so it comes before Done, the column that lands",
    ):
        validate(landing_opens, [LEAN_SUBTASKS])

    no_landing = replace(
        LEAN,
        columns=tuple(
            replace(
                c,
                lands=False,
                agents=() if c.id == "done" else c.agents,
                pull_request=c.id == "review",
            )
            for c in LEAN.columns
        ),
    )
    with pytest.raises(
        InvalidWorkflow,
        match="Review opens a pull request, so a column after it must land the task: none lands.",
    ):
        validate(no_landing, [LEAN_SUBTASKS])


def test_a_subtask_workflow_opens_no_pull_request():
    subtasks = replace(
        LEAN_SUBTASKS,
        columns=tuple(
            replace(c, pull_request=c.id == "doing") for c in LEAN_SUBTASKS.columns
        ),
    )

    with pytest.raises(
        InvalidWorkflow,
        match="Lean subtasks is a subtask workflow, and subtasks land on their family branch with no pull request: Doing can't open one.",
    ):
        validate(LEAN, [subtasks])
    with pytest.raises(InvalidWorkflow, match="subtask workflow, and subtasks land"):
        validate(subtasks, [LEAN])


def test_at_least_one_column_is_final():
    assert "Mark at least one column final" in refused(
        columns(LEAN, Column("done", "Done", (LANDING,), lands=True))
    )


def test_the_go_final_review_and_start_name_columns_of_the_workflow():
    assert "go column" in refused(replace(LEAN, go="qa"))
    assert "final review column" in refused(replace(LEAN, final_review="qa"))
    assert "start column" in refused(replace(LEAN, start="qa"))


# Incoming

INCOMING = Column("incoming", "Incoming", incoming=True)


def with_incoming(
    workflow: Workflow, column: Column = INCOMING, at: int = 0
) -> Workflow:
    placed = (*workflow.columns[:at], column, *workflow.columns[at:])
    return replace(
        workflow,
        columns=placed,
        edges=(Edge(column.id, workflow.columns[0].id, By.YOU), *workflow.edges),
    )


def test_an_incoming_column_first_with_no_agents_or_flags_is_kept():
    workflow = with_incoming(LEAN)

    assert validate(workflow, (LEAN_SUBTASKS,)).incoming == INCOMING
    assert LEAN.incoming is None


def test_at_most_one_column_is_incoming():
    two = columns(
        with_incoming(LEAN), Column("todo", "To do", split=True, incoming=True)
    )
    assert (
        refused(two)
        == "Only one column can be the Incoming column: Incoming and To do both are."
    )
    three = columns(two, Column("doing", "Doing", (BUILD,), incoming=True))
    assert (
        refused(three)
        == "Only one column can be the Incoming column: Incoming, To do, Doing all are."
    )


def test_the_incoming_column_is_the_first():
    assert (
        refused(with_incoming(LEAN, at=1))
        == "Incoming is the Incoming column, so it comes first: move it left of To do."
    )


def test_no_agent_starts_in_the_incoming_column():
    staffed = with_incoming(
        LEAN, replace(INCOMING, agents=(Agent("triage", "Triage", Role.PLANS),))
    )
    assert (
        refused(staffed)
        == "Incoming is the Incoming column, where no agent starts: remove its agents."
    )


def test_the_incoming_column_lands_nothing_is_not_final_opens_no_pull_request_and_splits_nothing():
    for flag, what in (
        ("lands", "land tasks"),
        ("final", "be final"),
        ("pull_request", "open a pull request"),
        ("split", "split tasks"),
    ):
        flagged = with_incoming(LEAN, replace(INCOMING, **{flag: True}))
        assert (
            refused(flagged)
            == f"Incoming is the Incoming column, where tasks wait for you: it can't {what}."
        ), flag


def test_a_subtask_workflow_has_no_incoming_column():
    named = with_incoming(LEAN_SUBTASKS)
    expected = "Lean subtasks has a start column, as a subtask workflow does, and subtasks never come from sources: Incoming can't be the Incoming column."
    assert refused(named, (LEAN,)) == expected
    # Named for subtasks without a start yet, it is a subtask workflow all the same.
    unstarted = replace(named, start=None)
    expected = "Lean subtasks is a subtask workflow, and subtasks never come from sources: Incoming can't be the Incoming column."
    assert refused(LEAN, (unstarted,)) == expected
    assert refused(unstarted, (LEAN,)) == expected


# Splitting


def test_splitting_needs_a_subtask_workflow_a_go_and_a_final_review():
    assert "To do splits tasks: choose the workflow its subtasks follow" in refused(
        replace(LEAN, subtasks=None)
    )
    assert "To do splits tasks: choose the go column" in refused(replace(LEAN, go=None))
    assert "To do splits tasks: choose the final review column" in refused(
        replace(LEAN, final_review=None)
    )


def test_the_subtask_workflow_is_another_saved_workflow():
    assert "There is no workflow 9" in refused(replace(LEAN, subtasks=9))
    assert "can't be its own subtask workflow" in refused(replace(LEAN, subtasks=1))


# Subtask workflows


def test_a_subtask_workflow_needs_a_column_that_lands_and_a_start_column():
    no_landing = replace(
        LEAN_SUBTASKS,
        columns=(*LEAN_SUBTASKS.columns[:2], Column("done", "Done", final=True)),
    )
    assert (
        "Lean subtasks is a subtask workflow: it needs a column that lands"
        in refused(LEAN, (no_landing,))
    )
    assert "Lean subtasks is a subtask workflow: it needs a start column" in refused(
        LEAN, (replace(LEAN_SUBTASKS, start=None),)
    )


def test_a_subtask_workflow_s_start_column_comes_after_its_first_column():
    waiting_in_start = replace(LEAN_SUBTASKS, start="todo")
    expected = "Lean subtasks is a subtask workflow: its start column must come after To do, where subtasks wait to be released."
    assert refused(LEAN, (waiting_in_start,)) == expected
    assert refused(waiting_in_start, (LEAN,)) == expected


def test_a_subtask_workflow_names_no_subtask_workflow_of_its_own():
    other = Workflow(3, "Other", (Column("done", "Done", final=True),))
    nested = replace(LEAN_SUBTASKS, subtasks=3)
    assert (
        "Lean subtasks is a subtask workflow: it can't name a subtask workflow of its own"
        in refused(LEAN, (nested, other))
    )


def test_saving_a_subtask_workflow_keeps_it_one_for_the_workflows_naming_it():
    assert "Lean subtasks is a subtask workflow: it needs a start column" in refused(
        replace(LEAN_SUBTASKS, start=None), (LEAN,)
    )
    no_landing = replace(
        LEAN_SUBTASKS,
        columns=(*LEAN_SUBTASKS.columns[:2], Column("done", "Done", final=True)),
    )
    assert "it needs a column that lands" in refused(no_landing, (LEAN,))
    # Named by nobody, it is a workflow like any other.
    alone = replace(
        LEAN,
        subtasks=None,
        columns=(replace(LEAN.columns[0], split=False), *LEAN.columns[1:]),
    )
    validate(replace(LEAN_SUBTASKS, start=None), (alone,))


# Default


def test_exactly_one_workflow_is_the_default():
    assert "One workflow must be the default" in refused(replace(LEAN, default=False))
    # Another default: saving this one as the default takes it over (the catalog unsets the other).
    validate(LEAN_SUBTASKS, (LEAN,))
    validate(replace(LEAN_SUBTASKS, default=True), (LEAN,))


def test_an_id_with_a_trailing_newline_never_passes_for_its_plain_twin():
    twins = Workflow(
        1,
        "X",
        (Column("review\n", "Review"), Column("review", "Review 2", final=True)),
        default=True,
    )

    with pytest.raises(InvalidWorkflow, match="a-z"):
        validate(twins, ())


def _refused(workflow: Workflow, others=(LEAN_SUBTASKS,)) -> InvalidWorkflow:
    with pytest.raises(InvalidWorkflow) as refused:
        validate(workflow, list(others))
    return refused.value


def test_a_refusal_names_the_element_an_editor_marks():
    """The first column too many, an agent, an edge, or the workflow's own fields."""
    columns = tuple(Column(f"c{i}", f"C {i}") for i in range(16))
    assert (
        _refused(replace(LEAN, columns=(*LEAN.columns, *columns))).element
        == "column:c11"
    )
    assert _refused(replace(LEAN, name=" ")).element == "workflow"
    assert (
        _refused(
            replace(LEAN, edges=(*LEAN.edges, Edge("done", "todo", approves=True)))
        ).element
        == "edge:done:todo"
    )
    landing_elsewhere = replace(
        LEAN,
        columns=(
            LEAN.columns[0],
            replace(LEAN.columns[1], agents=(BUILD, replace(LANDING, id="early"))),
            *LEAN.columns[2:],
        ),
    )
    assert _refused(landing_elsewhere).element == "agent:early"
    too_many = replace(
        LEAN,
        columns=(
            LEAN.columns[0],
            replace(
                LEAN.columns[1],
                agents=tuple(
                    replace(REVIEW, id=f"r{i}", label=f"R {i}") for i in range(5)
                ),
            ),
            *LEAN.columns[2:],
        ),
    )
    assert _refused(too_many).element == "agent:r4"
    assert (
        _refused(replace(LEAN, columns=(Column("Bad", "Bad"),))).element == "column:Bad"
    )
