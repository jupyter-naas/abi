import dataclasses

from naas_abi_core.services.work.runs.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.runs.domain.models import (
    By,
    Column,
    Edge,
    Role,
    StageAgent,
    Start,
)
from naas_abi_core.services.work.runs.domain.moves import (
    NOTHING,
    Stay,
    landing_again,
    onward,
    send_backs,
    splitting,
    yours,
)

STANDARD, SUBTASKS = seeded()


def with_perf(workflow=STANDARD, start=Start.ON_ENTRY, role=Role.REVIEWS, **edge):
    """Standard with a Perf column between Review and Security, its reviews agent sending work back with a note."""
    perf = Column("perf", "Perf", (StageAgent("perf", "Perf check", role, start),))
    columns = list(workflow.columns)
    columns.insert(columns.index(workflow.column("security")), perf)
    edges = [
        e for e in workflow.edges if (e.source, e.target) != ("review", "security")
    ]
    edges += [
        Edge("review", "perf"),
        Edge("perf", "security", **edge),
        Edge("perf", "in_progress", note=True),
    ]
    return dataclasses.replace(
        workflow, id=7, name="Perf", columns=tuple(columns), edges=tuple(edges)
    )


def test_a_reviewer_moves_on_or_sends_the_work_back_with_this_round_s_findings():
    stay = Stay(with_perf(), "perf")

    assert onward(stay, "If it's good,") == "If it's good, run `task.move security`."
    assert send_backs(stay) == (
        "If it needs changes, add a new note with this round's findings, saying what the builder needs to change, then "
        "send it back. Each send-back needs a note written since the task entered this stage; earlier notes stay on the "
        "task but don't count:\n\n    task.note <your findings, as its text>\n    task.move in_progress"
    )
    assert yours(stay) == "" and splitting(stay) == "" and landing_again(stay) == ""


def test_a_move_on_that_needs_a_note_asks_for_one_first():
    stay = Stay(with_perf(note=True), "perf")

    assert onward(stay, "If it's good,") == (
        "If it's good, write your findings with `task.note`, then run `task.move security`."
    )


def test_approving_says_where_the_task_goes_and_whether_that_lands_it():
    assert onward(Stay(STANDARD, "security", branch=True), "If it's good,") == (
        "If it's good, run `task.approve` and leave the task where it is: the work service moves it to QA, where I check "
        "the result before I move it to Done myself, which lands its branch."
    )
    assert onward(Stay(SUBTASKS, "security", subtask=True), "If it's good,").endswith(
        "the work service moves it to Done, which lands it on its own."
    )
    approving_perf = Stay(with_perf(approves=True), "perf")
    assert onward(approving_perf, "If it's good,") == (
        "If it's good, run `task.approve` and leave the task where it is: the work service moves it to Security."
    )


def test_the_moves_only_you_make_are_yours():
    gated = with_perf()
    gated = dataclasses.replace(
        gated,
        edges=tuple(
            dataclasses.replace(e, by=By.YOU)
            if (e.source, e.target) == ("perf", "security")
            else e
            for e in gated.edges
        ),
    )

    assert onward(Stay(gated, "perf"), "If it's good,") == ""
    assert yours(Stay(gated, "perf")) == "I move it to Security myself."
    assert yours(Stay(STANDARD, "qa")) == (
        "You can't approve the task or move it to Done: when the result is right, I move it to Done myself, and that is "
        "my validation."
    )
    assert (
        yours(Stay(STANDARD, "ready"))
        == "It isn't started yet: wait until I tell you to start, then I move it to In progress."
    )


def test_a_helper_hears_what_its_task_goes_through_before_it_comes_back():
    sent = send_backs(Stay(with_perf(), "qa"))

    assert (
        "The work service refuses the move without a note written since the task entered QA."
        in sent
    )
    assert (
        "It then goes through Review, Perf and Security again before it comes back to QA."
        in sent
    )


