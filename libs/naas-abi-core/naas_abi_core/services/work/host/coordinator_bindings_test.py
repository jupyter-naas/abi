"""The bindings of coordinators and Masters to the platform: the right each request step needs, the offer of the
organisation's workspaces, and secrets that never give a value."""

from types import SimpleNamespace

import pytest

from naas_abi_core.services.work.coordinators.domain.models import (
    InvalidRequest,
    Recipe,
)
from naas_abi_core.services.work.coordinators.domain.secret_models import SecretsScope
from naas_abi_core.services.work.host.coordinator_bindings import (
    IamRequestApprovers,
    NamedCoordinatorSecrets,
    OfferCoordinatorModels,
    OfferMasterModels,
    step_action,
)
from naas_abi_core.services.work.master.domain.models import (
    InvalidRequest as MasterInvalid,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_offered_models import (
    InMemoryOfferedModels,
)
from naas_abi_core.services.work.runs.domain.models import OfferedModel

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("step", "action"),
    [
        ("land", "work:LandTask"),
        ("move:review", "work:MoveTask"),
        ("lift-hold", "work:StartRun"),
        ("landing:on", "work:LandTask"),
        ("landing:off", "work:LandTask"),
        ("master", None),
        ("api:POST /api/work/tasks/4/notes", "work:AddNote"),
        ("api:POST /api/work/tasks/4/move", "work:MoveTask"),
        ("api:POST /api/work/projects/2/tasks", "work:CreateTask"),
        ("api:DELETE /api/work/tasks/4/links/5", "work:LinkTasks"),
        ("api:POST /api/work/tasks/4/runs/r1/stop", "work:StopRun"),
        ("api:PATCH /api/work/tasks/4", "work:UpdateTask"),
        ("git:push", "work:LandTask"),
        ("api:POST /api/work/tasks/4/land", "work:LandTask"),
        ("api:POST /api/work/tasks/4/landing/discard", "work:LandTask"),
        ("api:POST /api/work/tasks/4/pull-request", "work:LandTask"),
    ],
)
def test_each_step_needs_its_right(step, action):
    assert step_action(step) == action


def test_each_write_route_a_master_calls_needs_its_own_right():
    """Each write of `api_routes.ROUTES`, by its method and path, needs the work action of the web app's route that does
    the same (a landing, `work:LandTask`), never only the right to change a task: a new route without its action
    fails here."""
    from naas_abi_core.services.work.api_routes import ROUTES

    expected = {
        ("POST", "/api/work/projects/{project_id}/tasks"): "work:CreateTask",
        ("PATCH", "/api/work/tasks/{task_id}"): "work:UpdateTask",
        ("POST", "/api/work/tasks/{task_id}/notes"): "work:AddNote",
        ("POST", "/api/work/tasks/{task_id}/move"): "work:MoveTask",
        ("POST", "/api/work/tasks/{task_id}/approve"): "work:ApproveStage",
        ("POST", "/api/work/tasks/{task_id}/land"): "work:LandTask",
        ("POST", "/api/work/tasks/{task_id}/archive"): "work:ArchiveTask",
        ("POST", "/api/work/tasks/{task_id}/unarchive"): "work:ArchiveTask",
        ("POST", "/api/work/tasks/{task_id}/links"): "work:LinkTasks",
        ("DELETE", "/api/work/tasks/{task_id}/links/{other_id}"): "work:LinkTasks",
        ("POST", "/api/work/tasks/{task_id}/runs"): "work:StartRun",
        ("POST", "/api/work/tasks/{task_id}/runs/{run_id}/stop"): "work:StopRun",
    }
    ids = {"{task_id}": "44", "{project_id}": "4", "{run_id}": "r1", "{other_id}": "45"}
    writes = {}
    for route in ROUTES:
        if route.method == "GET":
            continue
        path = route.path
        for name, value in ids.items():
            path = path.replace(name, value)
        writes[(route.method, route.path)] = step_action(f"api:{route.method} {path}")
    assert writes == expected


