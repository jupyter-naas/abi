"""Which resources of a workspace a member may read: each service's own check.

A change is shown to whoever may read the resource it names, decided as the
resource's own pages decide it:

- graph: the ``graph`` feature, then the kernel's ``triple_store:Query`` on the graph;
- ontology: ``ListOntologies`` (the dictionary its entities are read in);
- dataset (``<namespace>/<name>``): ``GetDataset`` on it and its namespace, within the
  workspace's offer;
- slides, documents, sheets: the feature, then ``GetProject`` on the project;
- file (a path in Workspace Files): ``GetFile`` on the path;
- app: ``GetAppProject``; orchestration (``<module>/<name>``): what the workspace's
  Orchestrations page lists for the user;
- work_project, work_task, work_workflow, work_schedule: the feature ``work``, then
  the work service's ``GetProject``, ``ListTasks`` (on the task's stored project),
  ``GetWorkflow`` and ``GetSchedule`` (on the schedule's stored project); and
  work_coordinator, work_master, work_coordinator_settings: ``GetCoordinator`` on the
  person's own coordinator or Master (its person alone), ``UpdateCoordinatorSettings``
  on the organisation's settings (``services/work``'s ``work_activity_access``).

A type it does not know is never shown.
"""

from __future__ import annotations

from collections.abc import Iterable
from types import SimpleNamespace
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import TYPE_OF
from naas_abi.apps.nexus.apps.api.app.services.iam.names import nexus_resource
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity import port
from starlette.concurrency import run_in_threadpool


async def _whole(action: str, user: Any, workspace_id: str, ids: set[str]) -> set[str]:
    """All of ``ids`` when the workspace-wide ``action`` is allowed, else none."""
    if await authz.allowed(action, user=user, workspace=workspace_id, id="-"):
        return ids
    return set()


async def _graphs(user: Any, workspace_id: str, ids: set[str]) -> set[str]:
    from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary import graph_iam

    if not await authz.allowed("UseFeature", user=user, workspace=workspace_id, id="graph"):
        return set()
    return await run_in_threadpool(graph_iam.allowed, "Query", ids, user=user)


async def _datasets(user: Any, workspace_id: str, ids: set[str]) -> set[str]:
    from naas_abi.apps.nexus.apps.api.app.services.datasets.access import require_datasets

    found: set[str] = set()
    for one in ids:
        namespace, sep, name = one.partition("/")
        if not sep or not namespace or not name:
            continue
        try:
            await require_datasets(
                "GetDataset", [(namespace, name)], user=user, workspace_id=workspace_id
            )
        except authz.AuthzDenied:
            continue
        found.add(one)
    return found


async def _projects(kind: str, user: Any, workspace_id: str, ids: set[str]) -> set[str]:
    from naas_abi.apps.nexus.apps.api.app.services.iam.office_guards import readable_projects

    if not await authz.allowed("UseFeature", user=user, workspace=workspace_id, id=kind):
        return set()
    projects = [SimpleNamespace(slug=one) for one in sorted(ids)]
    kept = await readable_projects(projects, kind=kind, workspace_id=workspace_id, user=user)
    return {project.slug for project in kept}


async def _files(user: Any, workspace_id: str, ids: set[str]) -> set[str]:
    container = await authz.AUTHZ.container_of(workspace_id)
    if container is None:
        return set()
    if not await authz.allowed("UseFeature", user=user, workspace=workspace_id, id="files"):
        return set()
    paths = sorted(ids)
    kept = await authz.filter_allowed(
        "GetFile",
        paths,
        user=user,
        resource_of=lambda path: nexus_resource(
            TYPE_OF["GetFile"],
            container=container,
            id=("workspace", *[s for s in path.split("/") if s]),
        ),
    )
    return set(kept)


async def _orchestrations(user: Any, workspace_id: str, ids: set[str]) -> set[str]:
    from naas_abi.apps.nexus.apps.api.app.services.orchestrations.adapters.primary.orchestrations__primary_adapter__FastAPI import (  # noqa: E501
        visible_orchestrations,
    )

    return ids & await visible_orchestrations(user, workspace_id)


class IamReadAccess(port.ReadAccessPort):
    async def readable(
        self, user: Any, workspace_id: str, resource_type: str, resource_ids: Iterable[str]
    ) -> set[str]:
        ids = set(resource_ids)
        if not ids:
            return set()
        if resource_type == port.GRAPH:
            return await _graphs(user, workspace_id, ids)
        if resource_type == port.ONTOLOGY:
            return await _whole("ListOntologies", user, workspace_id, ids)
        if resource_type == port.DATASET:
            return await _datasets(user, workspace_id, ids)
        if resource_type in (port.SLIDES, port.DOCUMENTS, port.SHEETS):
            return await _projects(resource_type, user, workspace_id, ids)
        if resource_type == port.FILE:
            return await _files(user, workspace_id, ids)
        if resource_type == port.APP:
            return await authz.allowed_ids(
                "GetAppProject", user=user, workspace=workspace_id, ids=ids
            )
        if resource_type == port.ORCHESTRATION:
            return await _orchestrations(user, workspace_id, ids)
        if resource_type in (
            port.WORK_PROJECT,
            port.WORK_TASK,
            port.WORK_WORKFLOW,
            port.WORK_SCHEDULE,
            port.WORK_COORDINATOR,
            port.WORK_MASTER,
            port.WORK_COORDINATOR_SETTINGS,
        ):
            from naas_abi.apps.nexus.apps.api.app.services.work.adapters.secondary import (
                work_activity_access,
            )

            return await work_activity_access.readable(resource_type, user, workspace_id, ids)
        return set()