def test_the_brief_says_a_new_plan_keeps_what_has_started_and_how_to_link_to_it():
    brief = splitting(Stay(STANDARD, "scoping"))

    assert "replaces only the subtasks that haven't started" in brief
    assert "`task.family`" in brief and "`after: 1, #283`" in brief
    assert "again replaces the plan" not in brief


def test_splitting_needs_a_split_column_on_a_workflow_with_a_subtask_workflow():
    assert splitting(Stay(STANDARD, "scoping")).endswith("Then run `task.move ready`.")
    assert splitting(Stay(STANDARD, "in_progress")) == ""
    assert (
        splitting(Stay(dataclasses.replace(STANDARD, subtasks=None), "scoping")) == ""
    )


def test_landing_again_is_for_the_column_that_lands():
    assert (
        landing_again(Stay(STANDARD, "done"))
        == "When the way is clear, write a note that says so with `task.note`, then stop: I land the task again with "
        "Retry, or somebody who may merge into the repository does when I may not."
    )
    assert landing_again(Stay(STANDARD, "qa")) == ""
    assert "write what you found for the builder" in send_backs(Stay(STANDARD, "done"))


def test_a_column_agents_can_t_leave_lists_nothing():
    assert (
        onward(Stay(STANDARD, "parked"), "If it's good,"),
        yours(Stay(STANDARD, "parked")),
    ) == ("", "")
    assert NOTHING == "There is nothing left to move."


def test_the_columns_agents_bring_a_task_through_back_to_one():
    perf = with_perf()

    assert perf.through("in_progress", "qa") == ("review", "perf", "security")
    assert perf.through("in_progress", "review") == ()
    assert perf.through("qa", "in_progress") == ()
    assert (
        perf.stages
        == "Incoming → Scoping → Ready → In progress → Review → Perf → Security → QA → Done"
    )
    assert perf.landing.id == "done" and perf.column_of("perf").label == "Perf"
    assert perf.agent("perf").phase.value == "review" and not perf.agent("perf").helps
    assert (
        not with_perf(start=Start.BY_HAND).agent("perf").helps
    )  # a reviewer started by hand is still a reviewer
    assert (
        with_perf(role=Role.HELPS).agent("perf").helps
        and with_perf(start=Start.BY_HAND, role=Role.HELPS).agent("perf").helps
    )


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


def two_reviewers():
    """Standard whose Review holds two reviewers side by side, Code review and Docs review, and a helper you start."""
    review = Column(
        "review",
        "Review",
        (
            StageAgent("code", "Code review", Role.REVIEWS),
            StageAgent("docs", "Docs review", Role.REVIEWS),
            StageAgent("demo", "Demo helper", Role.REVIEWS, Start.BY_HAND),
        ),
    )
    return dataclasses.replace(
        STANDARD,
        columns=tuple(review if c.id == "review" else c for c in STANDARD.columns),
    )


def test_an_agent_working_beside_others_hears_its_move_on_is_a_vote():
    stay = Stay(two_reviewers(), "review", agent_id="docs")

    assert stay.agent.id == "docs"
    assert onward(stay, "If it's good,") == (
        "If it's good, run `task.move security`. Code review and Demo helper work on this task beside you in "
        "Review: moving it on is your vote, and it moves once every one of them votes for the same column, if started. "
        "After your vote, stay idle until it moves. Sending it back moves it at once."
    )
    alone_beside = Stay(
        dataclasses.replace(
            two_reviewers(),
            columns=tuple(
                dataclasses.replace(c, agents=c.agents[:2]) if c.id == "review" else c
                for c in two_reviewers().columns
            ),
        ),
        "review",
        agent_id="code",
    )
    assert (
        "Docs review works on this task beside you in Review: moving it on is your vote, and it moves once it votes "
        "for the same column, if started." in onward(alone_beside, "If it's good,")
    )


def test_an_agent_alone_in_its_column_moves_the_task_itself():
    assert (
        onward(Stay(STANDARD, "review", agent_id="review"), "If it's good,")
        == "If it's good, run `task.move security`."
    )
