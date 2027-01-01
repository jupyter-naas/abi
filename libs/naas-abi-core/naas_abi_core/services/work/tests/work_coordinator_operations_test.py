"""The coordinators' and Masters' operations of the work service (`WorkPorts.WorkCoordinators`) with a real IAM: each
acts for its caller alone. On the SQLite and the PostgreSQL document adapters; no agent session service (each start
is refused, saying why).

In workspace `ws-1` of organisation `org-1`: `mia` and `max` are Members, `ada` its Admin, `olga` the organisation's
Admin, `otto` a Member of another workspace, `wes` a Member of `ws-1` with no role at the organisation. `sue`, whom only the tests that name her add, is an Admin like `ada`, of the
old Nexus login: calls name her by her Nexus id, and IAM's groups by her principal id. Every person with
a role in the organisation (at it, or in one of its workspaces) has their own organisation coordinator and Master there
(IAM's personal grant, `roles.PERSONAL_PLACED`); a person with none has none (404).
"""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.agent_session.iam_catalog import (
    CATALOG as AGENT_SESSION_CATALOG,
)
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.iam_harness import (
    NEXUS,
    IAMHarness,
    org,
    statement,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    organisation_key,
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.iam_catalog import CATALOG
from naas_abi_core.services.work.master.domain.models import (
    ApiAction,
    MasterRequest,
    person_key,
)
from naas_abi_core.services.work.tests.caps import cap_statements
from naas_abi_core.services.work.WorkPorts import (
    CoordinatorRecipe,
    NewProject,
    NewTask,
    WorkConflict,
    WorkInvalid,
    WorkNotFound,
    WorkUnavailable,
)
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"
ORG = "org-1"
REFUSED = (WorkNotFound, PermissionDeniedError)


def wait_for(check: Callable[[], Any], seconds: float = 20.0) -> Any:
    end = time.monotonic() + seconds
    while not (value := check()):
        if time.monotonic() > end:
            raise AssertionError(f"Timed out waiting for {check}")
        time.sleep(0.05)
    return value


@dataclasses.dataclass
class World:
    h: IAMHarness
    work: WorkService
    history: InMemoryHistory
    people: dict[str, Any]
    workspace: str
    # The work service's audit events (`EventService.emit`).
    audit: list[Any] = dataclasses.field(default_factory=list)

    @property
    def host(self) -> WorkHost:
        return self.work.host

    def as_(self, name: str):
        return self.h.as_(self.people[name])

    def id(self, name: str) -> str:
        """The id calls name them by."""
        return IAMService.user_name(self.people[name])

    def on_loop(self, operation: Callable[[], Any]) -> Any:
        with as_service_account("engine"):
            return self.host.run(operation)

    def recorded(self, action: str) -> list[dict[str, Any]]:
        return [attrs for _, done, attrs in self.history.records if done == action]


class _Audit:
    def __init__(self, emitted: list[Any]) -> None:
        self.emitted = emitted

    def emit(self, event: Any) -> None:
        self.emitted.append(event)


@pytest.fixture
def world(work_store, object_storage) -> Iterator[World]:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    for catalog in (NEXUS, CATALOG, AGENT_SESSION_CATALOG):
        iam._register_catalog(catalog)
    h = IAMHarness(iam)
    workspace = h.register(WS, ORG)
    people = {
        name: h.user(name) for name in ("mia", "max", "ada", "olga", "otto", "wes")
    }
    for name in ("mia", "max"):
        h.attach("builtin.member", people[name].id, workspace)
    h.attach("builtin.admin", people["ada"].id, workspace)
    with as_service_account("engine"):
        # The workspace's admins, as Nexus keeps them: a membership group of the workspace.
        admins = iam.create_group(
            "ws-1 admins", scope=workspace, membership_of=workspace
        )
        iam.attach_policy("builtin.admin", admins.id, workspace)
        iam.add_group_member(admins.id, people["ada"].id)
    h.attach("builtin.admin", people["olga"].id, org(ORG))
    h.attach("builtin.member", people["otto"].id, h.register("ws-2", ORG))
    h.attach(
        "builtin.member", people["wes"].id, workspace
    )  # and no role at the organisation

    holder: list[WorkService] = []
    host = WorkHost(
        work_store,
        object_storage,
        lease_seconds=5.0,
        organisation_of=lambda w: holder[0].organisation_of(w),
    )
    history = InMemoryHistory()
    work = WorkService(host, history)
    holder.append(work)
    audit: list[Any] = []
    work.set_services(
        IEngine.Services(iam=iam, events=_Audit(audit))  # type: ignore[arg-type]
    )
    host.bind_organisations(work.organisation_binding())
    host.start()
    wait_for(lambda: host.serving)
    try:
        yield World(h, work, history, people, workspace, audit)
    finally:
        host.stop()


SUE = "user-0123456789ab"


def _approver(world: World, name: str) -> None:
    """`ada`, or `sue`: added here, an Admin and in the workspace's admins as `ada` is."""
    if name != "sue":
        return
    sue = world.people["sue"] = world.h.nexus_user(SUE, display_name="Sue Ward")
    world.h.attach("builtin.admin", sue.id, world.workspace)
    iam = world.h.iam
    with as_service_account("engine"):
        [admins] = [
            g for g in iam.list_groups(limit=200).items if g.name == "ws-1 admins"
        ]
        iam.add_group_member(admins.id, sue.id)
    assert world.id("sue") == SUE != sue.id


@pytest.fixture
def project(world: World) -> int:
    with world.as_("ada"):
        return world.work.create_project(WS, NewProject("web")).id


def _keys(coordinators) -> dict[str, bool]:
    return {c.key: c.enabled for c in coordinators}


# Coordinators


def test_a_member_switches_on_their_own_coordinator_and_sees_only_their_own(
    world: World, project: int
):
    mine = f"project:{project}"
    with world.as_("mia"):
        assert _keys(world.work.list_coordinators(WS)) == {
            f"organisation:{ORG}": False,
            f"workspace:{WS}": False,
            mine: False,
        }
        switched = world.work.configure_coordinator(mine, True)
        assert (switched.key, switched.enabled, switched.project_id) == (
            mine,
            True,
            project,
        )
        assert switched.workspace_id == WS
        assert _keys(world.work.list_coordinators(WS))[mine] is True
        assert world.work.get_coordinator(f"{mine}:{world.id('mia')}").enabled
    assert world.recorded("configure_coordinator")[-1]["person"] == world.id("mia")
    assert any(
        attrs.get("person") == world.id("mia")
        for attrs in world.recorded("coordinator_consent_given")
    )

    with world.as_("max"):
        # His own coordinator of the project, still off; Mia's is not found.
        assert world.work.get_coordinator(mine).enabled is False
        assert _keys(world.work.list_coordinators(WS))[mine] is False
        with pytest.raises(WorkNotFound):
            world.work.get_coordinator(f"{mine}:{world.id('mia')}")
        with pytest.raises(WorkNotFound):
            world.work.configure_coordinator(f"{mine}:{world.id('mia')}", False)
    with world.as_("otto"):
        # A Member of another workspace of the organisation reaches no coordinator of this one.
        assert world.work.list_coordinators(WS) == []
        for call in (
            lambda: world.work.get_coordinator(mine),
            lambda: world.work.configure_coordinator(mine, True),
            lambda: world.work.get_coordinator(f"workspace:{WS}"),
        ):
            with pytest.raises(WorkNotFound):
                call()


def test_a_member_with_no_organisation_role_has_their_organisation_coordinator_and_master(
    world: World, project: int
):
    """The organisation coordinator helps its person manage their own workspace and project coordinators, within
    their own rights: a workspace Member with no role at the organisation has it, and their Master, as every person of
    the organisation does."""
    mine = f"project:{project}"
    with world.as_("wes"):
        assert _keys(world.work.list_coordinators(WS)) == {
            f"organisation:{ORG}": False,
            f"workspace:{WS}": False,
            mine: False,
        }
        assert world.work.configure_coordinator(mine, True).enabled
        assert world.work.configure_coordinator(f"workspace:{WS}", True).enabled
        assert world.work.get_coordinator(f"organisation:{ORG}").enabled is False
        assert world.work.configure_coordinator(f"organisation:{ORG}", True).enabled
        assert _keys(world.work.list_coordinators(WS)) == {
            f"organisation:{ORG}": True,
            f"workspace:{WS}": True,
            mine: True,
        }
        assert world.work.talk_to_coordinator(f"organisation:{ORG}", "Hello").text
        world.work.get_master(WS)
        assert world.work.list_master_requests(WS) == []
    # Each switch and the message are audited by their ids: never the message's text.
    events = [
        (type(e).__name__, e.operation, e.coordinator, e.enabled)
        for e in world.audit
        if e.user == world.id("wes")
    ]
    assert events == [
        ("WorkCoordinatorConfigured", "configure_coordinator", mine, True),
        ("WorkCoordinatorConfigured", "configure_coordinator", f"workspace:{WS}", True),
        (
            "WorkCoordinatorConfigured",
            "configure_coordinator",
            f"organisation:{ORG}",
            True,
        ),
        ("WorkCoordinatorTalk", "talk_to_coordinator", f"organisation:{ORG}", None),
    ]
    assert "Hello" not in repr(world.audit)


def test_a_person_outside_the_organisation_has_no_coordinator_or_master_there(
    world: World,
):
    """IAM's personal grant reaches a person's own organisation coordinator and Master anywhere: the work service keeps
    them to the organisations where the person has a role. Nora has none in this one: each is not found (404)."""
    world.people["nora"] = world.h.user("nora")
    with world.as_("nora"):
        for call in (
            lambda: world.work.get_coordinator(f"organisation:{ORG}"),
            lambda: world.work.configure_coordinator(f"organisation:{ORG}", True),
            lambda: world.work.talk_to_coordinator(f"organisation:{ORG}", "Hi"),
            lambda: world.work.get_master(WS),
            lambda: world.work.start_master(WS),
        ):
            with pytest.raises(WorkNotFound):
                call()


def test_a_coordinator_key_is_checked(world: World, project: int):
    with world.as_("mia"):
        for wrong in ("project", "project:", "task:1", "project:x", "project:1:a:b"):
            with pytest.raises(WorkInvalid):
                world.work.get_coordinator(wrong)
        with pytest.raises(WorkNotFound):
            world.work.get_coordinator("project:999")
        with pytest.raises(WorkNotFound):
            world.work.get_coordinator("organisation:org-404")


def test_a_member_sets_their_coordinator_s_recipe(world: World, project: int):
    key = f"project:{project}"
    with world.as_("mia"):
        default = world.work.get_coordinator(key)
        assert default.inherits
        chosen = world.work.configure_coordinator(key, True, default.recipe)
        assert (chosen.recipe, chosen.inherits) == (default.recipe, False)
        for refused in (
            CoordinatorRecipe(""),
            # No workspace of the organisation offers it.
            CoordinatorRecipe(default.recipe.provider, "no-such-model"),
        ):
            with pytest.raises(WorkInvalid):
                world.work.configure_coordinator(key, True, refused)
        assert world.work.get_coordinator(key).recipe == default.recipe


def test_the_chat_names_a_person_as_iam_knows_them_never_by_a_bare_id(
    world: World, project: int
):
    """The call names no one: the chat says who woke it, or wrote, by the display name IAM keeps; never by the email,
    which other project members read in chats and the task history."""
    with as_service_account("engine"):
        world.h.iam.ensure_user(
            "https://idp.example", "mia", display_name="Mia Park", email="mia@x.test"
        )
    key = f"project:{project}"
    with world.as_("mia"):
        world.work.configure_coordinator(key, True)
        said = world.work.talk_to_coordinator(key, "What is left on web?")
        world.work.wake_coordinator(key)
        texts = [e.text for e in world.work.read_coordinator_log(key).entries]
    assert said.author == "Mia Park"
    assert "Mia Park woke it." in texts
    assert not any(world.people["mia"].id in text for text in texts)

    # No display name: never the email.
    with as_service_account("engine"):
        world.h.iam.ensure_user("https://idp.example", "max", email="max@x.test")
    with world.as_("max"):
        world.work.configure_coordinator(key, True)
        said = world.work.talk_to_coordinator(key, "And mine?")
    assert said.author is not None and "max@x.test" not in said.author


def test_a_member_talks_to_their_coordinator_and_in_a_thread(
    world: World, project: int
):
    key = f"project:{project}"
    with world.as_("mia"):
        world.work.configure_coordinator(key, True)
        said = world.work.talk_to_coordinator(key, "What is left on web?")
        assert (said.text, said.kind) == ("What is left on web?", "you")
        log = world.work.read_coordinator_log(key)
        assert said.id in [e.id for e in log.entries]
        marked = world.work.mark_coordinator_read(key, said.id)
        assert marked.read_up_to == said.id
        assert world.work.read_coordinator_log(key).read_up_to == said.id

        thread = world.work.open_coordinator_thread(
            key, "Release", "Plan the release.", project_ids=(project,)
        )
        assert (thread.title, thread.status, thread.project_ids) == (
            "Release",
            "open",
            (project,),
        )
        assert [t.id for t in world.work.list_coordinator_threads(key)] == [thread.id]
        in_thread = world.work.talk_to_coordinator(key, "And the docs?", thread.id)
        assert in_thread.thread_id == thread.id
        assert in_thread.id in [
            e.id for e in world.work.read_coordinator_log(key, thread.id).entries
        ]
        assert world.work.close_coordinator_thread(key, thread.id).status != "open"
        woken = world.work.wake_coordinator(key)
        assert woken.key == key
        assert world.work.list_coordinator_proposals(key) == []
    for action in (
        "talk_to_coordinator",
        "open_coordinator_thread",
        "close_coordinator_thread",
        "wake_coordinator",
    ):
        assert world.recorded(action), action

    with world.as_("max"):
        # His own chat of the project: nothing of Mia's.
        assert world.work.read_coordinator_log(key).entries == ()
        assert world.work.list_coordinator_threads(key) == []
        with pytest.raises(WorkNotFound):
            world.work.close_coordinator_thread(key, thread.id)


def test_only_a_call_in_person_is_the_person_s_own_act_on_their_coordinator(
    world: World, project: int, monkeypatch
):
    """A message or a Wake starts a coordinator after a failed start only when its person calls in person (Nexus for
    them, their own credential): not an agent's session key, nor an account that acts for them."""
    from naas_abi_core.services.work.coordinators.domain.conversations import (
        Conversations,
    )

    said: list[tuple[str, bool]] = []
    message, wake = Conversations.message, Conversations.wake

    async def spy_message(self, *args, in_person=True, **kwargs):
        said.append(("message", in_person))
        return await message(self, *args, in_person=in_person, **kwargs)

    async def spy_wake(self, *args, again=False, **kwargs):
        said.append(("wake", again))
        return await wake(self, *args, again=again, **kwargs)

    monkeypatch.setattr(Conversations, "message", spy_message)
    monkeypatch.setattr(Conversations, "wake", spy_wake)
    key = f"project:{project}"
    with world.as_("mia"):
        world.work.configure_coordinator(key, True)
        world.work.talk_to_coordinator(key, "Hello")
        world.work.wake_coordinator(key)
    # A key narrowed to a scope, as an agent's session key is: it may talk to her coordinator, but not as her act.
    scope = (
        {
            "effect": "Allow",
            "actions": ["work:TalkToCoordinator", "work:GetCoordinator"],
            "resources": ["*"],
        },
    )
    with world.h.as_(world.people["mia"], scope=scope):
        world.work.talk_to_coordinator(key, "Hello again")
        world.work.wake_coordinator(key)
    assert said == [
        ("message", True),
        ("wake", True),
        ("message", False),
        ("wake", False),
    ]


def test_a_member_reaches_their_own_organisation_coordinator(world: World):
    key = f"organisation:{ORG}"
    with world.as_("mia"):
        on = world.work.configure_coordinator(key, True)
        assert (on.enabled, on.workspace_id, on.project_id) == (True, None, None)
        assert world.work.talk_to_coordinator(key, "Hello").text == "Hello"
    with world.as_("max"):
        assert world.work.get_coordinator(key).enabled is False
        assert world.work.read_coordinator_log(key).entries == ()


@pytest.mark.alone
def test_an_organisation_coordinator_switched_on_reaches_the_home_project(
    world: World, project: int
):
    """The home project is read on the host's loop and its container named off it: the switch-on answers, and the
    account's reach holds the organisation and the home project."""
    with world.as_("olga"):
        settings = world.work.get_coordinator_settings(WS)
        world.work.update_coordinator_settings(
            WS, dataclasses.replace(settings, home_project=project)
        )
    started = time.monotonic()
    with world.as_("mia"):
        assert world.work.configure_coordinator(f"organisation:{ORG}", True).enabled
    assert time.monotonic() - started < 5
    reach = world.recorded("coordinator_consent_given")[-1]["reach"]
    with as_service_account("engine"):
        home = world.h.iam.container("work", "project", str(project))
    assert home is not None and set(reach) == {org(ORG), home}


# Requests


def _ask(
    world: World, person: str, project: int, task_id: int, steps: list[str]
) -> int:
    """`person`'s coordinator of the project asks them those steps on the task."""

    async def ask() -> int:
        organisation = await world.host.organisation(ORG)
        key = project_key(project, world.id(person))
        place = await organisation.coordinators._places.place(key)
        request, _ = await organisation.requests.ask(place, task_id, steps, "Done.")
        return request.id

    return world.on_loop(ask)


class _Counting:
    """IAM, counting the workspace listings; with `here` False, an IAM that is not in this engine (no authorizer)."""

    def __init__(self, iam: Any, here: bool = True) -> None:
        self._iam = iam
        self._here = here
        self.listed = 0

    def __getattr__(self, name: str) -> Any:
        if name == "authorizer" and not self._here:
            raise AttributeError(name)
        return getattr(self._iam, name)

    def list_resources(self, *args: Any, **kwargs: Any) -> Any:
        self.listed += 1
        return self._iam.list_resources(*args, **kwargs)


def test_a_person_s_role_is_read_from_the_organisation_first_and_in_this_engine_only(
    world: World, monkeypatch: pytest.MonkeyPatch
):
    """The organisation is asked first: an organisation admin's role ends it, with no listing of its workspaces. A
    workspace Member's is found in their workspace. A person's own check needs an IAM in this engine: with one
    elsewhere, no one is a member (no work agent acts then)."""
    iam = _Counting(world.work._iam())
    monkeypatch.setattr(world.work, "_iam", lambda: iam)
    assert world.work._member(ORG, person=world.id("olga"))
    assert iam.listed == 0
    assert world.work._member(ORG, person=world.id("wes"))
    assert iam.listed == 1
    world.people["nora"] = world.h.user("nora")
    assert not world.work._member(ORG, person=world.id("nora"))

    elsewhere = _Counting(iam._iam, here=False)
    monkeypatch.setattr(world.work, "_iam", lambda: elsewhere)
    assert not world.work._member(ORG, person=world.id("olga"))


def test_a_person_who_left_the_organisation_has_no_request_of_its_coordinator(
    world: World, project: int
):
    """Wes's organisation coordinator asks him a step. Once he has no role left in the organisation (here, the
    projects of his workspace hidden from him), its requests are not found for him: not listed, not settled."""
    organisation_coordinator = f"organisation:{ORG}"
    with world.as_("wes"):
        world.work.configure_coordinator(organisation_coordinator, True)
        task = world.work.create_task(project, NewTask("Write docs", stage="ready"))

    async def ask() -> int:
        organisation = await world.host.organisation(ORG)
        key = organisation_key(ORG, world.id("wes"))
        place = await organisation.coordinators._places.place(key)
        request, _ = await organisation.requests.ask(
            place, task.id, ["move:review"], "Done."
        )
        return request.id

    asked = world.on_loop(ask)
    with world.as_("wes"):
        assert [r.id for r in world.work.list_coordinator_requests(WS)] == [asked]
    world.h.grant(world.id("wes"), statement("Deny", ["work:ListProjects"], ["*"]))
    with world.as_("wes"):
        assert world.work.list_coordinator_requests(WS) == []
        for call in (
            lambda: world.work.approve_coordinator_request(WS, asked),
            lambda: world.work.decline_coordinator_request(WS, asked),
        ):
            with pytest.raises(WorkNotFound):
                call()


@pytest.mark.parametrize("approver", ["ada", "sue"])
def test_an_approver_settles_only_a_request_that_names_them(
    world: World, project: int, approver: str
):
    _approver(world, approver)
    with world.as_("mia"):
        world.work.configure_coordinator(f"project:{project}", True)
        moved = world.work.create_task(project, NewTask("Write docs", stage="ready"))
        landed = world.work.create_task(project, NewTask("Ship it", stage="ready"))
    # A move over no gate: her own right settles it (a move to Done is an approval, an admin's).
    own = _ask(world, "mia", project, moved.id, ["move:review"])
    # Landing is an admin's right: a request approver of the project settles it.
    needs = _ask(world, "mia", project, landed.id, ["land"])

    with world.as_("mia"):
        listed = {r.id: r for r in world.work.list_coordinator_requests(WS)}
        assert set(listed) == {own, needs}
        assert listed[own].yours and listed[own].may_approve
        assert listed[needs].needs == ("land",) and not listed[needs].may_approve
        assert listed[needs].coordinator == f"project:{project}"
        assert listed[own].says == "move it to Review"
        with pytest.raises(PermissionDeniedError):
            world.work.approve_coordinator_request(WS, needs)
    with world.as_(approver):
        listed = {r.id: r for r in world.work.list_coordinator_requests(WS)}
        assert set(listed) == {needs}
        assert listed[needs].may_approve and not listed[needs].yours
        assert listed[needs].coordinator == f"project:{project}"
        with pytest.raises(WorkNotFound):
            world.work.approve_coordinator_request(WS, own)
    with world.as_("max"):
        assert world.work.list_coordinator_requests(WS) == []
        for call in (
            lambda: world.work.approve_coordinator_request(WS, needs),
            lambda: world.work.decline_coordinator_request(WS, own),
        ):
            with pytest.raises(WorkNotFound):
                call()

    with world.as_(approver):
        settled = world.work.approve_coordinator_request(WS, needs)
        assert settled.state != "open"
    with world.as_("mia"):
        declined = world.work.decline_coordinator_request(WS, own, "Not now.")
        assert declined.state == "declined"
        assert world.work.list_coordinator_requests(WS) == []

    # The answered ones, to their person alone: the last answered first, and no more than asked for.
    with world.as_("mia"):
        answered = world.work.list_coordinator_requests(WS, 20)
        assert [r.id for r in answered] == [own, needs]
        assert [r.state for r in answered] == ["declined", settled.state]
        assert answered[0].outcome and "Not now." in answered[0].outcome
        assert all(r.yours and r.settled_at and r.workspace_id == WS for r in answered)
        assert not any(r.may_approve or r.may_decline for r in answered)
        assert [r.id for r in world.work.list_coordinator_requests(WS, 1)] == [own]
        # An open one stays first.
        again = _ask(world, "mia", project, moved.id, ["move:review"])
        listed_now = [r.id for r in world.work.list_coordinator_requests(WS, 20)]
        assert listed_now == [again, own, needs]
        world.work.decline_coordinator_request(WS, again)
        not_allowed: list[Any] = [-1, 51, True, "5"]
        for refused in not_allowed:
            with pytest.raises(WorkInvalid):
                world.work.list_coordinator_requests(WS, refused)
    for other in (approver, "max"):  # not the one who approved it, either
        with world.as_(other):
            assert world.work.list_coordinator_requests(WS, 20) == []
    assert [a["request"] for a in world.recorded("approve_coordinator_request")] == [
        needs
    ]
    assert [a["request"] for a in world.recorded("decline_coordinator_request")] == [
        own,
        again,
    ]


def test_a_person_who_lost_the_access_reads_no_answered_request(
    world: World, project: int
):
    """Mia's answered requests go with her access to their project. Those of a coordinator she still has stay, and the
    limit counts them alone."""
    with world.as_("mia"):
        for key in (f"project:{project}", f"workspace:{WS}"):
            world.work.configure_coordinator(key, True)
        here = world.work.create_task(project, NewTask("Write docs", stage="ready"))
        there = world.work.create_task(project, NewTask("Ship it", stage="ready"))

    async def ask_as_workspace() -> int:
        organisation = await world.host.organisation(ORG)
        place = await organisation.coordinators._places.place(
            workspace_key(WS, world.id("mia"))
        )
        request, _ = await organisation.requests.ask(
            place, there.id, ["move:review"], "Done."
        )
        return request.id

    kept = world.on_loop(ask_as_workspace)
    lost = _ask(world, "mia", project, here.id, ["move:review"])
    with world.as_("mia"):
        for request in (kept, lost):
            world.work.decline_coordinator_request(WS, request)
        assert [r.id for r in world.work.list_coordinator_requests(WS, 1)] == [lost]
    world.h.grant(
        world.id("mia"),
        statement("Deny", ["work:GetCoordinator"], [f"abi:*/project%3A{project}"]),
    )
    with world.as_("mia"):
        assert [r.id for r in world.work.list_coordinator_requests(WS, 1)] == [kept]


def test_the_answered_requests_of_an_organisation_coordinator_go_with_the_role(
    world: World, project: int
):
    key = organisation_key(ORG, world.id("wes"))
    with world.as_("wes"):
        world.work.configure_coordinator(f"organisation:{ORG}", True)
        task = world.work.create_task(project, NewTask("Write docs", stage="ready"))

    async def ask() -> int:
        organisation = await world.host.organisation(ORG)
        place = await organisation.coordinators._places.place(key)
        request, _ = await organisation.requests.ask(
            place, task.id, ["move:review"], "Done."
        )
        return request.id

    asked = world.on_loop(ask)
    with world.as_("wes"):
        world.work.decline_coordinator_request(WS, asked)
        assert [r.id for r in world.work.list_coordinator_requests(WS, 20)] == [asked]
    world.h.grant(world.id("wes"), statement("Deny", ["work:ListProjects"], ["*"]))
    with world.as_("wes"):
        assert world.work.list_coordinator_requests(WS, 20) == []


def _holders(world: World, project: int) -> frozenset[str]:
    async def read() -> frozenset[str]:
        organisation = await world.host.organisation(ORG)
        approvers = organisation.requests._approvers
        assert approvers is not None
        return await approvers.holders(project)

    return world.on_loop(read)


def test_the_request_approvers_are_named_by_the_ids_of_their_calls(
    world: World, project: int, monkeypatch: pytest.MonkeyPatch
):
    """IAM lists each member by their principal id: the records say the id calls use. A member with no right to approve
    is no approver, a member with no record keeps their id, and a read of the records that fails raises: it never gives
    a shorter list."""
    _approver(world, "sue")
    iam = world.h.iam
    mia = world.people["mia"].id
    old = world.h.nexus_user("user-ba9876543210")
    with as_service_account("engine"):
        members = iam.create_group(
            "ws-1 members", scope=world.workspace, membership_of=world.workspace
        )
        for member in (mia, old.id):
            iam.add_group_member(members.id, member)
    assert _holders(world, project) == {world.people["ada"].id, SUE}

    records = iam.get_principals
    ada = world.people["ada"].id
    with monkeypatch.context() as patched:
        patched.setattr(
            iam,
            "get_principals",
            lambda ids: {k: v for k, v in records(ids).items() if k != ada},
        )
        assert _holders(world, project) == {ada, SUE}

    def fails(ids: Any) -> Any:
        raise RuntimeError("the store did not answer")

    monkeypatch.setattr(iam, "get_principals", fails)
    with pytest.raises(RuntimeError, match="did not answer"):
        _holders(world, project)


def test_a_person_of_the_old_login_is_named_in_their_messages_and_chats(
    world: World, project: int
):
    """Calls name Sue by her Nexus id: her messages to her agents and her chats say the name IAM keeps, never an id."""
    _approver(world, "sue")
    key = f"project:{project}"
    assert world.work._person_label(SUE) == "Sue Ward"
    assert world.work._person_label("user-000000000000") == ""
    with world.as_("sue"):
        actor = world.work._actor()
        assert (actor.id, actor.name) == (SUE, "Sue Ward")
        world.work.configure_coordinator(key, True)
        said = world.work.talk_to_coordinator(key, "What is left on web?")
        world.work.wake_coordinator(key)
        texts = [e.text for e in world.work.read_coordinator_log(key).entries]
    assert said.author == "Sue Ward"
    assert "Sue Ward woke it." in texts
    assert not any(SUE in t or world.people["sue"].id in t for t in texts)


# Masters


def _master_request(world: World, person: str, method: str, path: str) -> int:
    async def add() -> int:
        organisation = await world.host.organisation(ORG)
        draft = MasterRequest(
            0,
            ApiAction(method, path, None),
            "It is time.",
            organisation.master._clock(),
            master=person_key(ORG, world.id(person)),
        )
        return (await organisation.master._requests.add(draft)).id

    return world.on_loop(add)


def test_a_member_reads_and_starts_their_own_master(world: World):
    with world.as_("mia"):
        state = world.work.get_master(WS)
        assert (state.live, state.starting) == (False, False)
        # No agent session service here: the start is refused, saying why.
        try:
            started = world.work.start_master(WS)
        except WorkInvalid:
            pass
        else:
            assert not started.live
        assert not world.work.stop_master(WS).live
    # A Member of another workspace of the organisation has their own Master, through their own workspace alone.
    with world.as_("otto"):
        with pytest.raises(WorkNotFound):
            world.work.get_master(WS)
        assert world.work.get_master("ws-2").live is False


def test_a_person_s_own_master_requests_stay_listed_behind_other_people_s(
    world: World, project: int
):
    """The list reads the caller's own latest requests before its limit: 60 requests of another person never push
    theirs out."""
    with world.as_("mia"):
        task = world.work.create_task(project, NewTask("Write docs", stage="ready"))
    own = _master_request(world, "mia", "POST", f"/api/work/tasks/{task.id}/notes")
    with world.as_("mia"):
        world.work.deny_master_request(WS, own)
    for _ in range(60):
        _master_request(world, "max", "POST", f"/api/work/tasks/{task.id}/notes")
    with world.as_("mia"):
        listed = world.work.list_master_requests(WS)
        assert [r.id for r in listed] == [own]
        assert listed[0].state == "denied"
    with world.as_("max"):
        # Each pending request is listed, whatever the limit of the latest.
        assert len(world.work.list_master_requests(WS)) == 60


@pytest.mark.parametrize("approver", ["ada", "sue"])
def test_an_approver_answers_only_a_master_request_that_names_them(
    world: World, project: int, approver: str
):
    _approver(world, approver)
    with world.as_("mia"):
        task = world.work.create_task(project, NewTask("Write docs", stage="ready"))
    own = _master_request(world, "mia", "POST", f"/api/work/tasks/{task.id}/notes")
    needs = _master_request(world, "mia", "DELETE", f"/api/work/tasks/{task.id}")

    with world.as_("mia"):
        listed = {r.id: r for r in world.work.list_master_requests(WS)}
        assert set(listed) == {own, needs}
        assert listed[own].may_approve and listed[own].yours
        assert listed[own].action == {
            "kind": "api",
            "method": "POST",
            "path": f"/api/work/tasks/{task.id}/notes",
            "body": None,
        }
        assert not listed[needs].may_approve and listed[needs].may_decline
        with pytest.raises(PermissionDeniedError):
            world.work.approve_master_request(WS, needs)
        assert world.work.read_master_output(WS, own) == ""
    with world.as_(approver):
        assert [r.id for r in world.work.list_master_requests(WS)] == [needs]
        with pytest.raises(WorkNotFound):
            world.work.approve_master_request(WS, own)
        with pytest.raises(WorkNotFound):
            world.work.read_master_output(WS, own)
    with world.as_("max"):
        assert world.work.list_master_requests(WS) == []
        with pytest.raises(WorkNotFound):
            world.work.deny_master_request(WS, needs)
    with world.as_(approver):
        denied = world.work.deny_master_request(WS, needs, "Keep it.")
        assert (denied.state, denied.comment) == ("denied", "Keep it.")
    with world.as_("mia"):
        assert world.work.deny_master_request(WS, own).state == "denied"
    assert [a["request"] for a in world.recorded("deny_master_request")] == [
        needs,
        own,
    ]


# Settings › Coordinators


def test_an_org_admin_updates_the_settings_and_a_member_is_refused(
    world: World, project: int
):
    with world.as_("olga"):
        settings = world.work.get_coordinator_settings(WS)
        changed = world.work.update_coordinator_settings(
            WS,
            dataclasses.replace(
                settings,
                home_project=project,
                quiet_minutes=settings.quiet_minutes + 5,
            ),
        )
        assert (changed.home_project, changed.quiet_minutes) == (
            project,
            settings.quiet_minutes + 5,
        )
        # A Master recipe no workspace offers changes nothing.
        with pytest.raises(WorkInvalid):
            world.work.update_coordinator_settings(
                WS,
                dataclasses.replace(
                    changed,
                    quiet_minutes=1,
                    master_recipe=CoordinatorRecipe("claude", "no-such-model"),
                ),
            )
        assert changed.version > settings.version
        assert world.work.get_coordinator_settings(WS) == changed
        with pytest.raises(WorkConflict):
            world.work.update_coordinator_settings(WS, settings)
    assert world.recorded("update_coordinator_settings")[-1]["home_project"] == project
    for who in ("mia", "ada"):
        with world.as_(who):
            with pytest.raises(REFUSED):
                world.work.get_coordinator_settings(WS)
            with pytest.raises(REFUSED):
                world.work.update_coordinator_settings(WS, changed)


# The cap of the work service


def test_a_workspace_that_caps_work_at_read_refuses_each_coordinator_write(
    world: World, project: int
):
    key = f"project:{project}"
    with world.as_("mia"):
        world.work.configure_coordinator(key, True)
        task = world.work.create_task(project, NewTask("Write docs", stage="ready"))
        said = world.work.talk_to_coordinator(key, "Hello")
        thread = world.work.open_coordinator_thread(key, "Release", "Plan it.")
    asked = _ask(world, "mia", project, task.id, ["move:done"])
    with as_service_account("engine"):
        cap = world.h.iam.create_policy(
            "Work read only",
            {"version": "2026-10-13", "statements": cap_statements("read")},
        )
        world.h.iam.attach_policy(cap.id, world.id("mia"), world.workspace)

    writes: dict[str, Callable[[], Any]] = {
        "configure_coordinator": lambda: world.work.configure_coordinator(key, False),
        "configure_workspace": lambda: world.work.configure_coordinator(
            f"workspace:{WS}", True
        ),
        "talk_to_coordinator": lambda: world.work.talk_to_coordinator(key, "Again"),
        "mark_coordinator_read": lambda: world.work.mark_coordinator_read(key, said.id),
        "wake_coordinator": lambda: world.work.wake_coordinator(key),
        "open_coordinator_thread": lambda: world.work.open_coordinator_thread(
            key, "Other", "Plan it."
        ),
        "close_coordinator_thread": lambda: world.work.close_coordinator_thread(
            key, thread.id
        ),
        "approve_coordinator_request": lambda: world.work.approve_coordinator_request(
            WS, asked
        ),
        "decline_coordinator_request": lambda: world.work.decline_coordinator_request(
            WS, asked
        ),
    }
    refused = []
    with world.as_("mia"):
        for name, write in writes.items():
            try:
                write()
            except PermissionDeniedError:
                refused.append(name)
        assert refused == list(writes)
        # Reads still work.
        assert world.work.get_coordinator(key).enabled
        assert said.id in [e.id for e in world.work.read_coordinator_log(key).entries]
        assert [r.id for r in world.work.list_coordinator_requests(WS)] == [asked]


def _requests_of(world: World, person: str) -> dict[int, Any]:
    async def read() -> dict[int, Any]:
        organisation = await world.host.organisation(ORG)
        return {
            r.id: r
            for r in await organisation.requests._store.open()
            if r.key.person == world.id(person)
        }

    return world.on_loop(read)


def _request(world: World, request_id: int) -> Any:
    async def read() -> Any:
        organisation = await world.host.organisation(ORG)
        return await organisation.requests.get(request_id)

    return world.on_loop(read)


def test_a_person_who_left_the_workspace_has_their_requests_closed_and_nothing_runs(
    world: World, project: int
):
    """Mia leaves the workspace while her coordinator's request waits. Her coordinator halts with the reason, the
    request goes stale with it, and an admin's approval then runs nothing."""
    with world.as_("mia"):
        world.work.configure_coordinator(f"project:{project}", True)
        task = world.work.create_task(project, NewTask("Write docs", stage="ready"))
    asked = _ask(world, "mia", project, task.id, ["land"])  # Ada approves it
    organisation = world.on_loop(lambda: world.host.organisation(ORG))
    world.on_loop(organisation.check_rights)
    assert _request(world, asked).state.value == "open"  # she still may

    workspace = world.h.iam.container("nexus", "workspace", WS)
    with as_service_account("engine"):
        world.h.iam.detach_policy("builtin.member", world.id("mia"), workspace)
    world.on_loop(organisation.check_rights)

    key = project_key(project, world.id("mia"))
    assert organisation.coordinators.halted(key) is not None
    stale = _request(world, asked)
    assert stale.state.value == "stale"
    assert "no role in its workspace" in stale.outcome
    assert _requests_of(world, "mia") == {}
    with world.as_("ada"), pytest.raises(WorkInvalid, match="stale already"):
        world.work.approve_coordinator_request(WS, asked)
    with world.as_("ada"):
        assert world.work.get_task(task.id).task.stage == "ready"


def test_an_approval_before_the_check_of_the_rights_runs_nothing_for_a_person_who_left(
    world: World, project: int
):
    """The approval checks the person's right again: a request approved between the role change and the next check
    of the rights goes stale, with the reason, and its steps never run."""
    with world.as_("mia"):
        world.work.configure_coordinator(f"project:{project}", True)
        task = world.work.create_task(project, NewTask("Write docs", stage="ready"))
    asked = _ask(world, "mia", project, task.id, ["land"])  # Ada approves it
    workspace = world.h.iam.container("nexus", "workspace", WS)
    with as_service_account("engine"):
        world.h.iam.detach_policy("builtin.member", world.id("mia"), workspace)

    with world.as_("ada"):
        settled = world.work.approve_coordinator_request(WS, asked)
    assert settled.state == "stale"
    with world.as_("ada"):
        assert world.work.get_task(task.id).task.stage == "ready"
    assert "no role in its workspace" in _request(world, asked).outcome


def _master_state(world: World, request_id: int) -> Any:
    async def read() -> Any:
        organisation = await world.host.organisation(ORG)
        return await organisation.master.request(request_id)

    return world.on_loop(read)


def test_a_person_who_left_has_their_master_s_requests_denied_and_nothing_runs(
    world: World, project: int
):
    """Mia's Master asked to delete a task (an admin's approval), then Mia left the organisation's only workspace she
    had a role in. The check of the rights denies the request, with the reason; one asked after is denied when an
    admin approves it, and the task stays."""
    with world.as_("mia"):
        task = world.work.create_task(project, NewTask("Write docs", stage="ready"))
    asked = _master_request(world, "mia", "DELETE", f"/api/work/tasks/{task.id}")
    workspace = world.h.iam.container("nexus", "workspace", WS)
    with as_service_account("engine"):
        world.h.iam.detach_policy("builtin.member", world.id("mia"), workspace)
    late = _master_request(world, "mia", "DELETE", f"/api/work/tasks/{task.id}")

    with world.as_("ada"):
        approved = world.work.approve_master_request(WS, late)
    assert approved.state == "denied"
    assert "no longer has a role" in (_master_state(world, late).comment or "")

    organisation = world.on_loop(lambda: world.host.organisation(ORG))
    world.on_loop(organisation.check_rights)
    denied = _master_state(world, asked)
    assert denied.state.value == "denied"
    assert "no longer has a role" in (denied.comment or "")
    with world.as_("ada"):
        assert world.work.get_task(task.id).task.title == "Write docs"


def test_an_approval_after_its_coordinator_was_switched_off_runs_as_the_approver(
    world: World, project: int
):
    """A switch-off suspends the coordinator's account, but its steps run as the approver: the approval asks only
    the person's part (a role where it is, the right), never the agent account's state."""
    with world.as_("mia"):
        world.work.configure_coordinator(f"project:{project}", True)
        task = world.work.create_task(project, NewTask("Write docs", stage="ready"))
    asked = _ask(world, "mia", project, task.id, ["move:review"])
    with world.as_("mia"):
        world.work.configure_coordinator(f"project:{project}", False)
        world.work.approve_coordinator_request(WS, asked)
        assert world.work.get_task(task.id).task.stage == "review"
    assert _request(world, asked).state.value == "approved"


def _needs_you_refs(world: World) -> set[str]:
    async def read() -> set[str]:
        organisation = await world.host.organisation(ORG)
        await organisation.needs_you.sync()
        return {item.ref for item in organisation.needs_you.items}

    return world.on_loop(read)


def test_a_request_of_a_coordinator_switched_off_goes_stale_when_its_person_leaves(
    world: World, project: int
):
    """Mia switches her coordinator off while its request is open, then leaves the workspace. The check of the
    rights closes the request with the reason, and its "Needs you" item closes: nothing reaches her."""
    with world.as_("mia"):
        world.work.configure_coordinator(f"project:{project}", True)
        task = world.work.create_task(project, NewTask("Write docs", stage="ready"))
    asked = _ask(world, "mia", project, task.id, ["land"])
    with world.as_("mia"):
        world.work.configure_coordinator(f"project:{project}", False)
    organisation = world.on_loop(lambda: world.host.organisation(ORG))
    world.on_loop(organisation.check_rights)
    assert _request(world, asked).state.value == "open"  # she still may
    assert f"request:{asked}" in _needs_you_refs(world)

    workspace = world.h.iam.container("nexus", "workspace", WS)
    with as_service_account("engine"):
        world.h.iam.detach_policy("builtin.member", world.id("mia"), workspace)
    world.on_loop(organisation.check_rights)

    stale = _request(world, asked)
    assert stale.state.value == "stale"
    assert "no role in its workspace" in stale.outcome
    assert f"request:{asked}" not in _needs_you_refs(world)


def test_a_role_not_read_denies_no_master_request_and_the_next_good_read_decides(
    world: World, project: int, monkeypatch: pytest.MonkeyPatch
):
    """A read error of the person's role decides nothing: the check leaves each Master request pending, and an
    approval is refused this time only. The next check with the role read denies it."""
    with world.as_("mia"):
        task = world.work.create_task(project, NewTask("Write docs", stage="ready"))
    asked = _master_request(world, "mia", "DELETE", f"/api/work/tasks/{task.id}")
    organisation = world.on_loop(lambda: world.host.organisation(ORG))
    read = world.work._member

    def unread(*args: Any, **kwargs: Any) -> bool:
        raise RuntimeError("IAM did not answer")

    monkeypatch.setattr(world.work, "_member", unread)
    world.on_loop(organisation.check_rights)
    assert _master_state(world, asked).state.value == "pending"
    with world.as_("ada"), pytest.raises(WorkUnavailable, match="still pending"):
        world.work.approve_master_request(WS, asked)
    assert _master_state(world, asked).state.value == "pending"

    monkeypatch.setattr(world.work, "_member", read)
    world.on_loop(organisation.check_rights)
    assert (
        _master_state(world, asked).state.value == "pending"
    )  # she still has her role
    workspace = world.h.iam.container("nexus", "workspace", WS)
    with as_service_account("engine"):
        world.h.iam.detach_policy("builtin.member", world.id("mia"), workspace)
    world.on_loop(organisation.check_rights)
    assert _master_state(world, asked).state.value == "denied"
    with world.as_("ada"):
        assert world.work.get_task(task.id).task.title == "Write docs"


def test_an_agent_names_a_workspace_by_its_name_only_where_its_person_has_a_role(
    world: World,
):
    """A coordinator's or a Master's brief names its person, as their messages come marked, and each workspace where the
    person has a role by its name (the host's, `use_workspace_names`). Another workspace keeps its id: an agent never
    learns the name of a workspace its person can't see. A name or a role not read keeps the id too."""
    work = world.work
    assert work._workspace_label_for(world.id("mia"), WS) is None  # no names given yet

    names = {WS: "Acme  Web", "ws-2": "Secret Team"}
    work.use_workspace_names(names.get)

    assert work._workspace_label_for(world.id("mia"), WS) == "Acme Web"
    assert work._workspace_label_for(world.id("otto"), "ws-2") == "Secret Team"
    assert (
        work._workspace_label_for(world.id("mia"), "ws-2") is None
    )  # mia has no role there
    assert (
        work._workspace_label_for(world.id("olga"), "ws-2") == "Secret Team"
    )  # org-wide role

    def failing(workspace_id: str) -> str | None:
        raise TimeoutError("the names did not answer")

    work.use_workspace_names(failing)
    assert work._workspace_label_for(world.id("mia"), WS) is None

    lena = world.h.user("lena", email="lena@example.com", display_name="Lena Park")
    assert work._person_label(lena.id) == "Lena Park"
    assert work._person_label("usr_nobody") == ""  # not read: no name, never a refusal