def offer() -> InMemoryOfferedModels:
    models = InMemoryOfferedModels()
    models.offer = {"ws-2": {"claude": (OfferedModel("claude", "opus"),)}}
    return models


async def workspaces() -> list[str]:
    return ["ws-1", "ws-2"]


async def test_a_recipe_takes_a_model_one_workspace_of_the_organisation_offers():
    models = OfferCoordinatorModels(offer(), workspaces)
    assert await models.check_recipe(Recipe("claude", "opus")) == Recipe(
        "claude", "opus", None
    )
    assert await models.check_recipe(Recipe("claude")) == Recipe("claude", None, None)
    with pytest.raises(InvalidRequest, match="No workspace of the organisation"):
        await models.check_recipe(Recipe("claude", "haiku"))


async def test_a_masters_recipe_takes_its_workspaces_offer():
    models = OfferMasterModels(offer(), workspaces)
    assert await models.check_recipe("claude", "opus", None, "ws-2") == (
        "claude",
        "opus",
        None,
    )
    assert await models.check_recipe("claude", "opus", None, None) == (
        "claude",
        "opus",
        None,
    )
    with pytest.raises(MasterInvalid, match="The workspace offers no"):
        await models.check_recipe("claude", "opus", None, "ws-1")


async def test_secrets_never_give_a_value():
    secrets = NamedCoordinatorSecrets()
    scope = SecretsScope("ws-1", 3, "acme/web")
    assert await secrets.available(scope) == []
    assert await secrets.masks(None) == []
    with pytest.raises(InvalidRequest, match="no secret's value"):
        await secrets.values(scope, ["TOKEN"])


async def test_an_action_is_asked_on_the_task_s_own_resource_or_a_new_one_of_the_project():
    """As the work service asks a person's direct action: a task's own resource, a create's new task of the project.
    A project IAM does not know is refused."""
    from naas_abi_core.services.work.host.coordinator_bindings import IamActionRights

    asked: list[tuple[str, str]] = []

    def authorize(action: str, resource: str) -> bool:
        asked.append((action, resource))
        return not resource.endswith("/44")

    rights = IamActionRights(
        authorize,
        lambda project: (
            "abi:nexus:workspace/w1/work:project/7" if project == 7 else None
        ),
    )

    assert await rights.may("MoveTask", 7, 44) is False
    assert await rights.may("CreateTask", 7) is True
    assert await rights.may("AddNote", 8, 1) is False
    assert asked == [
        ("work:MoveTask", "abi:nexus:workspace/w1/work:project/7/work:task/44"),
        ("work:CreateTask", "abi:nexus:workspace/w1/work:project/7/work:task/-"),
    ]


class Holds:
    """An authorizer: what the person holds, as (action, resource); an action alone holds on each resource."""

    def __init__(self, *held) -> None:
        self.held = set(held)
        self.asked: list[tuple[str, str]] = []

    def check(self, _context, action, resource):
        self.asked.append((action, resource))
        return SimpleNamespace(
            allowed=action in self.held or (action, resource) in self.held
        )


def approvers_on(authorizer, lands_in):
    return IamRequestApprovers(
        authorizer=authorizer,
        project_container=lambda project: (
            f"abi:nexus:workspace/w1/work:project/{project}"
        ),
        organisation_container=lambda: "abi:nexus:organization/o1",
        members=lambda containers: set(),
        workspace_containers=lambda project: [],
        lands_in=lands_in,
        merge_resource=lambda repository, number: f"{repository}#{number or '-'}",
    )


async def in_acme(project_id, task_id):
    return ("acme/web", 12 if task_id is not None else None)


LANDING_STEPS = (
    "land",
    "landing:on",
    "landing:off",
    "git:push",
    "api:POST /api/work/tasks/44/land",
)


