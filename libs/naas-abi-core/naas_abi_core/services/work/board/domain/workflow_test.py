"""The workflow's rules as graph rules. Standard reproduces the tables the board kept before workflows: where agents
move tasks, which send-backs need findings and count, approvals, the landing refusal limit and holds."""

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.board.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.board.domain.models import (
    AgentLink,
    AgentStay,
    Ballot,
    By,
    Column,
    ColumnAgent,
    Edge,
    InvalidTask,
    NoteKind,
    Task,
    TaskNote,
    Workflow,
)
from naas_abi_core.services.work.board.domain.workflow import (
    agent_edge,
    agent_may_choose,
    agent_moves,
    agent_of,
    agents_land_alone,
    approved,
    approving_edge,
    author_in,
    check_agent_land,
    check_column,
    check_note,
    creates_past_a_gate,
    family_signer,
    hold_reason,
    onward,
    stays_held,
    taken,
    tally,
    your_moves,
)

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)
STANDARD, SUBTASKS = seeded()
COLUMNS = ["scoping", "ready", "in_progress", "review", "security", "qa", "done"]


def task(**changes) -> Task:
    base = Task(
        12, 1, "Fix login", "", (), "security", 1.0, (), T0, T0, workflow_id=STANDARD.id
    )
    return Task(**{**base.__dict__, **changes})


def note(
    kind=NoteKind.NOTE, at=T0, author="security", body=None, from_task_id=None
) -> TaskNote:
    if body is None:
        body = "Approved by Security" if kind is NoteKind.APPROVAL else "Fix it"
    return TaskNote(1, 12, author, kind, body, at, from_task_id)


def perf_workflow() -> Workflow:
    """Standard with a Perf column between Review and Security: Review passes the task to Perf, which passes it to
    Security, or sends it back to In progress with a note, twice at most."""
    columns = list(STANDARD.columns)
    columns.insert(
        STANDARD.index("security"), Column("perf", "Perf", (ColumnAgent("perf"),))
    )
    edges = [
        edge
        for edge in STANDARD.edges
        if (edge.source, edge.target) != ("review", "security")
    ]
    edges += [
        Edge("review", "perf"),
        Edge("perf", "security"),
        Edge("perf", "in_progress", note=True, limit=2),
    ]
    return dataclasses.replace(
        STANDARD,
        id=9,
        name="Perf",
        columns=tuple(columns),
        edges=tuple(edges),
        default=False,
    )


# Standard reproduces the tables the board kept before workflows.

# Where agents moved a task, before workflows. Security moved nothing itself: it approved, and the task went to QA.
AGENT_MOVES = {
    "scoping": ("ready",),
    "ready": (),
    "in_progress": ("review",),
    "review": ("security", "in_progress"),
    "security": ("in_progress",),
    "qa": ("in_progress",),
    "done": ("in_progress",),
}


@pytest.mark.parametrize(("column", "allowed"), AGENT_MOVES.items())
def test_standard_lets_agents_move_tasks_as_before(column, allowed):
    edges = [edge for edge in STANDARD.edges_from(column) if edge.by is By.AGENTS]

    assert tuple(edge.target for edge in edges if not edge.approves) == allowed
    for target in COLUMNS:
        if target in agent_moves(STANDARD, column):
            assert agent_edge(STANDARD, column, target).target == target
        else:
            with pytest.raises(InvalidTask):
                agent_edge(STANDARD, column, target)


def test_standard_s_approvals_move_security_to_qa_and_a_subtask_s_to_done():
    assert approving_edge(STANDARD, "security") == Edge("security", "qa", approves=True)
    assert approving_edge(SUBTASKS, "security") == Edge(
        "security", "done", approves=True
    )
    assert [edge for edge in STANDARD.edges if edge.approves] == [
        Edge("security", "qa", approves=True)
    ]


def test_standard_waits_for_you_from_ready_and_qa():
    assert {
        column: your_moves(STANDARD, column)
        for column in COLUMNS
        if your_moves(STANDARD, column)
    } == {
        "ready": ("in_progress",),
        "qa": ("done",),
    }


def test_security_never_moves_a_task_to_done():
    with pytest.raises(
        InvalidTask,
        match=r"^Agents may move a task from Security only to in_progress, or approve it, which moves it to qa\.$",
    ):
        agent_edge(STANDARD, "security", "done")


def test_an_agent_can_t_take_an_edge_only_you_take_and_is_told_you_move_it():
    with pytest.raises(
        InvalidTask,
        match=r"^Agents may move a task from QA only to in_progress: I move it to Done myself\.$",
    ):
        agent_edge(STANDARD, "qa", "done")
    with pytest.raises(
        InvalidTask,
        match=r"^Agents can't move a task out of Ready: I move it to In progress myself\.$",
    ):
        agent_edge(STANDARD, "ready", "in_progress")


