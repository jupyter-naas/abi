from naas_abi_core.services.work.board.adapters.secondary.workflow_view import (
    board_workflow,
    seeded,
)
from naas_abi_core.services.work.board.domain.models import (
    By,
    Column,
    ColumnAgent,
    Edge,
    Workflow,
)
from naas_abi_core.services.work.workflows.domain import models as workflows


def test_a_workflow_keeps_what_moving_tasks_needs():
    workflow = workflows.Workflow(
        7,
        "Perf",
        (
            workflows.Column(
                "build",
                "Build",
                (workflows.Agent("builder", "Builder", workflows.Role.BUILDS),),
            ),
            workflows.Column(
                "perf",
                "Perf",
                (workflows.Agent("perf", "Perf", workflows.Role.REVIEWS),),
            ),
            workflows.Column(
                "done",
                "Done",
                (
                    workflows.Agent(
                        "landing",
                        "Landing",
                        workflows.Role.LANDS,
                        workflows.Start.ON_LANDING_REFUSAL,
                    ),
                ),
                lands=True,
                final=True,
                landing_refusal_limit=4,
            ),
        ),
        (
            workflows.Edge("build", "perf"),
            workflows.Edge("perf", "build", note=True, limit=2),
            workflows.Edge("perf", "done", workflows.By.YOU, approves=True),
        ),
        send_back_limit=3,
        subtasks=8,
        go="build",
        final_review="perf",
        start="build",
        default=True,
    )

    assert board_workflow(workflow) == Workflow(
        7,
        "Perf",
        (
            Column("build", "Build", (ColumnAgent("builder", builds=True),)),
            Column("perf", "Perf", (ColumnAgent("perf"),)),
            Column(
                "done",
                "Done",
                (ColumnAgent("landing", lands=True),),
                lands=True,
                final=True,
                landing_refusal_limit=4,
            ),
        ),
        (
            Edge("build", "perf"),
            Edge("perf", "build", note=True, limit=2),
            Edge("perf", "done", By.YOU, approves=True),
        ),
        send_back_limit=3,
        subtasks=8,
        go="build",
        final_review="perf",
        start="build",
        default=True,
    )


def test_standard_is_seeded_with_its_subtask_workflow():
    standard, subtasks = seeded(send_back_limit=4)

    assert (
        standard.id,
        standard.name,
        standard.subtasks,
        standard.default,
        standard.send_back_limit,
    ) == (1, "Standard", 2, True, 4)
    assert [c.id for c in standard.columns] == [
        "incoming",
        "scoping",
        "ready",
        "in_progress",
        "review",
        "security",
        "qa",
        "done",
    ]
    assert (standard.go, standard.final_review, standard.start) == (
        "in_progress",
        "review",
        None,
    )
    assert (subtasks.id, subtasks.name, subtasks.first, subtasks.start) == (
        2,
        "Standard subtasks",
        "ready",
        "in_progress",
    )
