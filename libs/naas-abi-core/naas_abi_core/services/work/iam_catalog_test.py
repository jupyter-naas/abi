"""The work catalog: the actions and levels of its design, its subjects, and what the built-in roles of a workspace
give in its projects."""

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.catalog import ActionCatalog, CatalogError, ResourceType
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.kernel_catalogs import kernel_catalogs
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness
from naas_abi_core.services.work.iam_catalog import (
    CATALOG,
    DOWNLOAD,
    EVENTS_PREFIX,
    SUBJECT_PREFIX,
    TRANSFER_PREFIX,
    UPLOAD,
)

LEVELS = {
    "ListProjects": "list",
    "GetProject": "read",
    "CreateProject": "admin",
    "UpdateProject": "admin",
    "DeleteProject": "admin",
    "ImportProject": "admin",
    "ListTasks": "list",
    "GetTask": "read",
    "CreateTask": "write",
    "UpdateTask": "write",
    "MoveTask": "write",
    "ArchiveTask": "write",
    "AddNote": "write",
    "AddFile": "write",
    "LinkTasks": "write",
    "StartRun": "write",
    "StopRun": "write",
    "DeleteTask": "admin",
    "ApproveStage": "admin",
    "LandTask": "write",
    "TakeOverWork": "admin",
    "ListWorkflows": "list",
    "GetWorkflow": "read",
    "CreateWorkflow": "admin",
    "UpdateWorkflow": "admin",
    "DeleteWorkflow": "admin",
    "ListSchedules": "list",
    "GetSchedule": "read",
    "CreateSchedule": "admin",
    "UpdateSchedule": "admin",
    "DeleteSchedule": "admin",
    "GetCoordinator": "read",
    "TalkToCoordinator": "write",
    "ConfigureCoordinator": "write",
    "ApproveRequest": "admin",
    "UpdateCoordinatorSettings": "admin",
}


def test_every_action_of_the_design_at_its_level():
    assert {a.name: a.level for a in CATALOG.actions} == LEVELS
    assert (CATALOG.service, CATALOG.version) == ("work", 6)


def test_each_action_names_its_subjects_under_the_prefix():
    subjects = [s for a in CATALOG.actions for s in a.subjects]
    assert all(a.subjects for a in CATALOG.actions)
    assert all(s.startswith(f"{SUBJECT_PREFIX}.") for s in subjects)
    # One action for each operation; the transfer stream is shared by the file operations.
    operations = [
        s
        for s in subjects
        if not s.startswith((f"{TRANSFER_PREFIX}.", f"{EVENTS_PREFIX}."))
    ]
    assert len(operations) == len(set(operations))


def test_a_file_s_bytes_travel_on_the_transfer_stream():
    """`AddFile` uploads (its `write` included) and removes a file; `GetTask` reads a file, a run's events, the task's
    landing, its changes and its review rounds, and never uploads."""
    actions = {a.name: set(a.subjects) for a in CATALOG.actions}
    stream = {
        f"{TRANSFER_PREFIX}.open",
        *(f"{TRANSFER_PREFIX}.*.{step}" for step in ("start", "read", "close")),
    }
    assert actions["AddFile"] == stream | {
        f"{TRANSFER_PREFIX}.*.write",
        f"{SUBJECT_PREFIX}.remove_file",
    }
    events = {
        f"{EVENTS_PREFIX}.open",
        *(f"{EVENTS_PREFIX}.*.{step}" for step in ("start", "read", "close")),
    }
    assert actions["GetTask"] == stream | events | {
        f"{SUBJECT_PREFIX}.{operation}"
        for operation in ("get_task", "get_landing", "get_changes", "list_rounds")
    }
    assert set(actions["MoveTask"]) == {
        f"{SUBJECT_PREFIX}.move_task",
        f"{SUBJECT_PREFIX}.send_back",
    }


def test_land_task_names_every_landing_write_and_nothing_else():
    """Land, retry, reopen and retry, discard and open the pull request again are `LandTask`'s, a write on the
    task: the right to merge into its repository decides (`source_control:Merge`)."""
    [land] = [a for a in CATALOG.actions if a.name == "LandTask"]
    assert land.level == "write"
    assert set(land.subjects) == {
        f"{SUBJECT_PREFIX}.{op}"
        for op in ("land_task", "discard_landing", "open_pull_request")
    }


def test_a_run_s_events_travel_on_their_own_stream_that_only_get_task_names():
    """A reader of the task reads its runs' events; no action uploads on that stream."""
    named = {
        a.name
        for a in CATALOG.actions
        for s in a.subjects
        if s.startswith(EVENTS_PREFIX)
    }
    assert named == {"GetTask"}
    assert not any(
        s.startswith(EVENTS_PREFIX) and s.endswith(".write")
        for a in CATALOG.actions
        for s in a.subjects
    )


def test_a_project_is_a_container_of_a_workspace_and_a_part_of_it():
    project = CATALOG.resource_type("project")
    assert project is not None
    assert (project.container, project.parents, project.parent_roles) == (
        True,
        ("nexus:workspace",),
        True,
    )
    assert CATALOG.container_action("project", "creates").name == "CreateProject"
    assert CATALOG.container_action("project", "deletes").name == "DeleteProject"