def test_a_refusal_names_every_allowed_target():
    with pytest.raises(
        InvalidTask,
        match=r"^Agents may move a task from Review only to security or in_progress\.$",
    ):
        agent_edge(STANDARD, "review", "done")


def test_a_column_the_workflow_doesn_t_have_is_refused_naming_its_columns():
    with pytest.raises(
        InvalidTask,
        match=r"^Standard has no column 'perf': its columns are incoming, scoping, ready, in_progress, review, security, qa, done\.$",
    ):
        agent_edge(STANDARD, "review", "perf")
    with pytest.raises(InvalidTask, match=r"^Standard subtasks has no column 'qa'"):
        check_column(SUBTASKS, "qa")


# Agents returning work to the builder counted as send-backs before workflows; reviewers and the QA helper needed
# findings for it, the landing agent didn't.
SEND_BACKS = {
    ("review", "in_progress"),
    ("security", "in_progress"),
    ("qa", "in_progress"),
    ("done", "in_progress"),
}
NEED_FINDINGS = {
    ("review", "in_progress"),
    ("security", "in_progress"),
    ("qa", "in_progress"),
}


def test_standard_counts_the_same_send_backs_as_before():
    backward = {
        (e.source, e.target)
        for e in STANDARD.edges
        if e.by is By.AGENTS and STANDARD.backward(e)
    }
    assert backward == SEND_BACKS

    for edge in STANDARD.edges:
        counted = taken(task(stage=edge.source, send_backs=2), STANDARD, edge)
        assert counted["send_backs"] == 2 + ((edge.source, edge.target) in SEND_BACKS)
        assert counted["edge_counts"] == {(edge.source, edge.target): 1}


def test_standard_needs_the_same_findings_as_before():
    assert {(e.source, e.target) for e in STANDARD.edges if e.note} == NEED_FINDINGS


def test_notes_are_signed_by_the_agent_of_the_column():
    assert [author_in(STANDARD, column) for column in COLUMNS] == [
        "scoping",
        "agent",
        "build",
        "review",
        "security",
        "qa",
        "landing",
    ]


def test_notes_to_a_family_are_signed_as_the_session_s_agent_on_its_own_task_wherever_it_went_since():
    started, by_hand, old = (AgentLink(f"mac:w{n}:p1") for n in (1, 2, 3))
    moved_on = task(
        stage="security",
        stays={
            started: AgentStay("review", T0, agent="docs"),
            by_hand: AgentStay("in_progress", T0, by_hand=True),
        },
    )

    assert [
        family_signer(moved_on, agent, STANDARD) for agent in (started, by_hand, old)
    ] == ["docs", "build", "security"]


# Approvals


def test_a_task_is_approved_by_an_approval_since_it_last_entered_a_column_with_a_builds_agent():
    built = T0 + timedelta(hours=1)

    assert approved(
        task(in_progress_since=built),
        [note(NoteKind.APPROVAL, built + timedelta(minutes=5))],
    )
    assert not approved(
        task(in_progress_since=built),
        [note(NoteKind.APPROVAL, built - timedelta(minutes=5))],
    )
    assert not approved(
        task(in_progress_since=built),
        [note(NoteKind.NOTE, built + timedelta(minutes=5))],
    )
    assert approved(
        task(in_progress_since=None), [note(NoteKind.APPROVAL)]
    )  # never built by the work service
    assert not approved(task(), [])
    assert [column.id for column in STANDARD.columns if column.builds] == [
        "in_progress"
    ]


def test_a_task_keeps_its_approval_in_qa_until_it_goes_back_to_in_progress():
    built = T0 + timedelta(hours=1)
    approval = note(NoteKind.APPROVAL, built + timedelta(minutes=5))

    assert approved(task(stage="qa", in_progress_since=built), [approval])
    sent_back = task(stage="in_progress", in_progress_since=built + timedelta(hours=1))
    assert not approved(sent_back, [approval])  # the new work needs approving again


def test_approving_is_refused_where_no_edge_approves_naming_who_approves():
    with pytest.raises(
        InvalidTask,
        match=r"^Only the Security agent approves tasks\. This one is in Review, where agents may move it to security or in_progress\.$",
    ):
        approving_edge(STANDARD, "review")
    lean = dataclasses.replace(
        STANDARD,
        name="Lean",
        edges=tuple(dataclasses.replace(e, approves=False) for e in STANDARD.edges),
    )
    with pytest.raises(
        InvalidTask,
        match=r"^Agents don't approve tasks on Lean\. This one is in Security",
    ):
        approving_edge(lean, "security")


def test_approving_is_refused_where_more_than_one_edge_approves():
    two = dataclasses.replace(
        STANDARD, edges=(*STANDARD.edges, Edge("security", "done", approves=True))
    )

    with pytest.raises(
        InvalidTask,
        match=r"^Security approves on more than one move, to qa or done: run `task_move`",
    ):
        approving_edge(two, "security")


