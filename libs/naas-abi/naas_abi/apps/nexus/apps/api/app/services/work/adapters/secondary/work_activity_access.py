"""Who may read a work change in the workspace's activity: the work service's own checks.

A change is kept for a reader who may use the feature ``work`` in the workspace and:

- ``work_project`` (a project's id): ``work:GetProject`` on the project;
- ``work_task`` (``<project id>/<task id>``, the project the task was stored in when
  the route recorded it): ``work:ListTasks`` on the task in that project, as the board
  lists it;
- ``work_workflow`` (a workflow's id, which counts per workspace): ``work:GetWorkflow``
  on the workflow of this workspace;
- ``work_schedule`` (``<project id>/<schedule id>``, the project the schedule was
  stored in when the route recorded it): ``work:GetSchedule`` on the schedule in that
  project, as a read of the schedule checks it;
- ``work_coordinator`` (``<person>/<kind>:<id>``: a project of this workspace, this
  workspace, or its organisation): ``work:GetCoordinator`` on that person's coordinator
  in its place, which its person alone holds;
- ``work_master`` (``<person>``): ``work:GetCoordinator`` on that person's Master in the
  workspace's organisation, its person alone;
- ``work_coordinator_settings`` (``-``): ``work:UpdateCoordinatorSettings`` on the
  organisation's Settings › Coordinators, as their page reads them.

A workspace in no organisation has none of the last three.

A project is the IAM container IAM registered for it: one registered in another
workspace gives nothing. A deleted project's container is gone: its name is built
in this workspace, as the work service builds it, so the changes of a deleted project
stay readable to whoever may still read the workspace's projects. An id that is not a
number gives nothing. The decisions are IAM's, for the reader's call; none reads the
work service, so a change shows while the service is unavailable.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import authz, runtime
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.port import (
    WORK_COORDINATOR,
    WORK_COORDINATOR_SETTINGS,
    WORK_MASTER,
    WORK_PROJECT,
    WORK_SCHEDULE,
    WORK_TASK,
    WORK_WORKFLOW,
)
from naas_abi_core.engine.call_context import use_call_context
from naas_abi_core.services.iam.names import (
    container_name,
    parent_of,
    parse_container,
    resource_name,
)
from naas_abi_core.services.work.iam_catalog import (
    COORDINATOR,
    COORDINATOR_SETTINGS,
    MASTER,
    PROJECT,
    SCHEDULE,
    SERVICE,
    TASK,
    WORKFLOW,
)
from starlette.concurrency import run_in_threadpool

FEATURE = "work"
TYPES = (
    WORK_PROJECT,
    WORK_TASK,
    WORK_WORKFLOW,
    WORK_SCHEDULE,
    WORK_COORDINATOR,
    WORK_MASTER,
    WORK_COORDINATOR_SETTINGS,
)
_ACTION = {
    WORK_PROJECT: f"{SERVICE}:GetProject",
    WORK_TASK: f"{SERVICE}:ListTasks",
    WORK_WORKFLOW: f"{SERVICE}:GetWorkflow",
    WORK_SCHEDULE: f"{SERVICE}:GetSchedule",
    WORK_COORDINATOR: f"{SERVICE}:GetCoordinator",
    WORK_MASTER: f"{SERVICE}:GetCoordinator",
    WORK_COORDINATOR_SETTINGS: f"{SERVICE}:UpdateCoordinatorSettings",
}
ORGANISATION_STEP = ("nexus", "organization")
# The type of the item a ``<project id>/<item id>`` change names.
_IN_PROJECT = {WORK_TASK: TASK, WORK_SCHEDULE: SCHEDULE}


def _number(value: str) -> str | None:
    return value if value.isascii() and value.isdigit() else None


def _project(iam: Any, workspace: str, project_id: str) -> str | None:
    """The project's IAM container in ``workspace``; None for one of another workspace."""
    found = iam.container(SERVICE, PROJECT, project_id)
    if found is None:
        return container_name(SERVICE, PROJECT, project_id, parent=workspace)
    return found if found.startswith(workspace + "/") else None


