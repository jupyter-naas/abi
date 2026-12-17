"""The Master's requests and results as JSON: for `master.*`, the web app's routes and the board snapshot."""

from datetime import datetime
from typing import Any

from naas_abi_core.services.work.actor import actor_json
from naas_abi_core.services.work.master.domain.models import (
    ApiAction,
    ApiReply,
    GitAction,
    GitResult,
    MasterKey,
    MasterRequest,
    Outcome,
    Place,
)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def place_json(place: Place) -> dict[str, Any]:
    return {
        "project_id": place.project_id,
        "task_id": place.task_id,
        "label": place.label,
    }


def outcome_json(outcome: Outcome, output: bool = True) -> dict[str, Any]:
    return {
        **(
            {"output": outcome.output}
            if output
            else {"has_output": bool(outcome.output) or outcome.output_omitted}
        ),
        "status": outcome.status,
        "code": outcome.code,
        "error": outcome.error,
        "failed": outcome.failed,
    }


def request_json(request: MasterRequest, output: bool = True) -> dict[str, Any]:
    """Without `output`, an approved request's output is left out (it can be long): the board snapshot's log."""
    action = request.action
    return {
        "id": request.id,
        "kind": request.kind.value,
        "why": request.why,
        "created_at": request.created_at.isoformat(),
        "expires_at": request.expires_at.isoformat(),
        "state": request.state.value,
        "comment": request.comment,
        "decided_at": _iso(request.decided_at),
        "decided_by": actor_json(request.decided_by),  # who approved or denied it
        "finished_at": _iso(request.finished_at),
        # Exactly what runs once approved.
        "api": {"method": action.method, "path": action.path, "body": action.body}
        if isinstance(action, ApiAction)
        else None,
        "git": {**place_json(action.place), "argv": list(action.argv)}
        if isinstance(action, GitAction)
        else None,
        "outcome": outcome_json(request.outcome, output) if request.outcome else None,
        # Which Master asked: the owner's, or a coordinator's, named as its coordinator.
        "master": master_json(request.master, request.master_label),
    }


def master_json(key: MasterKey, label: str | None) -> dict[str, Any]:
    """A Master as the web app names it: `{kind, id, person, label}`, the label None for a person's own."""
    return {
        "kind": key.kind.value,
        "id": key.id,
        "person": key.person,
        "label": None if key.personal else label,
    }


def reply_json(reply: ApiReply) -> dict[str, Any]:
    return {"status": reply.status, "body": reply.body, "truncated": reply.truncated}


def git_json(result: GitResult) -> dict[str, Any]:
    return {
        "code": result.code,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "truncated": result.truncated,
        "timed_out": result.timed_out,
    }