def test_approving_is_refused_along_an_edge_only_you_take():
    yours = dataclasses.replace(
        STANDARD,
        edges=tuple(
            dataclasses.replace(e, by=By.YOU) if e.approves else e
            for e in STANDARD.edges
        ),
    )

    with pytest.raises(
        InvalidTask,
        match=r"^I approve tasks in Security myself, by moving them to QA\.$",
    ):
        approving_edge(yours, "security")


def test_only_the_agent_of_the_column_that_lands_lands_tasks():
    check_agent_land(STANDARD, "done")
    with pytest.raises(
        InvalidTask,
        match=r"^Only the Done agent lands tasks\. This one is in Review, where agents may move it to security or in_progress\.$",
    ):
        check_agent_land(STANDARD, "review")


# Findings: the notes a `note` edge needs


ENTERED = T0 + timedelta(hours=2)


@pytest.mark.parametrize(
    ("stage", "author"), [("review", "review"), ("security", "security"), ("qa", "qa")]
)
def test_findings_are_notes_the_column_s_agent_wrote_since_the_task_entered_it(
    stage, author
):
    back = STANDARD.edge(stage, "in_progress")
    for found in (
        note(
            author=author,
            at=ENTERED + timedelta(minutes=5),
            body="## Findings\n- leaks the token",
        ),
        note(author=author, at=ENTERED),
    ):
        check_note(task(stage=stage, stage_since=ENTERED), STANDARD, back, [found])


@pytest.mark.parametrize(
    "other",
    [
        note(author="review", at=ENTERED - timedelta(minutes=1)),  # an earlier round
        note(author="you", at=ENTERED + timedelta(minutes=5)),
        note(author="build", at=ENTERED + timedelta(minutes=5)),
        note(
            author="review", at=ENTERED + timedelta(minutes=5)
        ),  # Review's, while the task is in Security
        note(NoteKind.APPROVAL, at=ENTERED + timedelta(minutes=5)),
        note(author="security", at=ENTERED + timedelta(minutes=5), body="  \n"),
        note(
            author="security", at=ENTERED + timedelta(minutes=5), from_task_id=11
        ),  # a sibling's security agent's
    ],
)
def test_other_notes_are_not_findings(other):
    with pytest.raises(InvalidTask, match="Write your findings"):
        check_note(
            task(stage="security", stage_since=ENTERED),
            STANDARD,
            STANDARD.edge("security", "in_progress"),
            [other],
        )


def test_without_a_record_of_when_the_task_entered_its_column_no_note_is_a_finding():
    with pytest.raises(InvalidTask, match="Write your findings"):
        check_note(
            task(stage_since=None),
            STANDARD,
            STANDARD.edge("security", "in_progress"),
            [note(at=T0 + timedelta(days=1))],
        )


@pytest.mark.parametrize(
    ("stage", "author"), [("review", "review"), ("security", "security"), ("qa", "qa")]
)
def test_sending_work_back_takes_findings_from_this_visit(stage, author):
    sent_back = task(stage=stage, stage_since=ENTERED)
    edge = STANDARD.edge(stage, "in_progress")

    with pytest.raises(InvalidTask) as refusal:
        check_note(
            sent_back,
            STANDARD,
            edge,
            [note(author=author, at=ENTERED - timedelta(minutes=1))],
        )
    check_note(
        sent_back,
        STANDARD,
        edge,
        [note(author=author, at=ENTERED + timedelta(minutes=1))],
    )

    label = {"review": "Review", "security": "Security", "qa": "QA"}[stage]
    assert str(refusal.value) == (
        f"Write your findings before sending the task back: you haven't added a note since it entered {label}. Add one "
        "saying what needs changing with `task_note`, then run `task_move` to in_progress again."
    )


def test_the_landing_agent_sends_work_back_without_findings():
    check_note(
        task(stage="done", stage_since=ENTERED),
        STANDARD,
        STANDARD.edge("done", "in_progress"),
        [],
    )


def test_a_forward_edge_with_a_note_asks_for_one_before_moving_on():
    workflow = dataclasses.replace(
        STANDARD, edges=(Edge("review", "security", note=True),)
    )
    sibling_s = note(
        author="review", at=ENTERED + timedelta(minutes=5), from_task_id=11
    )

    with pytest.raises(InvalidTask) as refusal:
        check_note(
            task(stage="review", stage_since=ENTERED),
            workflow,
            workflow.edges[0],
            [sibling_s],
        )

    assert str(refusal.value) == (
        "Write a note before moving the task on: you haven't added one since it entered Review. Add one with "
        "`task_note`, then run `task_move` to security again."
    )


# Holds


def test_tasks_sent_back_too_often_are_held_for_you():
    assert STANDARD.send_back_limit == 5
    assert hold_reason(task(send_backs=4), STANDARD) is None
    assert hold_reason(task(send_backs=5), STANDARD) == (
        "Sent back to In progress 5 times. The work service stopped starting agents on it: read the notes, then move it by hand, "
        "or start or resume one of its agents yourself. Either lifts the hold."
    )


