"""The coordinator, Master and settings routes, through the real router, a real IAM and
the core work service with its organisations' coordinators and Masters, on the document
store (SQLite, and PostgreSQL with ``DOCUMENT_TEST_POSTGRES_DSN``). No agent session
service: each start is refused, saying why.

The people and workspaces are those of ``services/work/testing.py``: in ``ws-1``,
``vera`` a Viewer, ``max`` and ``mia`` Members, ``ada`` an admin, ``dave`` without the
feature ``work``; ``carol`` an admin of ``ws-2``; here also ``olga``, an admin of the
organisation ``org-1``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.services.iam import access_levels
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__coordinators as coordinator_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.testing import (
    WITHOUT_FEATURE,
    Clients,
    activity,
    build_app,
    document_root,
    grouped_iam,
    served_work,
    work_iam,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.adapters.secondary.iam_read_access import (  # noqa: E501
    IamReadAccess,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.port import (
    WORK_COORDINATOR,
    WORK_COORDINATOR_SETTINGS,
    WORK_MASTER,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.service import (
    WorkspaceActivityService,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.work.coordinators.domain.models import project_key
from naas_abi_core.services.work.master.domain.models import (
    ApiAction,
    MasterRequest,
    person_key,
)
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"
ORG = "org-1"


@dataclass
class World:
    nexus: NexusIam
    service: WorkService
    changes: WorkspaceActivityService
    as_: Clients

    def principal(self, name: str) -> str:
        return self.nexus.principal(name)

    def activity(self, reader: str, resource_type: str) -> list[Any]:
        """The workspace's changes of that type ``reader`` reads, named as the routes'
        calls name them here (their IAM principal, ``AsHeaderUser``)."""
        page = self.changes.page(self.principal(reader), WS, resource_type=resource_type)
        return asyncio.run(page).entries


@pytest.fixture
def world(request, tmp_path) -> Iterator[World]:
    kind = getattr(request, "param", "sqlite")
    with (
        work_iam() as nexus,
        document_root(tmp_path, kind) as root,
        served_work(nexus, root, tmp_path, organisations=True) as service,
        activity() as changes,
    ):
        nexus.grant("olga", "admin", nexus.org(ORG))
        clients = Clients(build_app(nexus, service))
        try:
            yield World(nexus, service, changes, clients)
        finally:
            clients.close()


def _project(world: World, workspace: str = WS, admin: str = "ada") -> int:
    made = world.as_(admin).post(f"/workspaces/{workspace}/projects", json={"name": "web"})
    assert made.status_code == 201, made.text
    return made.json()["id"]


def _task(world: World, project: int, person: str) -> int:
    made = world.as_(person).post(
        f"/projects/{project}/tasks", json={"title": "Write docs", "stage": "ready"}
    )
    assert made.status_code == 201, made.text
    return made.json()["id"]


def _ask(service: WorkService, person: str, project: int, task: int, steps: list[str]) -> int:
    """``person``'s coordinator of the project asks them those steps on the task."""

    async def ask() -> int:
        organisation = await service.host.organisation(ORG)
        key = project_key(project, person)
        place = await organisation.coordinators._places.place(key)
        request, _ = await organisation.requests.ask(place, task, steps, "It is done.")
        return request.id

    with as_service_account("engine"):
        return service.host.run(ask)


