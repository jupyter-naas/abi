"""The work API as the Masters and the coordinators call it in process (`master.ApiDispatcher`): the operations of
the `Work` service for one organisation, with the replies of HTTP routes.

**Who calls.** A call with `as_actor` (a write a person approved) runs for that person, as the API runs a person's
click (`api` on behalf of them): IAM checks the person's rights. A call without it (a Master's or a coordinator's own
read) runs as the call's own context: the agent's account for its person when the host made it so.

**The routes.** The routes the agents read, over every workspace of the organisation: `GET /api/work/board` (the
tasks, the projects, the agent sessions of each task, and the open waits of the caller's person on those tasks), `GET /api/work/projects`, and
`GET /api/work/tasks/{id}`, and `GET /api/work/routes` (the routes it serves, `api_routes.ROUTES`). The task writes the
web app makes: `POST /api/work/projects/{id}/tasks`, `PATCH /api/work/tasks/{id}`, `POST /api/work/tasks/{id}/notes`,
`.../move`, `.../approve`, `.../land`, `.../archive`, `.../unarchive`, `.../links`, `DELETE .../links/{other}`,
`POST .../runs`, `POST .../runs/{run}/stop`. Any other route is 404. A PATCH whose body names a field it doesn't change
(a `stage`, which a move changes) is refused (422), naming the route that does it: never 200 with nothing changed. A task or a project of another organisation is 404 too, also when the body names it (a link's `other_id`, a
move's `before`): nothing is written then. A task's `links` are URLs, not tasks.

The `Work` service is sync and runs its operations on the host's loop: each call here runs in a worker thread, so the
loop that awaits it keeps serving.
"""

from __future__ import annotations

import asyncio
import contextvars
import dataclasses
import re
from collections.abc import Callable, Sequence
from datetime import datetime
from enum import Enum
from typing import Any