def test_the_send_back_limit_is_the_workflow_s():
    def limited(limit):
        return dataclasses.replace(STANDARD, send_back_limit=limit)

    assert hold_reason(task(send_backs=1), limited(2)) is None
    assert hold_reason(task(send_backs=2), limited(2)).startswith(
        "Sent back to In progress 2 times."
    )
    assert hold_reason(task(send_backs=3), limited(1)).startswith(
        "Sent back to In progress 3 times."
    )
    assert hold_reason(task(send_backs=19), limited(20)) is None


def test_one_send_back_is_said_once():
    assert hold_reason(
        task(send_backs=1), dataclasses.replace(STANDARD, send_back_limit=1)
    ) == (
        "Sent back to In progress 1 time. The work service stopped starting agents on it: read the notes, then move it by hand, "
        "or start or resume one of its agents yourself. Either lifts the hold."
    )


def test_send_backs_to_several_columns_are_said_without_one():
    workflow = dataclasses.replace(
        STANDARD, edges=(*STANDARD.edges, Edge("security", "review")), send_back_limit=2
    )

    assert hold_reason(task(send_backs=2), workflow).startswith(
        "Sent back 2 times. The work service stopped"
    )


def test_tasks_whose_landing_git_refused_too_often_are_held_for_you():
    assert STANDARD.column("done").landing_refusal_limit == 3
    assert hold_reason(task(stage="done", landing_refusals=2), STANDARD) is None
    assert hold_reason(task(stage="done", landing_refusals=3), STANDARD) == (
        "Landing failed 3 times. The work service stopped starting agents on it: read why it failed and the notes, then Retry, "
        "or lift the hold: start or resume one of its agents yourself, or move it by hand."
    )


def test_the_landing_refusal_limit_is_the_landing_column_s():
    columns = tuple(
        dataclasses.replace(c, landing_refusal_limit=1) if c.lands else c
        for c in STANDARD.columns
    )

    assert hold_reason(
        task(landing_refusals=1), dataclasses.replace(STANDARD, columns=columns)
    ).startswith("Landing failed 1 time.")


# A workflow of your own: Perf between Review and Security


def test_on_a_custom_workflow_agents_move_along_its_edges_only():
    perf = perf_workflow()

    assert agent_moves(perf, "review") == ("in_progress", "perf")
    assert agent_moves(perf, "perf") == ("security", "in_progress")
    assert agent_edge(perf, "perf", "security") == Edge("perf", "security")
    with pytest.raises(
        InvalidTask,
        match=r"^Agents may move a task from Review only to in_progress or perf\.$",
    ):
        agent_edge(perf, "review", "security")
    with pytest.raises(
        InvalidTask,
        match=r"^Agents may move a task from Perf only to security or in_progress\.$",
    ):
        agent_edge(perf, "perf", "done")


def test_on_a_custom_workflow_sending_back_takes_the_column_agent_s_note():
    perf = perf_workflow()
    back = perf.edge("perf", "in_progress")
    in_perf = task(stage="perf", stage_since=ENTERED)

    with pytest.raises(InvalidTask, match="since it entered Perf"):
        check_note(
            in_perf,
            perf,
            back,
            [note(author="review", at=ENTERED + timedelta(minutes=1))],
        )
    check_note(
        in_perf, perf, back, [note(author="perf", at=ENTERED + timedelta(minutes=1))]
    )


def test_on_a_custom_workflow_an_edge_holds_the_task_once_taken_as_often_as_its_limit():
    perf = perf_workflow()
    back = perf.edge("perf", "in_progress")

    once = dataclasses.replace(
        task(stage="perf"), **taken(task(stage="perf"), perf, back)
    )
    twice = dataclasses.replace(once, **taken(once, perf, back))

    assert (once.send_backs, once.edge_counts) == (1, {("perf", "in_progress"): 1})
    assert hold_reason(once, perf) is None
    assert twice.edge_counts == {("perf", "in_progress"): 2}
    assert hold_reason(twice, perf) == (
        "Moved from Perf to In progress 2 times, as often as that move allows. The work service stopped starting agents on it: "
        "read the notes, then move it by hand, or start or resume one of its agents yourself. Either lifts the hold."
    )


def test_counts_of_edges_a_workflow_no_longer_has_hold_nothing():
    assert hold_reason(task(edge_counts={("perf", "in_progress"): 9}), STANDARD) is None


# Copies without a column


def test_a_column_of_standard_a_copy_dropped_means_the_next_one_it_keeps():
    copy = dataclasses.replace(
        SUBTASKS,
        columns=tuple(
            c for c in SUBTASKS.columns if c.id not in ("review", "security")
        ),
    )

    assert onward(copy, "review", STANDARD) == "done"
    assert onward(copy, "security", STANDARD) == "done"
    assert onward(copy, "in_progress", STANDARD) == "in_progress"  # one it keeps
    assert onward(copy, "perf", STANDARD) == "perf"  # not Standard's: refused as it is
    assert onward(copy, "review", None) == "review"  # before seeding