def test_a_coordinator_and_a_master_are_personal_and_placed():
    """`coordinator/<person>/<key>` in its project, workspace or organisation; `master/<person>` in its organisation:
    the person of the call owns them, as an agent session's."""
    coordinator = CATALOG.resource_type("coordinator")
    master = CATALOG.resource_type("master")
    settings = CATALOG.resource_type("coordinator_settings")
    assert coordinator is not None and master is not None and settings is not None
    assert (coordinator.id, coordinator.placement, coordinator.personal) == (
        "path",
        "placed",
        True,
    )
    assert (master.id, master.placement, master.personal) == ("opaque", "placed", True)
    assert (settings.id, settings.placement, settings.personal) == (
        "singleton",
        "placed",
        False,
    )
    types = {a.name: set(a.resource_types) for a in CATALOG.actions}
    assert (
        types["GetCoordinator"]
        == types["TalkToCoordinator"]
        == {"coordinator", "master"}
    )
    assert types["ConfigureCoordinator"] == {"coordinator"}
    assert types["ApproveRequest"] == {"coordinator", "master", "project"}
    assert types["UpdateCoordinatorSettings"] == {"coordinator_settings"}


def test_the_kernel_registers_it():
    assert CATALOG in kernel_catalogs()


def test_only_a_container_in_containers_takes_its_parent_roles():
    for resource_type in (
        ResourceType("thing", parent_roles=True),
        ResourceType("box", container=True, parent_roles=True),
        ResourceType("box", container=True, parents=("-",), parent_roles=True),
    ):
        with pytest.raises(CatalogError, match="parent's roles"):
            ActionCatalog(
                "demo",
                1,
                resource_types=(resource_type,),
                actions=(),
            )


def test_the_flag_survives_the_stored_format_and_the_wire():
    from naas_abi_core.services.iam.adapters.iam_nats_codec import (
        catalog_from_pb,
        catalog_to_pb,
    )

    stored = ActionCatalog.from_dict(CATALOG.to_dict(stored=True), stored=True)
    assert stored.resource_type("project").parent_roles is True
    assert stored == CATALOG
    assert catalog_from_pb(catalog_to_pb(CATALOG)) == CATALOG


@pytest.fixture
def h() -> IAMHarness:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    iam._register_catalog(NEXUS)
    iam._register_catalog(CATALOG)
    return IAMHarness(iam)


def _project(h: IAMHarness, ws: str, project_id: str) -> str:
    workspace = h.register(ws)
    with as_service_account("engine"):
        return h.iam.register_container(
            "work", "project", project_id, parent=workspace
        ).name


@pytest.mark.parametrize(
    "role, allowed",
    [
        ("viewer", {"ListTasks", "GetTask", "GetProject", "GetWorkflow"}),
        (
            "member",
            {
                "ListTasks",
                "GetTask",
                "GetProject",
                "GetWorkflow",
                "CreateTask",
                "MoveTask",
                "StartRun",
            },
        ),
        (
            "admin",
            {
                "ListTasks",
                "GetTask",
                "GetProject",
                "GetWorkflow",
                "CreateTask",
                "MoveTask",
                "StartRun",
                "UpdateWorkflow",
                "ApproveStage",
                "CreateProject",
                "DeleteProject",
            },
        ),
    ],
)
def test_the_roles_of_a_workspace_reach_its_projects(h, role, allowed):
    project = _project(h, "ws-1", "7")
    workspace = project.rsplit("/work:project/", 1)[0]
    user = h.user(role)
    h.attach(f"builtin.{role}", user.id, workspace)
    names = {
        "ListTasks": f"{project}/work:task/3",
        "GetTask": f"{project}/work:task/3",
        "GetProject": project,
        "GetWorkflow": f"{workspace}/work:workflow/1",
        "CreateTask": f"{project}/work:task/-",
        "MoveTask": f"{project}/work:task/3",
        "StartRun": f"{project}/work:task/3",
        "UpdateWorkflow": f"{workspace}/work:workflow/1",
        "ApproveStage": f"{project}/work:task/3",
        "CreateProject": f"{workspace}/work:project/8",
        "DeleteProject": project,
    }
    held = {
        action
        for action, name in names.items()
        if h.allowed(f"work:{action}", name, user)
    }
    assert held == allowed


def test_a_role_of_another_workspace_reaches_nothing_in_a_project(h):
    project = _project(h, "ws-1", "7")
    other = h.register("ws-2")
    user = h.user("eve")
    h.attach("builtin.admin", user.id, other)
    assert not h.allowed("work:GetTask", f"{project}/work:task/3", user)
    assert not h.allowed("work:GetProject", project, user)


def test_each_schedule_operation_is_named_by_one_action():
    """The operations of `WorkSchedules`: reads for a Viewer, the rest admin. The two file operations travel on the
    transfer stream: `GetSchedule` names its read subjects, `UpdateSchedule` its upload's too."""
    import inspect

    from naas_abi_core.services.work.WorkPorts import WorkSchedules

    operations = {
        name
        for name, _ in inspect.getmembers(WorkSchedules, inspect.isfunction)
        if not name.startswith("_")
    }
    streamed = {"add_schedule_file", "read_schedule_file"}
    by_subject = {
        s.removeprefix(f"{SUBJECT_PREFIX}."): a
        for a in CATALOG.actions
        for s in a.subjects
        if "schedule" in s
    }
    assert set(by_subject) == operations - streamed
    assert {by_subject[o].level for o in ("list_schedules", "preview_schedule")} == {
        "list"
    }
    assert by_subject["get_schedule"].level == "read"
    assert {
        by_subject[o].level
        for o in operations
        - streamed
        - {"list_schedules", "preview_schedule", "get_schedule"}
    } == {"admin"}
    actions = {a.name: a for a in CATALOG.actions}
    assert set(DOWNLOAD) <= set(actions["GetSchedule"].subjects)
    assert not any(s.endswith(".write") for s in actions["GetSchedule"].subjects)
    assert set(UPLOAD) <= set(actions["UpdateSchedule"].subjects)