from naas_abi_core.engine.call_context import (
    call_subject,
    current_call_context,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.api_routes import ROUTES, unknown_fields
from naas_abi_core.services.work.master.domain.models import ApiReply
from naas_abi_core.services.work.master.domain.routes import check_route, route_of
from naas_abi_core.services.work.WorkPorts import (
    NewTask,
    TaskChanges,
    WorkBusy,
    WorkConflict,
    WorkError,
    WorkInvalid,
    WorkNotFound,
    WorkUnavailable,
)

TASK = re.compile(r"^/api/work/tasks/(\d+)(?:/(\w+)(?:/([\w-]+)(?:/(\w+))?)?)?\Z")
PROJECT_TASKS = re.compile(r"^/api/work/projects/(\d+)/tasks\Z")
NOT_HERE = "No such route of the work API here: GET /api/work/routes lists the routes you may call."
# The fields a PATCH of a task changes.
TASK_FIELDS = ("title", "description", "links", "summary", "versions")


class WorkApiDispatcher:
    """`master.ApiDispatcher` over `work` (the `Work` service) for one organisation. `workspaces()`: the organisation's
    workspaces (sync, read in the worker thread). `waits()`: the organisation's open waits (`waits.Wait`, sync); none
    without it. The board gives only those of the caller's person."""

    def __init__(
        self,
        work: Any,
        organisation: str,
        workspaces: Callable[[], Sequence[str]],
        waits: Callable[[], Sequence[Any]] | None = None,
    ) -> None:
        self._work = work
        self._organisation = organisation
        self._workspaces = workspaces
        self._waits = waits

    async def call(
        self, method: str, path: str, body: Any = None, as_actor: Actor | None = None
    ) -> ApiReply:
        try:
            method, path = check_route(method, path)
        except ValueError as refused:
            return ApiReply(400, {"detail": str(refused)})
        context = current_call_context()
        if as_actor is not None:
            context = dataclasses.replace(
                context,
                principal=service_account("api"),
                on_behalf_of=user(as_actor.id),
                delegated_token=None,
            )
        copied = contextvars.copy_context()

        def run() -> ApiReply:
            with use_call_context(context):
                return self._reply(method, route_of(path), body)

        return await asyncio.to_thread(copied.run, run)

    def _reply(self, method: str, route: str, body: Any) -> ApiReply:
        try:
            result = self._route(method, route, body if isinstance(body, dict) else {})
        except WorkNotFound as missing:
            return ApiReply(404, {"detail": str(missing)})
        except (WorkConflict, WorkBusy) as changed:
            return ApiReply(409, {"detail": str(changed)})
        except WorkInvalid as refused:
            return ApiReply(422, {"detail": str(refused)})
        except PermissionDeniedError as denied:
            return ApiReply(403, {"detail": str(denied)})
        except WorkUnavailable as unavailable:
            return ApiReply(503, {"detail": str(unavailable)})
        except (WorkError, KeyError, TypeError, ValueError) as refused:
            return ApiReply(400, {"detail": str(refused)})
        if result is None:
            return ApiReply(204, None)
        return ApiReply(200, _json(result))

    def _route(self, method: str, route: str, body: dict[str, Any]) -> Any:
        work = self._work
        if method == "GET" and route == "/api/work/board":
            return self._board()
        if method == "GET" and route == "/api/work/projects":
            return {"projects": self._projects()}
        if method == "GET" and route == "/api/work/routes":
            return {
                "routes": [
                    {"method": r.method, "path": r.path, "does": r.does} for r in ROUTES
                ]
            }
        if (found := PROJECT_TASKS.match(route)) is not None and method == "POST":
            project_id = int(found.group(1))
            self._in_organisation(work.get_project(project_id).workspace_id)
            return work.create_task(
                project_id,
                NewTask(
                    title=str(body["title"]),
                    description=str(body.get("description") or ""),
                    stage=body.get("stage"),
                    links=tuple(body.get("links") or ()),
                    idempotency_key=body.get("idempotency_key"),
                ),
            )
        found = TASK.match(route)
        if found is None:
            raise WorkNotFound(NOT_HERE)
        task_id = int(found.group(1))
        what, other, verb = found.group(2), found.group(3), found.group(4)
        detail = work.get_task(task_id)
        self._in_organisation(detail.task.workspace_id)
        if what is None and method == "GET":
            return detail
        if what is None and method == "PATCH":
            refused = unknown_fields("/api/work/tasks/{task_id}", body, TASK_FIELDS)
            if refused is not None:
                raise WorkInvalid(refused)
            return work.update_task(
                task_id,
                TaskChanges(
                    title=body.get("title"),
                    description=body.get("description"),
                    links=tuple(body["links"]) if "links" in body else None,
                    summary=body.get("summary"),
                    versions=body.get("versions"),
                ),
            )
        if method != "POST" and not (method == "DELETE" and what == "links"):
            raise WorkNotFound(NOT_HERE)
        if what == "notes" and other is None:
            return work.add_note(task_id, str(body["body"]))
        if what == "move" and other is None:
            before = body.get("before")
            if before is not None:
                before = int(before)
                self._task_in_organisation(before)
            return work.move_task(
                task_id, str(body.get("stage") or body["column"]), before
            )
        if what == "approve" and other is None:
            return work.approve_stage(task_id, body.get("stage"))
        if what == "land" and other is None:
            return work.land_task(task_id, bool(body.get("reopen", False)))
        if what == "archive" and other is None:
            return work.archive_task(task_id)
        if what == "unarchive" and other is None:
            return work.unarchive_task(task_id)
        if what == "links" and method == "POST" and other is None:
            other_id = int(body["other_id"])
            self._task_in_organisation(other_id)
            return work.link_tasks(task_id, other_id, str(body.get("kind") or "starts"))
        if what == "links" and method == "DELETE" and other is not None:
            self._task_in_organisation(int(other))
            work.unlink_tasks(task_id, int(other))
            return None
        if what == "runs" and other is None:
            return work.start_run(task_id, str(body["agent"]))
        if what == "runs" and other is not None and verb == "stop":
            return work.stop_run(task_id, other)
        raise WorkNotFound(NOT_HERE)

    def _in_organisation(self, workspace_id: str) -> None:
        if workspace_id not in self._workspaces():
            raise WorkNotFound(NOT_HERE)

    def _task_in_organisation(self, task_id: int) -> None:
        """WorkNotFound for a task of another organisation, or one the caller may not read."""
        self._in_organisation(self._work.get_task(task_id).task.workspace_id)

    def _projects(self) -> list[dict[str, Any]]:
        projects: list[dict[str, Any]] = []
        for workspace in self._workspaces():
            for project in self._work.list_projects(workspace):
                projects.append(
                    {
                        "id": project.id,
                        "name": project.name,
                        "workspace_id": project.workspace_id,
                    }
                )
        return projects

    def _board(self) -> dict[str, Any]:
        tasks: list[Any] = []
        sessions: dict[str, list[Any]] = {}
        for workspace in self._workspaces():
            board = self._work.board(workspace)
            for task, state in zip(board.tasks, board.states, strict=True):
                tasks.append(
                    {
                        **_json(task),
                        "held": state.held,
                        "after": list(state.after),
                        "after_hold": state.after_hold,
                    }
                )
                sessions[str(task.id)] = [_json(run) for run in state.runs]
        return {
            "tasks": tasks,
            "projects": self._projects(),
            "sessions": sessions,
            "waits": [
                _json(wait) for wait in self._own_waits({t["id"] for t in tasks})
            ],
        }

    def _own_waits(self, tasks: set[int]) -> list[Any]:
        """The open waits of the caller's person (the person a Master or a coordinator acts for) on the tasks the board
        read gave: never another person's, also on a task the person sees."""
        if self._waits is None:
            return []
        person = call_subject()
        return [
            wait
            for wait in self._waits()
            if wait.task_id in tasks and person is not None and wait.person == person
        ]


def _json(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            f.name: _json(getattr(value, f.name)) for f in dataclasses.fields(value)
        }
    if isinstance(value, dict):
        return {str(k): _json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json(v) for v in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    return value