# A held task never lands on an agent's move


def test_a_held_task_keeps_out_of_the_landing_column_and_keeps_approvals_where_it_is():
    held = task(send_backs=STANDARD.send_back_limit)
    to_done = Edge("review", "done")  # what a copy without Security has

    assert stays_held(held, STANDARD, to_done) and stays_held(
        held, STANDARD, STANDARD.edge("security", "qa")
    )
    assert not stays_held(
        held, STANDARD, STANDARD.edge("done", "in_progress")
    )  # out of the landing column
    assert not stays_held(
        held, STANDARD, STANDARD.edge("review", "in_progress")
    )  # back to its builder
    assert not stays_held(held, STANDARD, STANDARD.edge("review", "security"))
    assert not stays_held(task(), STANDARD, to_done)  # not held: it lands


def test_a_name_means_the_agent_with_that_id_or_the_agent_of_that_column_and_ready_stands_for_the_build():
    assert (
        STANDARD.named("build").id,
        STANDARD.named("in_progress").id,
        STANDARD.named("done").id,
    ) == ("build", "build", "landing")
    assert STANDARD.named("ready") is None and STANDARD.named("nowhere") is None
    assert (
        STANDARD.standing_for("ready").id,
        STANDARD.standing_for("review").id,
        STANDARD.standing_for("nowhere"),
    ) == ("build", "review", None)


# Several agents per column: forward moves are votes


def two_reviewers() -> Workflow:
    """Standard with a second reviewer in Review, `docs`, and a Docs column Review may pass the task to instead of
    Security."""
    columns = list(STANDARD.columns)
    columns[STANDARD.index("review")] = Column(
        "review", "Review", (ColumnAgent("code"), ColumnAgent("docs"))
    )
    columns.insert(
        STANDARD.index("security"),
        Column("docs_review", "Docs", (ColumnAgent("writer"),)),
    )
    edges = [e for e in STANDARD.edges if e.source != "review"]
    edges += [
        Edge("review", "security"),
        Edge("review", "docs_review"),
        Edge("review", "in_progress", note=True),
        Edge("docs_review", "security"),
    ]
    return dataclasses.replace(
        STANDARD,
        id=9,
        name="Two reviewers",
        columns=tuple(columns),
        edges=tuple(edges),
        default=False,
    )


TWO = two_reviewers()
CODE, DOCS = AgentLink("mac:w1:p1"), AgentLink("mac:w1:p2")


def test_agents_sign_as_the_agent_they_were_started_as():
    stays = {
        CODE: AgentStay("review", ENTERED, agent="code"),
        DOCS: AgentStay("review", ENTERED, agent="docs"),
    }
    in_review = task(stage="review", stage_since=ENTERED, stays=stays)

    assert (agent_of(in_review, CODE, TWO), agent_of(in_review, DOCS, TWO)) == (
        "code",
        "docs",
    )


def test_an_agent_you_linked_and_one_linked_before_several_agents_sign_as_the_column_s_first():
    stays = {
        CODE: AgentStay("review", ENTERED, by_hand=True),
        DOCS: AgentStay("review", ENTERED),
    }
    in_review = task(stage="review", stage_since=ENTERED, stays=stays)

    assert (agent_of(in_review, CODE, TWO), agent_of(in_review, DOCS, TWO)) == (
        "code",
        "code",
    )
    assert (
        agent_of(
            task(
                stage="ready", stays={CODE: AgentStay("ready", ENTERED, by_hand=True)}
            ),
            CODE,
            TWO,
        )
        == "agent"
    )


def test_a_vote_alone_carries_nothing_while_another_started_agent_works():
    ballot = tally(TWO, "review", {"code": "security"}, {"code": True, "docs": True})

    assert ballot == Ballot({"code": "security"}, waiting=("docs",))
    assert ballot.carried is None and not ballot.split


def test_every_started_agent_voting_for_the_same_column_carries_it():
    ballot = tally(
        TWO,
        "review",
        {"docs": "security", "code": "security"},
        {"code": True, "docs": True},
    )

    assert (ballot.carried, ballot.waiting, ballot.blocked, ballot.voters) == (
        "security",
        (),
        (),
        ("code", "docs"),
    )


def test_an_agent_never_started_has_no_say():
    assert (
        tally(TWO, "review", {"code": "security"}, {"code": True}).carried == "security"
    )
    assert tally(TWO, "review", {"code": "security"}, {}).carried == "security"


def test_an_agent_that_failed_or_exited_without_voting_blocks_the_move():
    ballot = tally(TWO, "review", {"code": "security"}, {"code": True, "docs": False})

    assert (ballot.carried, ballot.waiting, ballot.blocked) == (None, (), ("docs",))


