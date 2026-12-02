"""Workflows as JSON, for the API and for storage. Decoding says in words what is wrong with a shape it can't read."""

from collections.abc import Callable
from enum import StrEnum
from typing import Any, TypeVar

from naas_abi_core.services.work.workflows.domain.models import (
    DEFAULT_LANDING_REFUSAL_LIMIT,
    DEFAULT_SEND_BACK_LIMIT,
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

T = TypeVar("T")
E = TypeVar("E", bound=StrEnum)
_REQUIRED = object()


def encode(workflow: Workflow) -> dict[str, Any]:
    return {
        "id": workflow.id,
        "name": workflow.name,
        "columns": [
            {
                "id": column.id,
                "label": column.label,
                "agents": [
                    {
                        "id": agent.id,
                        "label": agent.label,
                        "role": agent.role.value,
                        "start": agent.start.value,
                        "recipe": {
                            "provider": agent.recipe.provider,
                            "model": agent.recipe.model,
                            "effort": agent.recipe.effort,
                            "prompt": agent.recipe.prompt,
                        },
                    }
                    for agent in column.agents
                ],
                "lands": column.lands,
                "final": column.final,
                "split": column.split,
                "landing_refusal_limit": column.landing_refusal_limit,
                "pull_request": column.pull_request,
                "incoming": column.incoming,
            }
            for column in workflow.columns
        ],
        "edges": [
            {
                "from": edge.source,
                "to": edge.target,
                "by": edge.by.value,
                "note": edge.note,
                "approves": edge.approves,
                "limit": edge.limit,
            }
            for edge in workflow.edges
        ],
        "send_back_limit": workflow.send_back_limit,
        "subtasks": workflow.subtasks,
        "go": workflow.go,
        "final_review": workflow.final_review,
        "start": workflow.start,
        "default": workflow.default,
        "owner_id": workflow.owner_id,
        "version": workflow.version,
    }


def decode(data: Any, workflow_id: int) -> Workflow:
    """Raises InvalidWorkflow. Its owner is never read: whose it is is the API's to keep, not what an edit sends. Its
    `version` is the one the editor read, which a save checks (0 or none: not read)."""
    where = "The workflow"
    data = _object(data, where)
    return Workflow(
        workflow_id,
        _get(data, "name", _string, where),
        tuple(
            _column(column, index)
            for index, column in enumerate(_get(data, "columns", _list, where), 1)
        ),
        tuple(
            _edge(edge, index)
            for index, edge in enumerate(_get(data, "edges", _list, where, []), 1)
        ),
        send_back_limit=_get(
            data, "send_back_limit", _integer, where, DEFAULT_SEND_BACK_LIMIT
        ),
        subtasks=_get(data, "subtasks", _optional(_integer), where, None),
        go=_get(data, "go", _optional(_string), where, None),
        final_review=_get(data, "final_review", _optional(_string), where, None),
        start=_get(data, "start", _optional(_string), where, None),
        default=_get(data, "default", _boolean, where, False),
        version=_get(data, "version", _integer, where, 0),
    )


def _column(data: Any, index: int) -> Column:
    where = f"Column {index}"
    data = _object(data, where)
    return Column(
        _get(data, "id", _string, where),
        _get(data, "label", _string, where),
        tuple(
            _agent(agent, f"{where}, agent {number}")
            for number, agent in enumerate(_get(data, "agents", _list, where, []), 1)
        ),
        lands=_get(data, "lands", _boolean, where, False),
        final=_get(data, "final", _boolean, where, False),
        split=_get(data, "split", _boolean, where, False),
        landing_refusal_limit=_get(
            data,
            "landing_refusal_limit",
            _integer,
            where,
            DEFAULT_LANDING_REFUSAL_LIMIT,
        ),
        pull_request=_get(data, "pull_request", _boolean, where, False),
        incoming=_get(data, "incoming", _boolean, where, False),
    )


def _agent(data: Any, where: str) -> Agent:
    data = _object(data, where)
    recipe = _object(
        _get(data, "recipe", lambda value, _: value, where), f"{where}'s recipe"
    )
    return Agent(
        _get(data, "id", _string, where),
        _get(data, "label", _string, where),
        _get(data, "role", _choice(Role), where),
        _get(data, "start", _choice(Start), where, Start.ON_ENTRY),
        Recipe(
            _get(recipe, "provider", _string, f"{where}'s recipe"),
            _get(recipe, "model", _optional(_string), f"{where}'s recipe", None),
            _get(recipe, "effort", _optional(_string), f"{where}'s recipe", None),
            _get(recipe, "prompt", _string, f"{where}'s recipe", ""),
        ),
    )


def _edge(data: Any, index: int) -> Edge:
    where = f"Edge {index}"
    data = _object(data, where)
    return Edge(
        _get(data, "from", _string, where),
        _get(data, "to", _string, where),
        _get(data, "by", _choice(By), where, By.AGENTS),
        note=_get(data, "note", _boolean, where, False),
        approves=_get(data, "approves", _boolean, where, False),
        limit=_get(data, "limit", _optional(_integer), where, None),
    )


def _get(
    data: dict,
    key: str,
    read: Callable[[Any, str], T],
    where: str,
    default: Any = _REQUIRED,
) -> T:
    if key not in data:
        if default is _REQUIRED:
            raise InvalidWorkflow(f"{where} needs {key}.")
        return default
    return read(data[key], f"{where}: {key}")


def _object(value: Any, where: str) -> dict:
    if not isinstance(value, dict):
        raise InvalidWorkflow(f"{where} must be an object.")
    return value


def _list(value: Any, where: str) -> list:
    if not isinstance(value, list):
        raise InvalidWorkflow(f"{where} must be a list.")
    return value


def _string(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise InvalidWorkflow(f"{where} must be text.")
    return value


def _integer(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidWorkflow(f"{where} must be a whole number.")
    return value


def _boolean(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise InvalidWorkflow(f"{where} must be true or false.")
    return value


def _optional(read: Callable[[Any, str], T]) -> Callable[[Any, str], T | None]:
    return lambda value, where: None if value is None else read(value, where)


def _choice(kind: type[E]) -> Callable[[Any, str], E]:
    def read(value: Any, where: str) -> E:
        choices = [choice.value for choice in kind]
        if value not in choices:
            raise InvalidWorkflow(
                f"{where} must be {', '.join(choices[:-1])} or {choices[-1]}."
            )
        return kind(value)

    return read
