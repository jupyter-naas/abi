"""A workspace that caps the work service at ``read`` (``access_levels.statements``): its admins too can no longer
change anything through the work service, and every read still works."""

from __future__ import annotations

import time
from collections.abc import Iterator

import pytest
from naas_abi.apps.nexus.apps.api.app.services.iam import access_levels as levels
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.iam_catalog import CATALOG
from naas_abi_core.services.work.store.change_events import OutboxChangeEvents
from naas_abi_core.services.work.store.documents import NAMESPACE, WorkStore
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewTask,
    ProjectChanges,
    TaskChanges,
)
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"


def _wait_for(condition, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


@pytest.fixture
def h() -> IAMHarness:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    iam._register_catalog(NEXUS)
    iam._register_catalog(CATALOG)
    return IAMHarness(iam)


@pytest.fixture
def work(h, tmp_path) -> Iterator[WorkService]:
    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    store = WorkStore(
        DocumentService._for_engine(adapter).for_namespace(NAMESPACE),
        OutboxChangeEvents(),
    )
    objects = ObjectStorageService(
        ObjectStorageSecondaryAdapterFS(str(tmp_path / "objects"))
    )
    host = WorkHost(store, objects, lease_seconds=1.0)
    service = WorkService(host)
    service.set_services(IEngine.Services(iam=h.iam))
    host.start()
    _wait_for(lambda: host.serving)
    try:
        yield service
    finally:
        host.stop()
        adapter.close()


def test_a_read_cap_refuses_every_write_of_an_admin_and_allows_every_read(h, work):
    workspace = h.register(WS)
    admin = h.user("ada")
    h.attach("builtin.admin", admin.id, workspace)
    with h.as_(admin):
        project = work.create_project(WS, NewProject("web"))
        task = work.create_task(project.id, NewTask("Fix the login", stage="qa"))
        other = work.create_task(project.id, NewTask("Write the spec"))
        added = work.add_file(task.id, "spec.md", "text/markdown", b"# Spec")
        work.link_tasks(task.id, other.id)
        standard = next(w for w in work.list_workflows(WS) if w.default)

    with as_service_account("engine"):
        cap = h.iam.create_policy(
            "Work read only",
            {
                "version": "2026-10-13",
                "statements": levels.statements({"service:work": "read"}, "cap"),
            },
        )
        h.iam.attach_policy(cap.id, admin.id, workspace)

    writes = {
        "create_project": lambda: work.create_project(WS, NewProject("api")),
        "update_project": lambda: work.update_project(
            project.id, ProjectChanges(name="site")
        ),
        "delete_project": lambda: work.delete_project(project.id),
        "create_task": lambda: work.create_task(project.id, NewTask("New")),
        "update_task": lambda: work.update_task(task.id, TaskChanges(title="Other")),
        "move_task": lambda: work.move_task(other.id, "ready"),
        "archive_task": lambda: work.archive_task(task.id),
        "unarchive_task": lambda: work.unarchive_task(task.id),
        "delete_task": lambda: work.delete_task(other.id),
        "add_note": lambda: work.add_note(task.id, "Seen."),
        "add_file": lambda: work.add_file(task.id, "b.txt", "text/plain", b"b"),
        "link_tasks": lambda: work.link_tasks(other.id, task.id),
        "unlink_tasks": lambda: work.unlink_tasks(task.id, other.id),
        "remove_file": lambda: work.remove_file(task.id, added.id),
        "approve_stage": lambda: work.approve_stage(task.id),
        "start_run": lambda: work.start_run(other.id, "scoping"),
        "stop_run": lambda: work.stop_run(task.id, "r1"),
        "create_workflow": lambda: work.create_workflow(WS, "Light"),
        "update_workflow": lambda: work.update_workflow(
            WS, standard.id, standard.definition, standard.version
        ),
        "set_default_workflow": lambda: work.set_default_workflow(WS, standard.id),
        "delete_workflow": lambda: work.delete_workflow(WS, standard.id),
    }
    refused = []
    with h.as_(admin):
        for name, write in writes.items():
            try:
                write()
            except PermissionDeniedError:
                refused.append(name)
        assert refused == list(writes)

        assert [p.id for p in work.list_projects(WS)] == [project.id]
        assert work.get_project(project.id).name == "web"
        assert {t.id for t in work.board(WS).tasks} == {task.id, other.id}
        detail = work.get_task(task.id)
        assert [link.other_id for link in detail.links] == [other.id]
        assert work.read_file(task.id, added.id).data == b"# Spec"
        assert standard.id in [w.id for w in work.list_workflows(WS)]
        assert work.get_workflow(WS, standard.id).id == standard.id


@pytest.mark.parametrize("level", ["read", "write"])
def test_the_work_tests_over_nats_cap_work_as_nexus_does(level):
    """The NATS tests of the work service write the cap themselves (``work/tests/caps.py``): it is Nexus's."""
    from naas_abi_core.services.work.tests.caps import cap_statements

    nexus = levels.statements({"service:work": level}, "cap")
    assert [
        {key: s[key] for key in ("effect", "actions", "resources")} for s in nexus
    ] == [
        {key: s[key] for key in ("effect", "actions", "resources")}
        for s in cap_statements(level)
    ]