def test_an_agent_that_voted_then_exited_still_counts():
    assert (
        tally(
            TWO,
            "review",
            {"code": "security", "docs": "security"},
            {"code": False, "docs": True},
        ).carried
        == "security"
    )


def test_different_targets_split_the_vote():
    ballot = tally(
        TWO,
        "review",
        {"code": "security", "docs": "docs_review"},
        {"code": True, "docs": True},
    )

    assert ballot.split and ballot.carried is None


def test_agents_that_disagree_hold_the_task_naming_each_vote():
    disputed = task(
        stage="review", votes={"docs": "docs_review", "code": "security"}, disputed=True
    )

    assert hold_reason(disputed, TWO) == (
        "Agents disagree: Review → Security (code), Review → Docs (docs). The work service stopped starting agents on it: read "
        "the notes, then move it by hand, or start or resume one of its agents yourself. Either lifts the hold."
    )
    assert (
        hold_reason(dataclasses.replace(disputed, disputed=False), TWO) is None
    )  # you stepped in


def test_agents_voting_for_the_same_column_are_named_together():
    three = dataclasses.replace(
        TWO,
        columns=tuple(
            Column(
                "review",
                "Review",
                (ColumnAgent("code"), ColumnAgent("docs"), ColumnAgent("lint")),
            )
            if c.id == "review"
            else c
            for c in TWO.columns
        ),
    )
    disputed = task(
        stage="review",
        votes={"lint": "security", "docs": "docs_review", "code": "security"},
        disputed=True,
    )

    assert hold_reason(disputed, three).startswith(
        "Agents disagree: Review → Security (code, lint), Review → Docs (docs). "
    )


def test_a_pull_request_merged_on_the_forge_holds_the_task_naming_it_and_the_column_it_was_in():
    merged = task(
        stage="review", merged_pull=7, merged_pull_in="in_progress", send_backs=5
    )

    # It comes first: the other holds are about agents, this one about work that already landed on the forge.
    assert hold_reason(merged, STANDARD) == (
        "PR #7 was merged on the forge while the task was in In progress. The work service stopped starting agents on it: read "
        "the notes, then move it by hand, or start or resume one of its agents yourself. Either lifts the hold."
    )
    assert hold_reason(task(stage="review"), STANDARD) is None


def test_each_moving_agent_needs_a_note_of_its_own():
    in_review = task(stage="review", stage_since=ENTERED)
    back = TWO.edge("review", "in_progress")
    by_code = [note(author="code", at=ENTERED + timedelta(minutes=1))]

    check_note(in_review, TWO, back, by_code, "code")
    with pytest.raises(
        InvalidTask, match="you haven't added a note since it entered Review"
    ):
        check_note(in_review, TWO, back, by_code, "docs")


def lands_and_reviews() -> Workflow:
    """Standard whose Done, which lands, also holds a reviewer, `notes`, which passes the task on to Released."""
    columns = [c for c in STANDARD.columns]
    done = STANDARD.column("done")
    assert done is not None
    columns[STANDARD.index("done")] = dataclasses.replace(
        done, agents=(*done.agents, ColumnAgent("notes")), final=False
    )
    columns.append(Column("released", "Released", final=True))
    return dataclasses.replace(
        STANDARD,
        columns=tuple(columns),
        edges=(*STANDARD.edges, Edge("done", "released")),
    )


def test_the_agent_that_lands_never_votes_nor_blocks_a_vote():
    ballot = tally(
        lands_and_reviews(),
        "done",
        {"notes": "released"},
        {"landing": False, "notes": True},
    )

    assert (ballot.carried, ballot.blocked, ballot.waiting) == ("released", (), ())
    assert (
        tally(
            lands_and_reviews(), "done", {"landing": "released"}, {"landing": True}
        ).votes
        == {}
    )


def test_votes_of_agents_the_column_no_longer_has_don_t_count():
    one = dataclasses.replace(
        TWO,
        columns=tuple(
            Column("review", "Review", (ColumnAgent("code"),))
            if c.id == "review"
            else c
            for c in TWO.columns
        ),
    )
    ballot = tally(
        one,
        "review",
        {"docs": "docs_review", "code": "security"},
        {"code": True, "docs": False},
    )

    assert (dict(ballot.votes), ballot.carried, ballot.voters) == (
        {"code": "security"},
        "security",
        ("code",),
    )
    disputed = task(
        stage="review", votes={"docs": "docs_review", "code": "security"}, disputed=True
    )
    assert hold_reason(disputed, one) is None


def test_a_column_without_agents_counts_no_votes():
    assert (
        tally(TWO, "ready", {"agent": "in_progress"}, {}).votes == {}
    )  # an agent you linked there moves at once


def test_a_disputed_column_whose_agents_were_all_removed_holds_nothing():
    bare = dataclasses.replace(
        TWO,
        columns=tuple(
            dataclasses.replace(c, agents=()) if c.id == "review" else c
            for c in TWO.columns
        ),
    )
    disputed = task(
        stage="review", votes={"docs": "docs_review", "code": "security"}, disputed=True
    )

    assert (
        tally(bare, "review", disputed.votes, {"code": True, "docs": True}) == Ballot()
    )
    assert hold_reason(disputed, bare) is None


