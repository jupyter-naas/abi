"""The routes of the work API that a Master calls with `master_api`, which the work API dispatcher of the Masters serves
in process (`host/work_api.py`). Each write, and the read of a task, is the web app's own route, at the same method and
path (`/api/work` and the path of its router); the board, the projects and this list are the dispatcher's own reads,
over every workspace of the organisation (`web` False). The Master's brief names the ones it needs, and
`GET /api/work/routes` lists them all: a test checks each against the dispatcher, and the web app's API against this
table.

A PATCH changes only the fields its route names: a body that names another is refused, with the route that does what
it asked for (`unknown_fields`), never answered 200 with nothing changed."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class ApiRoute:
    """A route of the work API: its method, its path (`{...}` for each id, named as the web app's API names it) and
    what it does, with its body's fields (`?`: optional)."""

    method: str
    path: str
    does: str
    web: bool = True  # the web app's API serves it too

    @property
    def line(self) -> str:
        return f"{self.method} {self.path}: {self.does}"


ROUTES = (
    ApiRoute("GET", "/api/work/routes", "these routes", web=False),
    ApiRoute(
        "GET",
        "/api/work/board",
        "every task of the board, the projects, each task's agent sessions and your open waits",
        web=False,
    ),
    ApiRoute("GET", "/api/work/projects", "the projects, with their ids", web=False),
    ApiRoute(
        "GET",
        "/api/work/tasks/{task_id}",
        "a task, with its notes, its runs, its branch and its landing",
    ),
    ApiRoute(
        "POST",
        "/api/work/projects/{project_id}/tasks",
        "create a task in the project: {title, description?, stage?, links?}",
    ),
    ApiRoute(
        "PATCH",
        "/api/work/tasks/{task_id}",
        "change a task's text: {title?, description?, links?, summary?, versions?}; never its column",
    ),
    ApiRoute("POST", "/api/work/tasks/{task_id}/notes", "add a note: {body}"),
    ApiRoute(
        "POST",
        "/api/work/tasks/{task_id}/move",
        "move a task to a column: {stage, before?}; into the column that lands, with landing on, it lands",
    ),
    ApiRoute(
        "POST",
        "/api/work/tasks/{task_id}/approve",
        "approve the gate a task waits at: {stage?}",
    ),
    ApiRoute(
        "POST",
        "/api/work/tasks/{task_id}/land",
        "land a task now, or retry its landing: {reopen?}",
    ),
    ApiRoute("POST", "/api/work/tasks/{task_id}/archive", "archive a task"),
    ApiRoute(
        "POST", "/api/work/tasks/{task_id}/unarchive", "bring an archived task back"
    ),
    ApiRoute(
        "POST",
        "/api/work/tasks/{task_id}/links",
        "link a task to another: {other_id, kind?}",
    ),
    ApiRoute("DELETE", "/api/work/tasks/{task_id}/links/{other_id}", "remove a link"),
    ApiRoute(
        "POST",
        "/api/work/tasks/{task_id}/runs",
        "start a run of one of the task's column's agents: {agent}",
    ),
    ApiRoute("POST", "/api/work/tasks/{task_id}/runs/{run_id}/stop", "stop a run"),
)

# What a PATCH body may name by mistake, and the route that does it.
ELSEWHERE = {
    "stage": 'POST /api/work/tasks/{task_id}/move with {"stage": ...}',
    "column": 'POST /api/work/tasks/{task_id}/move with {"stage": ...}',
    "archived": "POST /api/work/tasks/{task_id}/archive, or .../unarchive",
    "agent": 'POST /api/work/tasks/{task_id}/runs with {"agent": ...}',
    "note": 'POST /api/work/tasks/{task_id}/notes with {"body": ...}',
    "notes": 'POST /api/work/tasks/{task_id}/notes with {"body": ...}',
    "project_id": "a new task in that project, POST /api/work/projects/{project_id}/tasks",
}


def unknown_fields(
    route: str, fields: Iterable[str], known: Iterable[str]
) -> str | None:
    """The refusal of a PATCH on `route` whose body names `fields`, when one of them is not among those it changes
    (`known`); None when all are. It names each such field, the route that does what it asks for when there is one,
    and the fields the route changes."""
    allowed = tuple(known)
    unknown = sorted(f for f in fields if f not in allowed)
    if not unknown:
        return None
    named = ", ".join(f"`{f}`" for f in unknown)
    hints = [f"for `{f}`, use {ELSEWHERE[f]}" for f in unknown if f in ELSEWHERE]
    text = (
        f"PATCH {route} doesn't change {named}: it changes only {', '.join(allowed)}."
    )
    if hints:
        said = "; ".join(hints)
        text += f" {said[0].upper()}{said[1:]}."
    return text