def _recorded(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Each change the routes record from now: (workspace, action, type, id, summary)."""
    calls: list[tuple[str, ...]] = []

    async def record(workspace_id, action, resource_type, resource_id, summary="", **kw):
        calls.append((workspace_id, action, resource_type, resource_id, summary))

    monkeypatch.setattr(coordinator_routes, "record_activity", record)
    return calls


def _master_request(service: WorkService, person: str, method: str, path: str) -> int:
    """A write request of ``person``'s Master: that call of the API."""

    async def add() -> int:
        organisation = await service.host.organisation(ORG)
        draft = MasterRequest(
            0,
            ApiAction(method, path, None),
            "It is time.",
            organisation.master._clock(),
            master=person_key(ORG, person),
        )
        return (await organisation.master._requests.add(draft)).id

    with as_service_account("engine"):
        return service.host.run(add)


def _keys(answer: Any) -> dict[str, bool]:
    assert answer.status_code == 200, answer.text
    return {c["key"]: c["enabled"] for c in answer.json()["items"]}


# -- a person's own coordinators ---------------------------------------------------------


@pytest.mark.parametrize("world", ["sqlite", "postgresql"], indirect=True)
def test_a_member_switches_on_their_own_coordinator(world: World):
    project = _project(world)
    key = f"project:{project}"
    mia, max_ = world.as_("mia"), world.as_("max")
    listed = _keys(mia.get("/coordinators", params={"workspace_id": WS}))
    assert {k: v for k, v in listed.items() if not k.startswith("organisation:")} == {
        f"workspace:{WS}": False,
        key: False,
    }
    on = mia.put(f"/coordinators/{key}", json={"enabled": True})
    assert on.status_code == 200, on.text
    assert (on.json()["key"], on.json()["enabled"], on.json()["workspace_id"]) == (
        key,
        True,
        WS,
    )
    assert _keys(mia.get("/coordinators", params={"workspace_id": WS}))[key] is True
    # Max's own coordinator of the project is still off.
    assert max_.get(f"/coordinators/{key}").json()["enabled"] is False
    assert _keys(max_.get("/coordinators", params={"workspace_id": WS}))[key] is False

    # Mia's change is in the activity for her alone.
    changed = f"{world.principal('mia')}/{key}"
    for reader, sees in (("mia", True), ("max", False), ("ada", False)):
        seen = [e.resource_id for e in world.activity(reader, WORK_COORDINATOR)]
        assert (seen == [changed]) is sees, reader


def test_a_coordinator_and_a_master_s_person_are_named_not_shown_by_id(world: World):
    """The work service names a coordinator by its workspace's id and a Master's request
    by its person's id: the routes name both as Nexus does."""
    project = _project(world)
    named = Clients(build_app(world.nexus, world.service, workspace_names={WS: "QA Work"}))
    try:
        mia = named("mia")
        listed = mia.get("/coordinators", params={"workspace_id": WS}).json()["items"]
        labels = {c["key"]: c["label"] for c in listed}
        assert labels[f"workspace:{WS}"] == "Coordinator · QA Work"
        assert labels[f"project:{project}"] == "Coordinator · QA Work/web"
        one = mia.get(f"/coordinators/project:{project}").json()
        assert one["label"] == "Coordinator · QA Work/web"
        # Unnamed (another workspace, or a failed read): the id stays.
        assert (
            world.as_("mia").get(f"/coordinators/project:{project}").json()["label"]
            == f"Coordinator · {WS}/web"
        )

        asked = _master_request(
            world.service, world.principal("mia"), "DELETE", "/api/work/tasks/1"
        )
        [request] = mia.get("/masters/requests", params={"workspace_id": WS}).json()["items"]
        assert request["id"] == asked and request["person"] == world.principal("mia")
        assert request["person_name"] == "Mia"
    finally:
        named.close()


def test_another_person_s_coordinator_is_not_found(world: World):
    project = _project(world)
    key = f"project:{project}"
    assert world.as_("mia").put(f"/coordinators/{key}", json={"enabled": True}).status_code == 200
    hers = f"{key}:{world.principal('mia')}"
    max_ = world.as_("max")
    for answer in (
        max_.get(f"/coordinators/{hers}"),
        max_.put(f"/coordinators/{hers}", json={"enabled": False}),
        max_.get(f"/coordinators/{hers}/log"),
        max_.post(f"/coordinators/{hers}/messages", json={"text": "Hello"}),
    ):
        assert answer.status_code == 404, answer.text
    # Her own key with her own person is hers.
    assert world.as_("mia").get(f"/coordinators/{hers}").json()["enabled"] is True
    # Carol, of ws-2, and Dave, without the feature, reach nothing of ws-1.
    for name in ("carol", WITHOUT_FEATURE):
        who = world.as_(name)
        assert who.get(f"/coordinators/{key}").status_code == 404
        assert who.get("/coordinators", params={"workspace_id": WS}).status_code == 404
    assert world.as_("mia").get("/coordinators/task:1").status_code == 422


def test_a_viewer_reads_their_coordinator_and_may_not_switch_it_on(world: World):
    project = _project(world)
    vera = world.as_("vera")
    assert vera.get(f"/coordinators/project:{project}").json()["enabled"] is False
    assert vera.put(f"/coordinators/project:{project}", json={"enabled": True}).status_code == 403


def test_a_member_talks_to_their_coordinator_and_in_a_thread(world: World, monkeypatch):
    project = _project(world)
    key = f"project:{project}"
    mia = world.as_("mia")
    calls = _recorded(monkeypatch)
    assert mia.post(f"/coordinators/{key}/messages", json={"text": "Hi"}).status_code == 422
    assert mia.put(f"/coordinators/{key}", json={"enabled": True}).status_code == 200
    said = mia.post(f"/coordinators/{key}/messages", json={"text": "What is left?"})
    assert said.status_code == 201, said.text
    entry = said.json()
    assert (entry["kind"], entry["text"]) == ("you", "What is left?")
    log = mia.get(f"/coordinators/{key}/log", params={"limit": 10}).json()
    assert entry["id"] in [e["id"] for e in log["entries"]]
    marked = mia.post(f"/coordinators/{key}/read", json={"up_to": entry["id"]})
    assert marked.json()["read_up_to"] == entry["id"]
    assert mia.post(f"/coordinators/{key}/wake").json()["key"] == key

    opened = mia.post(
        f"/coordinators/{key}/threads",
        json={"title": "Release", "text": "Plan it.", "project_ids": [project]},
    )
    assert opened.status_code == 201, opened.text
    thread = opened.json()["id"]
    assert [t["id"] for t in mia.get(f"/coordinators/{key}/threads").json()["items"]] == [thread]
    in_thread = mia.post(
        f"/coordinators/{key}/messages", json={"text": "And the docs?", "thread_id": thread}
    )
    assert in_thread.json()["thread_id"] == thread
    closed = mia.post(f"/coordinators/{key}/threads/{thread}/close")
    assert closed.status_code == 200 and closed.json()["status"] != "open"
    assert mia.get(f"/coordinators/{key}/proposals").json() == {"items": []}
    # A body never names a person.
    assert (
        mia.post(f"/coordinators/{key}/messages", json={"text": "x", "person": "max"}).status_code
        == 422
    )

    # The switch, two messages, the wake, a thread opened and closed: the read mark is none.
    changed = (WS, "updated", WORK_COORDINATOR, f"{world.principal('mia')}/{key}")
    assert [c[:4] for c in calls] == [changed] * 6
    assert [c[4] for c in calls] == [
        "Switched on",
        "Message",
        "Woken",
        f"Opened thread {thread}: Release",
        f"Message in thread {thread}",
        f"Closed thread {thread}: Release",
    ]
    # Max's own coordinator of the project has none of her threads.
    assert world.as_("max").get(f"/coordinators/{key}/threads").json() == {"items": []}
    # A PUT on a coordinator already on sets its recipe; it does not switch it on again.
    assert mia.put(f"/coordinators/{key}", json={"enabled": True}).status_code == 200
    assert mia.put(f"/coordinators/{key}", json={"enabled": False}).status_code == 200
    assert [c[4] for c in calls[6:]] == ["Recipe set", "Switched off"]


# -- requests ----------------------------------------------------------------------------


def test_an_approver_who_is_not_the_person_settles_only_a_request_that_names_them(
    tmp_path, monkeypatch
):
    """In a workspace as Nexus makes it (its admins a membership group): Mia's coordinator
    asks her to land a task, which takes an admin's right: Ada, a request approver of the
    project, settles it; Max, who is neither, is not found. A request Mia may settle
    herself names no one else."""
    with (
        grouped_iam() as grouped,
        document_root(tmp_path) as root,
        served_work(grouped.nexus, root, tmp_path, organisations=True) as service,
        activity() as changes,
    ):
        nexus = grouped.nexus
        as_ = Clients(build_app(nexus, service, by_nexus_id=True))
        try:
            world = World(nexus, service, changes, as_)
            project = _project(world)
            key = f"project:{project}"
            mia_id = "mia"  # calls name each person as Nexus does, by their Nexus id
            assert as_("mia").put(f"/coordinators/{key}", json={"enabled": True}).status_code == 200
            landing = _ask(service, mia_id, project, _task(world, project, "mia"), ["land"])
            # A move over no gate: her own right settles it.
            moving = _ask(service, mia_id, project, _task(world, project, "mia"), ["move:review"])
            params = {"workspace_id": WS}
            calls = _recorded(monkeypatch)

            mine = {
                r["id"]: r
                for r in as_("mia").get("/coordinators/requests", params=params).json()["items"]
            }
            assert set(mine) == {landing, moving}
            assert mine[landing]["needs"] == ["land"] and not mine[landing]["may_approve"]
            refused = as_("mia").post(f"/coordinators/requests/{landing}/approve", params=params)
            assert refused.status_code == 403, refused.text

            listed = as_("ada").get("/coordinators/requests", params=params).json()["items"]
            assert [r["id"] for r in listed] == [landing]
            assert listed[0]["may_approve"] and not listed[0]["yours"]
            other = as_("ada").post(f"/coordinators/requests/{moving}/approve", params=params)
            assert other.status_code == 404
            assert as_("max").get("/coordinators/requests", params=params).json() == {"items": []}
            for path in (f"{landing}/approve", f"{moving}/decline"):
                answer = as_("max").post(f"/coordinators/requests/{path}", params=params, json={})
                assert answer.status_code == 404, (path, answer.text)

            settled = as_("ada").post(f"/coordinators/requests/{landing}/approve", params=params)
            assert settled.status_code == 200, settled.text
            assert settled.json()["state"] != "open"
            declined = as_("mia").post(
                f"/coordinators/requests/{moving}/decline", params=params, json={"reason": "No."}
            )
            assert declined.json()["state"] == "declined"

            # The answered ones: only when asked for, and to their person alone.
            def read(name: str, **more) -> list[tuple[int, str]]:
                answer = as_(name).get("/coordinators/requests", params={**params, **more})
                assert answer.status_code == 200, answer.text
                return [(r["id"], r["state"]) for r in answer.json()["items"]]

            assert read("mia") == read("mia", answered=0) == []
            assert read("mia", answered=20) == [
                (moving, "declined"),
                (landing, settled.json()["state"]),
            ]
            assert read("mia", answered=1) == [(moving, "declined")]
            assert read("ada", answered=20) == read("max", answered=20) == []
            for wrong in (-1, 51, "x"):
                refused = as_("mia").get(
                    "/coordinators/requests", params={**params, "answered": wrong}
                )
                assert refused.status_code == 422, refused.text
            # Both changes are on Mia's coordinator, whoever settled the request: hers to read.
            changed = (WS, "updated", WORK_COORDINATOR, f"{mia_id}/{key}")
            assert [c[:4] for c in calls] == [changed, changed]
            assert calls[0][4].startswith(f"Approved request {landing}: ")
            assert calls[1][4].startswith(f"Declined request {moving}: ")
        finally:
            as_.close()


def test_a_request_settled_from_another_workspace_is_recorded_in_its_coordinator_s(
    world: World,
):
    """Mia works in ws-1 and ws-2 of one organisation: the requests list is the
    organisation's, so she settles her ws-1 coordinator's request from ws-2. The change is
    recorded in ws-1, where its coordinator is, and she reads it there."""
    world.nexus.grant("mia", "member", world.nexus.workspace(ORG, "ws-2"))
    project = _project(world)
    key = f"project:{project}"
    mia = world.as_("mia")
    assert mia.put(f"/coordinators/{key}", json={"enabled": True}).status_code == 200
    asked = _ask(
        world.service,
        world.principal("mia"),
        project,
        _task(world, project, "mia"),
        ["move:review"],
    )
    other = {"workspace_id": "ws-2"}
    listed = mia.get("/coordinators/requests", params=other).json()["items"]
    assert [(r["id"], r["workspace_id"]) for r in listed] == [(asked, WS)]

    declined = mia.post(f"/coordinators/requests/{asked}/decline", params=other, json={})
    assert declined.status_code == 200, declined.text
    assert declined.json()["workspace_id"] == WS
    seen = world.activity("mia", WORK_COORDINATOR)
    assert [(e.resource_id, e.summary.split(":")[0]) for e in seen][0] == (
        f"{world.principal('mia')}/{key}",
        f"Declined request {asked}",
    )
    page = world.changes.page(world.principal("mia"), "ws-2", resource_type=WORK_COORDINATOR)
    assert asyncio.run(page).entries == []


# -- Masters -----------------------------------------------------------------------------


def test_a_person_reads_starts_and_stops_their_own_master(world: World, monkeypatch):
    params = {"workspace_id": WS}
    olga = world.as_("olga")
    calls = _recorded(monkeypatch)
    state = olga.get("/masters", params=params)
    assert state.status_code == 200, state.text
    assert (state.json()["live"], state.json()["starting"]) == (False, False)
    # No agent session service here: the start is refused, saying why, or starts nothing.
    started = olga.post("/masters/start", params=params)
    assert started.status_code in (200, 422), started.text
    if started.status_code == 200:
        assert not started.json()["live"]
    stopped = olga.post("/masters/stop", params=params)
    assert stopped.status_code == 200 and not stopped.json()["live"]
    assert olga.get("/masters/requests", params=params).json() == {"items": []}
    assert olga.post("/masters/requests/1/approve", params=params, json={}).status_code == 404
    assert olga.get("/masters/requests/1/output", params=params).status_code == 404
    mine = (WS, "updated", WORK_MASTER, world.principal("olga"))
    assert [c[:4] for c in calls] == [mine] * (2 if started.status_code == 200 else 1)
    assert calls[-1][4] == "Stopped"
    # Carol, of ws-2 only, has no Master through ws-1; Dave has not the feature.
    for name in ("carol", WITHOUT_FEATURE):
        assert world.as_(name).get("/masters", params=params).status_code == 404, name
        assert world.as_(name).post("/masters/stop", params=params).status_code == 404, name


# -- Settings › Coordinators -------------------------------------------------------------


def test_an_org_admin_updates_the_settings_and_a_member_is_refused(world: World):
    project = _project(world)
    params = {"workspace_id": WS}
    olga = world.as_("olga")
    read = olga.get("/settings/coordinators", params=params)
    assert read.status_code == 200, read.text
    settings = read.json()
    changed = olga.put(
        "/settings/coordinators",
        params=params,
        json={**settings, "home_project": project, "quiet_minutes": settings["quiet_minutes"] + 5},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["home_project"] == project
    assert changed.json()["version"] > settings["version"]
    stale = olga.put("/settings/coordinators", params=params, json=settings)
    assert stale.status_code == 409, stale.text
    # Outside the domain's bounds: a 422 before the service, as a number past int64 would
    # fail to encode for a NATS client.
    for field, value in (
        ("wait_timeout_minutes", 0),
        ("idle_stop_minutes", 24 * 60 + 1),
        ("quiet_minutes", -1),
        ("max_open_threads", 2**63),
    ):
        answer = olga.put(
            "/settings/coordinators", params=params, json={**changed.json(), field: value}
        )
        assert answer.status_code == 422, (field, answer.text)
    # A body names no workspace.
    assert (
        olga.put(
            "/settings/coordinators", params=params, json={**changed.json(), "workspace_id": "x"}
        ).status_code
        == 422
    )
    for name in ("mia", "ada"):
        who = world.as_(name)
        assert who.get("/settings/coordinators", params=params).status_code in (403, 404)
        answer = who.put("/settings/coordinators", params=params, json=changed.json())
        assert answer.status_code in (403, 404), (name, answer.text)
    assert [e.resource_id for e in world.activity("olga", WORK_COORDINATOR_SETTINGS)] == ["-"]
    for name in ("mia", "ada"):
        assert world.activity(name, WORK_COORDINATOR_SETTINGS) == []


# -- the read cap ------------------------------------------------------------------------


def test_a_read_cap_on_access_services_refuses_each_coordinator_write(tmp_path):
    """``service:work`` at ``read`` in "<W> access", as Access › Services saves it: each
    write on a person's coordinators of the workspace is a 403; each read is a 200."""
    with (
        grouped_iam() as grouped,
        document_root(tmp_path) as root,
        served_work(grouped.nexus, root, tmp_path, organisations=True) as service,
        activity() as changes,
    ):
        nexus = grouped.nexus
        as_ = Clients(build_app(nexus, service))
        try:
            world = World(nexus, service, changes, as_)
            project = _project(world)
            key = f"project:{project}"
            mia = as_("mia")
            assert mia.put(f"/coordinators/{key}", json={"enabled": True}).status_code == 200
            said = mia.post(f"/coordinators/{key}/messages", json={"text": "Hello"}).json()
            thread = mia.post(
                f"/coordinators/{key}/threads", json={"title": "Release", "text": "Plan it."}
            ).json()
            asked = _ask(
                service,
                nexus.principal("mia"),
                project,
                _task(world, project, "mia"),
                ["move:done"],
            )
            _cap(nexus, grouped.access_policy_id)
            params = {"workspace_id": WS}
            writes: list[tuple[str, str, dict[str, Any]]] = [
                ("PUT", f"/coordinators/{key}", {"json": {"enabled": False}}),
                ("PUT", f"/coordinators/workspace:{WS}", {"json": {"enabled": True}}),
                ("POST", f"/coordinators/{key}/messages", {"json": {"text": "Again"}}),
                ("POST", f"/coordinators/{key}/read", {"json": {"up_to": said["id"]}}),
                ("POST", f"/coordinators/{key}/wake", {}),
                (
                    "POST",
                    f"/coordinators/{key}/threads",
                    {"json": {"title": "Other", "text": "Plan it."}},
                ),
                ("POST", f"/coordinators/{key}/threads/{thread['id']}/close", {}),
                ("POST", f"/coordinators/requests/{asked}/approve", {"params": params}),
                ("POST", f"/coordinators/requests/{asked}/decline", {"params": params, "json": {}}),
            ]
            for method, path, request in writes:
                answer = mia.request(method, path, **request)
                assert answer.status_code == 403, (method, path, answer.text)
            for path, request in (
                ("/coordinators", {"params": params}),
                (f"/coordinators/{key}", {}),
                (f"/coordinators/{key}/log", {}),
                (f"/coordinators/{key}/threads", {}),
                (f"/coordinators/{key}/proposals", {}),
                ("/coordinators/requests", {"params": params}),
            ):
                answer = mia.get(path, **request)
                assert answer.status_code == 200, (path, answer.text)
        finally:
            as_.close()


def _cap(nexus: NexusIam, policy_id: str) -> None:
    """``service:work`` at ``read`` in that access policy, as Access › Services saves it."""
    with as_service_account("api"):
        access = nexus.iam.get_policy(policy_id)
        nexus.iam.update_policy(
            access.id,
            expected_revision=access.revision,
            document=access_levels.with_levels(access.document, "cap", {"service:work": "read"}),
        )


def test_a_read_cap_of_the_organisation_refuses_each_master_and_settings_write(tmp_path):
    """``service:work`` at ``read`` in "<O> access": each write on the organisation's
    admin's Master and organisation coordinator is a 403 and each read a 200; Settings ›
    Coordinators are refused."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
    from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_container

    with (
        grouped_iam() as grouped,
        document_root(tmp_path) as root,
        served_work(grouped.nexus, root, tmp_path, organisations=True) as service,
        activity(),
    ):
        nexus = grouped.nexus
        nexus.user("olga")
        asyncio.run(MEMBERSHIPS.grant("olga", "admin", org_container(ORG)))
        nexus.give_features(nexus.principal("olga"), ["work"], nexus.workspace(ORG, WS))
        as_ = Clients(build_app(nexus, service))
        try:
            params = {"workspace_id": WS}
            olga = as_("olga")
            settings = olga.get("/settings/coordinators", params=params)
            assert settings.status_code == 200, settings.text
            assert olga.post("/masters/stop", params=params).status_code == 200
            ours = f"/coordinators/organisation:{ORG}"
            assert olga.put(ours, params=params, json={"enabled": True}).status_code == 200
            asked = _master_request(service, nexus.principal("olga"), "DELETE", "/api/work/tasks/1")
            _cap(nexus, grouped.org_access_policy_id)
            for path, request in (
                ("/masters/start", {}),
                ("/masters/new", {}),
                ("/masters/stop", {}),
                (f"/masters/requests/{asked}/approve", {"json": {}}),
                (f"/masters/requests/{asked}/deny", {"json": {}}),
            ):
                answer = olga.post(path, params=params, **request)
                assert answer.status_code == 403, (path, answer.text)
            for method, path, request in (
                ("PUT", ours, {"json": {"enabled": False}}),
                ("POST", f"{ours}/messages", {"json": {"text": "Hello"}}),
                ("POST", f"{ours}/wake", {}),
            ):
                answer = olga.request(method, path, params=params, **request)
                assert answer.status_code == 403, (method, path, answer.text)
            assert olga.get(ours, params=params).status_code == 200
            # Settings › Coordinators are an admin's page (``UpdateCoordinatorSettings``, an
            # admin action, reads them too): under the cap they are neither read nor written.
            answer = olga.put("/settings/coordinators", params=params, json=settings.json())
            assert answer.status_code in (403, 404), answer.text
            assert olga.get("/settings/coordinators", params=params).status_code in (403, 404)
            listed = olga.get("/masters/requests", params=params).json()["items"]
            assert [r["id"] for r in listed] == [asked]
            for path in ("/masters", f"/masters/requests/{asked}/output"):
                answer = olga.get(path, params=params)
                assert answer.status_code == 200, (path, answer.text)
        finally:
            as_.close()


# -- the activity's readers --------------------------------------------------------------


def test_a_coordinator_s_or_a_master_s_change_is_its_person_s_to_read(world: World):
    project = _project(world)
    access = IamReadAccess()
    mia = world.principal("mia")

    def readable(user: str, resource_type: str, ids: set[str]) -> set[str]:
        return asyncio.run(access.readable(world.principal(user), WS, resource_type, ids))

    coordinators = {
        f"{mia}/project:{project}",
        f"{mia}/workspace:{WS}",
        f"{mia}/workspace:ws-2",
        f"{mia}/project:x",
        f"{mia}/task:1",
        "project:1",
    }
    assert readable("mia", WORK_COORDINATOR, coordinators) == {
        f"{mia}/project:{project}",
        f"{mia}/workspace:{WS}",
    }
    for user in ("max", "ada", "carol", WITHOUT_FEATURE):
        assert readable(user, WORK_COORDINATOR, coordinators) == set(), user
    masters = {mia, f"{mia}/x"}
    for user in ("max", "ada", "carol", WITHOUT_FEATURE):
        assert readable(user, WORK_MASTER, masters) == set(), user
    assert readable("olga", WORK_COORDINATOR_SETTINGS, {"-", "x"}) == {"-"}
    assert readable("ada", WORK_COORDINATOR_SETTINGS, {"-"}) == set()


# -- OpenAPI -----------------------------------------------------------------------------


def test_the_routes_have_typed_request_and_response_models(world: World):
    paths = build_app(world.nexus, world.service).openapi()["paths"]
    ours = {p: v for p, v in paths.items() if "/coordinators" in p or "/masters" in p}
    assert len([m for v in ours.values() for m in v]) == 24
    for path, methods in ours.items():
        for method, operation in methods.items():
            answer = operation["responses"].get("200") or operation["responses"].get("201")
            assert answer is not None, (method, path)
            assert "$ref" in answer["content"]["application/json"]["schema"], (method, path)