# The workflow a task follows


def _flows():
    builds = Workflow(
        1,
        "Docs",
        (
            Column("scoping", "Scoping"),
            Column("write", "Write", (ColumnAgent("writer", builds=True),)),
            Column("done", "Done", (ColumnAgent("landing", lands=True),), lands=True),
        ),
    )
    subtasks = Workflow(2, "Docs subtasks", (Column("ready", "Ready"),))
    return builds, subtasks


def test_a_task_started_when_it_entered_a_column_that_builds_or_lands_or_was_created_there():
    from naas_abi_core.services.work.board.domain.workflow import (
        has_agent,
        started,
        starts,
    )

    docs, _ = _flows()
    base = Task(1, 1, "t", "", (), "scoping", 1.0, (), T0, T0)

    assert [starts(docs, c) for c in ("scoping", "write", "done", "nowhere")] == [
        False,
        True,
        True,
        False,
    ]
    assert not started(base, docs)
    assert started(dataclasses.replace(base, stage="write"), docs) and started(
        dataclasses.replace(base, stage="done"), docs
    )
    assert started(dataclasses.replace(base, started_at=T0), docs)
    assert started(
        dataclasses.replace(base, in_progress_since=T0), docs
    )  # a task from before started_at
    assert started(dataclasses.replace(base, landed=True), docs)
    assert has_agent(docs, "writer") and not has_agent(
        docs, "write"
    )  # agents by id, not by column


def test_the_reason_a_workflow_is_fixed_is_the_first_of_archived_subtask_subtasks_started():
    from naas_abi_core.services.work.board.domain.workflow import workflow_fixed

    docs, subtasks = _flows()
    task = Task(7, 1, "t", "", (), "write", 1.0, (), T0, T0, started_at=T0)

    assert (
        workflow_fixed(
            dataclasses.replace(task, archived_at=T0, parent_id=1), docs, subtasks, True
        )
        == "#7 is archived: unarchive it first."
    )
    assert workflow_fixed(
        dataclasses.replace(task, parent_id=1), docs, subtasks, True
    ) == ("#7 is a subtask: it follows Docs, its parent workflow's subtask workflow.")
    assert (
        workflow_fixed(task, docs, subtasks, True)
        == "#7 has subtasks, which follow Docs subtasks: delete them first."
    )
    assert (
        workflow_fixed(task, docs, None, True)
        == "#7 has subtasks, which follow the subtask workflow: delete them first."
    )
    assert (
        workflow_fixed(task, docs, subtasks, False)
        == "#7 has started: it entered a column that builds or lands, so it keeps following Docs."
    )
    assert (
        workflow_fixed(
            dataclasses.replace(task, stage="scoping", started_at=None),
            docs,
            subtasks,
            False,
        )
        is None
    )


# The columns a coordinator creates a task in


def test_a_coordinator_creates_tasks_left_of_the_first_column_that_builds():
    from naas_abi_core.services.work.board.domain.workflow import coordinator_columns

    docs, _ = _flows()
    notes = Workflow(
        4, "Notes", (Column("ideas", "Ideas"), Column("filed", "Filed", final=True))
    )
    review_first = Workflow(
        5,
        "Odd",
        (
            Column("triage", "Triage"),
            Column("qa", "QA", pull_request=True),
            Column("write", "Write", (ColumnAgent("w", builds=True),)),
        ),
    )

    assert [c.id for c in coordinator_columns(STANDARD)] == [
        "incoming",
        "scoping",
        "ready",
    ]
    assert [c.id for c in coordinator_columns(docs)] == ["scoping"]
    # With nothing that builds, nor anything a coordinator never moves a task into either: what lands, is final or opens
    # a pull request stops it as soon.
    assert [c.id for c in coordinator_columns(notes)] == ["ideas"]
    assert [c.id for c in coordinator_columns(review_first)] == ["triage"]


def test_a_coordinator_s_task_goes_to_incoming_unless_it_names_an_allowed_column_by_id_or_label():
    from naas_abi_core.services.work.board.domain.workflow import coordinator_column

    assert coordinator_column(STANDARD, None).id == "incoming"
    assert coordinator_column(STANDARD, "ready").id == "ready"
    assert coordinator_column(STANDARD, "  Scoping ").id == "scoping"
    assert coordinator_column(STANDARD, "INCOMING").id == "incoming"


@pytest.mark.parametrize(
    "wanted", ["in_progress", "In progress", "review", "security", "qa", "done"]
)
def test_a_coordinator_s_task_in_a_column_that_builds_or_later_is_refused_naming_the_allowed_ones(
    wanted,
):
    from naas_abi_core.services.work.board.domain.workflow import coordinator_column

    label = STANDARD.label(wanted) if STANDARD.column(wanted) else wanted
    with pytest.raises(InvalidTask) as refused:
        coordinator_column(STANDARD, wanted)
    assert str(refused.value) == (
        f"A coordinator creates tasks in Incoming, Scoping or Ready (incoming, scoping, ready) on Standard, not in {label}: "
        "the owner moves them on."
    )


