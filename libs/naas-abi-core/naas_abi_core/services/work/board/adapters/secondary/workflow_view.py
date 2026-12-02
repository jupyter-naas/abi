"""The board's view of a workflow, from the workflows domain's: what moving tasks needs, and nothing of recipes."""

from naas_abi_core.services.work.board.domain.models import (
    By,
    Column,
    ColumnAgent,
    Edge,
    Workflow,
)
from naas_abi_core.services.work.workflows.domain import models as workflows
from naas_abi_core.services.work.workflows.domain.standard import (
    standard,
    standard_subtasks,
)


def board_workflow(workflow: workflows.Workflow) -> Workflow:
    return Workflow(
        workflow.id,
        workflow.name,
        tuple(
            Column(
                column.id,
                column.label,
                tuple(
                    ColumnAgent(
                        agent.id,
                        agent.role is workflows.Role.BUILDS,
                        agent.role is workflows.Role.LANDS,
                    )
                    for agent in column.agents
                ),
                lands=column.lands,
                final=column.final,
                split=column.split,
                landing_refusal_limit=column.landing_refusal_limit,
                incoming=column.incoming,
                pull_request=column.pull_request,
            )
            for column in workflow.columns
        ),
        tuple(
            Edge(
                edge.source,
                edge.target,
                By(edge.by.value),
                edge.note,
                edge.approves,
                edge.limit,
            )
            for edge in workflow.edges
        ),
        send_back_limit=workflow.send_back_limit,
        subtasks=workflow.subtasks,
        go=workflow.go,
        final_review=workflow.final_review,
        start=workflow.start,
        default=workflow.default,
    )


def seeded(
    send_back_limit: int = workflows.DEFAULT_SEND_BACK_LIMIT,
) -> tuple[Workflow, Workflow]:
    """Standard (1) and Standard subtasks (2), as the work service seeds them with today's recipes."""
    return (
        board_workflow(standard(1, 2, {}, send_back_limit)),
        board_workflow(standard_subtasks(2, {}, send_back_limit)),
    )