@pytest.mark.parametrize("step", LANDING_STEPS)
async def test_a_step_that_lands_needs_the_right_to_merge(step):
    both = Holds("work:LandTask", ("source_control:Merge", "acme/web#12"))
    assert await approvers_on(both, in_acme).may("ann", 7, step, 44)
    # Neither right stands for the other, and an approval of stages stands for none.
    assert not await approvers_on(
        Holds("work:LandTask", "work:ApproveStage"), in_acme
    ).may("ann", 7, step, 44)
    assert not await approvers_on(Holds("source_control:Merge"), in_acme).may(
        "ann", 7, step, 44
    )


@pytest.mark.parametrize("step", LANDING_STEPS)
async def test_a_step_that_lands_a_task_of_no_repository_needs_the_approval(step):
    async def nowhere(project_id, task_id):
        return (None, None)

    may_merge = Holds("work:LandTask", "source_control:Merge")
    assert not await approvers_on(may_merge, nowhere).may("ann", 7, step, 44)
    approves = Holds("work:LandTask", "work:ApproveStage")
    assert await approvers_on(approves, nowhere).may("ann", 7, step, 44)


async def test_where_a_step_lands_is_read_for_a_landing_only_and_a_failed_read_decides_nothing():
    async def unread(project_id, task_id):
        raise ConnectionError("no answer")

    holds = Holds("work:LandTask", "work:MoveTask", "source_control:Merge")
    approvers = approvers_on(holds, unread)
    assert await approvers.may("ann", 7, "move:review", 44)
    with pytest.raises(ConnectionError):
        await approvers.may("ann", 7, "land", 44)


def test_a_step_on_no_project_is_asked_on_the_organisation_s_new_task_never_a_task_id_there():
    """No task lives in the organisation's own container: a step with no project is checked on its new task
    (`task/-`), whatever task it names."""
    approvers = approvers_on(None, in_acme)

    assert approvers._task_resource(None, 44) == (
        "abi:nexus:organization/o1/work:task/-"
    )
    assert approvers._task_resource(7, 44) == (
        "abi:nexus:workspace/w1/work:project/7/work:task/44"
    )


ON_44 = "abi:nexus:workspace/w1/work:project/7/work:task/44"


async def test_who_may_land_a_task_sees_it_and_holds_each_right():
    """The members of the project, its workspace and the organisation, each asked on the task: none who doesn't see
    it, none who may not merge where it lands, whatever else they hold."""
    held = {
        "ada": {"work:GetTask", "work:MoveTask", "work:LandTask"},
        "blind": {"work:MoveTask", "work:LandTask"},
        "max": {"work:GetTask", "work:MoveTask", "work:LandTask", "work:ApproveStage"},
        "vic": {"work:GetTask"},
    }
    merges = {("ada", "acme/web#12"), ("blind", "acme/web#12"), ("vic", "acme/web#12")}
    asked: list[list[str]] = []

    class Rights:
        def check(self, context, action, resource):
            who = context.principal.id
            if action == "source_control:Merge":
                return SimpleNamespace(allowed=(who, resource) in merges)
            assert resource == ON_44
            return SimpleNamespace(allowed=action in held[who])

    async def nowhere(project_id, task_id):
        return (None, None)

    def on(lands_in):
        approvers = approvers_on(Rights(), lands_in)
        approvers._members = lambda containers: asked.append(containers) or set(held)
        approvers._workspace_containers = lambda project: ["abi:nexus:workspace/w1"]
        return approvers

    steps = ("move:done", "land")
    assert await on(in_acme).able(7, steps, 44) == {"ada"}
    assert asked[0] == [
        "abi:nexus:workspace/w1/work:project/7",
        "abi:nexus:workspace/w1",
        "abi:nexus:organization/o1",
    ]
    # With no repository, the approval of the stage: an administrator's.
    assert await on(nowhere).able(7, steps, 44) == {"max"}
    assert await on(nowhere).able(7, ("move:done", "approve:done"), 44) == {"max"}

    async def unread(project_id, task_id):
        raise ConnectionError("no answer")

    with pytest.raises(ConnectionError):
        await on(unread).able(7, steps, 44)