def test_a_column_the_workflow_doesn_t_have_is_refused_naming_the_allowed_ones():
    from naas_abi_core.services.work.board.domain.workflow import coordinator_column

    with pytest.raises(
        InvalidTask,
        match=r"^Standard has no column 'nowhere': a coordinator creates tasks in Incoming, Scoping or Ready \(incoming, scoping, ready\)\.$",
    ):
        coordinator_column(STANDARD, "nowhere")


def test_a_workflow_without_incoming_refuses_the_default_saying_so():
    from naas_abi_core.services.work.board.domain.workflow import coordinator_column

    docs, _ = _flows()

    with pytest.raises(
        InvalidTask,
        match=r"^Docs has no Incoming column: name the column with --column \(scoping\)\.$",
    ):
        coordinator_column(docs, None)
    assert coordinator_column(docs, "scoping").id == "scoping"


def test_incoming_names_the_incoming_column_whatever_its_id():
    from naas_abi_core.services.work.board.domain.workflow import coordinator_column

    renamed = dataclasses.replace(
        STANDARD,
        columns=(
            dataclasses.replace(STANDARD.columns[0], id="incoming_2", label="Inbox"),
            *STANDARD.columns[1:],
        ),
    )

    assert coordinator_column(renamed, "incoming").id == "incoming_2"
    assert coordinator_column(renamed, "inbox").id == "incoming_2"
    assert coordinator_column(renamed, None).id == "incoming_2"


@pytest.mark.parametrize("wanted", ["in-progress", "In_Progress", "in  progress"])
def test_a_column_is_named_whatever_separates_its_words(wanted):
    from naas_abi_core.services.work.board.domain.workflow import coordinator_column

    with pytest.raises(
        InvalidTask, match="not in In progress: the owner moves them on"
    ):
        coordinator_column(STANDARD, wanted)
    assert coordinator_column(STANDARD, "Ready").id == "ready"


def _flow(*edges: Edge, builds: tuple[str, ...] = ("build",), lands: str = "done"):
    return Workflow(
        9,
        "Flow",
        tuple(
            Column(
                name,
                name,
                (ColumnAgent(f"{name}-agent", builds=True),) if name in builds else (),
                lands=name == lands,
            )
            for name in ("plan", "build", "check", "ok", "done")
        ),
        edges,
    )


YOU = By.YOU
GATED = _flow(Edge("build", "check"), Edge("check", "done", YOU))
ALONE = _flow(Edge("build", "check"), Edge("check", "done"))


@pytest.mark.parametrize(
    ("workflow", "alone"),
    [
        (GATED, False),
        (ALONE, True),
        # The start of the build is no approval of its work.
        (_flow(Edge("plan", "build", YOU), Edge("build", "done")), True),
        # Agents land it, after a person let it through.
        (
            _flow(Edge("build", "check"), Edge("check", "ok", YOU), Edge("ok", "done")),
            False,
        ),
        # A way round the gate, through a column sent back, and one from before the build.
        (
            _flow(
                Edge("check", "done", YOU), Edge("build", "check"), Edge("plan", "done")
            ),
            True,
        ),
        (
            _flow(Edge("build", "ok"), Edge("ok", "check"), Edge("check", "done")),
            True,
        ),
        # The last build counts: the gate was before it.
        (
            _flow(
                Edge("build", "check", YOU),
                Edge("check", "done"),
                builds=("build", "check"),
            ),
            True,
        ),
        (_flow(Edge("ok", "done"), builds=()), True),
        (_flow(Edge("ok", "done", YOU), builds=()), False),
        (_flow(Edge("build", "done"), lands="none"), False),
    ],
)
def test_where_agents_land_a_task_alone(workflow, alone):
    assert agents_land_alone(workflow) is alone


def test_an_agent_takes_no_approval_of_yours_away():
    standard, subtasks = seeded()
    assert not agents_land_alone(standard) and agents_land_alone(subtasks)
    assert not agent_may_choose(standard, subtasks)
    assert agent_may_choose(subtasks, standard) and agent_may_choose(subtasks, ALONE)
    assert agent_may_choose(standard, GATED)
    lands_nothing = _flow(Edge("build", "done"), lands="none")
    assert agent_may_choose(standard, lands_nothing)
    assert not agent_may_choose(lands_nothing, subtasks)  # nor in two steps


def test_a_task_made_in_the_column_that_lands_is_an_approval():
    assert creates_past_a_gate(ALONE, "done") and creates_past_a_gate(GATED, "done")
    assert not creates_past_a_gate(ALONE, "check")
    assert not creates_past_a_gate(GATED, "check")