def _organisation(workspace: str) -> tuple[str, str] | None:
    """The workspace's organisation: its container and its id; None for a workspace in
    none."""
    organisation = parent_of(workspace)
    steps = parse_container(organisation)
    if not steps or (steps[-1].service, steps[-1].type) != ORGANISATION_STEP:
        return None
    return organisation, steps[-1].value  # decoded, as the service's keys hold it


def _coordinator(iam: Any, workspace: str, resource_id: str) -> str | None:
    """A person's coordinator, ``<person>/<kind>:<id>``, in its place: a project of this
    workspace, this workspace, or its organisation."""
    person, sep, key = resource_id.partition("/")
    kind, colon, ident = key.partition(":")
    if not person or not sep or not colon or not ident:
        return None
    if kind == "project":
        project = _number(ident)
        place = _project(iam, workspace, project) if project else None
    elif kind == "workspace":
        steps = parse_container(workspace)
        place = workspace if steps and steps[-1].value == ident else None
    elif kind == "organisation":
        found = _organisation(workspace)
        place = found[0] if found is not None and found[1] == ident else None
    else:
        return None
    if place is None:
        return None
    return resource_name(SERVICE, COORDINATOR, [person, key], kind="path", container=place)


def _name(iam: Any, resource_type: str, workspace: str, resource_id: str) -> str | None:
    """The IAM resource of a change's resource, in ``workspace``; None for an id that
    names none there."""
    if resource_type == WORK_COORDINATOR:
        return _coordinator(iam, workspace, resource_id)
    if resource_type in (WORK_MASTER, WORK_COORDINATOR_SETTINGS):
        found = _organisation(workspace)
        if found is None or not resource_id or "/" in resource_id:
            return None
        if resource_type == WORK_MASTER:
            return resource_name(SERVICE, MASTER, resource_id, container=found[0])
        if resource_id != "-":
            return None
        return resource_name(SERVICE, COORDINATOR_SETTINGS, "-", container=found[0])
    if resource_type == WORK_PROJECT:
        project = _number(resource_id)
        return _project(iam, workspace, project) if project else None
    if resource_type in _IN_PROJECT:
        project_part, sep, item_part = resource_id.partition("/")
        project, item = _number(project_part), _number(item_part)
        if not sep or project is None or item is None:
            return None
        container = _project(iam, workspace, project)
        kind = _IN_PROJECT[resource_type]
        return resource_name(SERVICE, kind, item, container=container) if container else None
    if resource_type == WORK_WORKFLOW:
        workflow = _number(resource_id)
        return resource_name(SERVICE, WORKFLOW, workflow, container=workspace) if workflow else None
    return None


async def readable(
    resource_type: str, user: Any, workspace_id: str, resource_ids: Iterable[str]
) -> set[str]:
    """The ids of ``resource_type`` the user may read in the workspace's activity."""
    ids = set(resource_ids)
    if resource_type not in TYPES or not ids:
        return set()
    workspace = await authz.AUTHZ.container_of(workspace_id)
    if workspace is None:
        return set()
    if not await authz.AUTHZ.allowed("UseFeature", user=user, workspace=workspace_id, id=FEATURE):
        return set()
    ctx = authz.AUTHZ.context(user)

    def run() -> set[str]:
        iam = runtime.iam()
        with use_call_context(ctx):
            names: dict[str, set[str]] = {}
            for one in ids:
                name = _name(iam, resource_type, workspace, one)
                if name is not None:
                    names.setdefault(name, set()).add(one)
            if not names:
                return set()
            allowed = iam.filter(_ACTION[resource_type], list(names)).allowed
        return {one for name in allowed for one in names.get(name, ())}

    return await run_in_threadpool(run)
