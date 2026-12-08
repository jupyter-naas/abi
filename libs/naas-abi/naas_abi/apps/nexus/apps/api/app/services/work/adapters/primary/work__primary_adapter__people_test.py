"""The people of a task's notes and history, by name: the routes name each person as
Nexus names them now, and only the people of the task's workspace.

The people and workspaces are those of ``services/work/testing.py``. A person's
``by_id`` is their IAM principal; Nexus knows them by their id ("max").
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

import pytest
from naas_abi.apps.nexus.apps.api.app.models import UserModel
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__models import (  # noqa: E501
    EventResponse,
    NoteResponse,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__people import (  # noqa: E501
    PeopleNames,
    Person,
    SqlPeople,
    named,
)
from naas_abi.apps.nexus.apps.api.app.services.work.testing import (
    Clients,
    Directory,
    activity,
    build_app,
    directory,
    document_root,
    served_work,
    work_iam,
)
from naas_abi_core.engine.call_context import as_service_account
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


@dataclass
class World:
    nexus: NexusIam
    users: Directory
    as_: Clients


@pytest.fixture
def world(tmp_path) -> Iterator[World]:
    users = directory()
    with (
        work_iam() as nexus,
        document_root(tmp_path) as root,
        served_work(nexus, root, tmp_path) as service,
        activity(),
    ):
        clients = Clients(build_app(nexus, service, users=users))
        try:
            yield World(nexus, users, clients)
        finally:
            clients.close()


def _task(as_: Clients) -> int:
    project = as_("ada").post("/workspaces/ws-1/projects", json={"name": "web"})
    assert project.status_code == 201, project.text
    task = as_("ada").post(
        f"/projects/{project.json()['id']}/tasks", json={"title": "Fix the login"}
    )
    assert task.status_code == 201, task.text
    return int(task.json()["id"])


def _act(who: Any, task_id: int, note: str) -> dict[str, Any]:
    """``who`` moves the task to Review and adds a note; the note's answer."""
    moved = who.post(f"/tasks/{task_id}/move", json={"stage": "review"})
    assert moved.status_code == 200, moved.text
    added = who.post(f"/tasks/{task_id}/notes", json={"body": note})
    assert added.status_code == 201, added.text
    return added.json()


def _moves(read: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for e in read["history"] if e["kind"] == "moved"]


def test_a_move_and_a_note_name_the_person_for_every_reader(world: World) -> None:
    task_id = _task(world.as_)
    note = _act(world.as_("max"), task_id, "Ready for review")
    max_ = world.nexus.principal("max")
    assert (note["by_id"], note["by_name"], note["by_you"]) == (max_, "Max", True)

    for reader in ("vera", "mia", "ada"):
        read = world.as_(reader).get(f"/tasks/{task_id}")
        assert read.status_code == 200, read.text
        (moved,) = _moves(read.json())
        (written,) = read.json()["notes"]
        assert (moved["by_id"], moved["by_name"], moved["by_you"]) == (max_, "Max", False)
        assert (written["by_id"], written["by_name"], written["by_you"]) == (max_, "Max", False)
        notes = world.as_(reader).get(f"/tasks/{task_id}/notes").json()["items"]
        assert [n["by_name"] for n in notes] == ["Max"]
        history = world.as_(reader).get(f"/tasks/{task_id}/history").json()["items"]
        assert {e["by_name"] for e in history if e["kind"] == "moved"} == {"Max"}

    # Max reads his own lines as his.
    read = world.as_("max").get(f"/tasks/{task_id}").json()
    assert [e["by_you"] for e in _moves(read)] == [True]
    assert [n["by_you"] for n in read["notes"]] == [True]
    notes = world.as_("max").get(f"/tasks/{task_id}/notes").json()["items"]
    assert [n["by_you"] for n in notes] == [True]
    history = world.as_("max").get(f"/tasks/{task_id}/history").json()["items"]
    assert {e["by_you"] for e in history if e["kind"] == "moved"} == {True}


def test_a_renamed_person_shows_their_new_name(world: World) -> None:
    task_id = _task(world.as_)
    _act(world.as_("max"), task_id, "Ready for review")
    world.users.add("max", "Max Planck")
    read = world.as_("vera").get(f"/tasks/{task_id}").json()
    assert [e["by_name"] for e in _moves(read)] == ["Max Planck"]
    assert [n["by_name"] for n in read["notes"]] == ["Max Planck"]


def test_a_person_of_another_workspace_is_not_named(world: World) -> None:
    """carol, an admin of ws-2, was a member of ws-1 when she acted there: once she left
    it, ws-1's readers see a person, and her id only."""
    nexus = world.nexus
    ws1 = nexus.workspace("org-1", "ws-1")
    nexus.grant("carol", "member", ws1)
    task_id = _task(world.as_)
    _act(world.as_("carol"), task_id, "Done on my side")
    assert [e["by_name"] for e in _moves(world.as_("ada").get(f"/tasks/{task_id}").json())] == [
        "Carol"
    ]

    with as_service_account("api"):
        assert nexus.iam.detach_policy("builtin.member", nexus.principal("carol"), ws1)

    read = world.as_("ada").get(f"/tasks/{task_id}")
    assert read.status_code == 200, read.text
    (moved,) = _moves(read.json())
    (written,) = read.json()["notes"]
    carol = nexus.principal("carol")
    assert (moved["by_id"], moved["by_name"]) == (carol, None)
    assert (written["by_id"], written["by_name"]) == (carol, None)
    notes = world.as_("ada").get(f"/tasks/{task_id}/notes").json()["items"]
    assert [n["by_name"] for n in notes] == [None]
    history = world.as_("ada").get(f"/tasks/{task_id}/history").json()["items"]
    assert {e["by_name"] for e in history if e["by_id"] == carol} == {None}


def test_a_person_nexus_does_not_know_is_not_named_by_their_id(world: World) -> None:
    task_id = _task(world.as_)
    _act(world.as_("max"), task_id, "Ready for review")
    del world.users.users["max"]
    read = world.as_("vera").get(f"/tasks/{task_id}").json()
    max_ = world.nexus.principal("max")
    assert [(e["by_id"], e["by_name"]) for e in _moves(read)] == [(max_, None)]


def test_a_failed_read_of_the_names_still_gives_the_task(world: World) -> None:
    task_id = _task(world.as_)
    _act(world.as_("max"), task_id, "Ready for review")
    world.users.fail = True
    read = world.as_("vera").get(f"/tasks/{task_id}")
    assert read.status_code == 200, read.text
    assert [e["by_name"] for e in _moves(read.json())] == [None]
    assert [n["by_name"] for n in read.json()["notes"]] == [None]
    added = world.as_("max").post(f"/tasks/{task_id}/notes", json={"body": "Again"})
    assert added.status_code == 201, added.text
    assert added.json()["by_name"] is None


def _event(by_id: str | None, by_name: str | None) -> EventResponse:
    return EventResponse.model_validate(
        {
            "id": "e",
            "task_id": 1,
            "kind": "moved",
            "author": "you",
            "at": "2026-12-07T00:00:00Z",
            "by_id": by_id,
            "by_name": by_name,
            "source": "ready",
            "target": "review",
            "field": None,
        }
    )


def test_named_gives_the_name_read_and_never_an_id_as_a_name() -> None:
    events = [
        _event("max", "max"),  # a person: their id as the recorded name
        _event("left", "left"),  # a person the caller may not see
        _event("ci", "Build bot"),  # a service account with a name of its own
        _event("engine", "engine"),  # one whose name is its id
        _event(None, None),
    ]
    found = named(events, {"max": "Max", "left": None}, caller="max")
    assert [e.by_name for e in found] == ["Max", None, "Build bot", None, None]
    assert [e.by_id for e in found] == ["max", "left", "ci", "engine", None]
    assert [e.by_you for e in found] == [True, False, False, False, False]
    note = NoteResponse.model_validate(
        {
            "id": 1,
            "task_id": 1,
            "author": "you",
            "kind": "note",
            "body": "Hi",
            "created_at": "2026-12-07T00:00:00Z",
            "by_id": "max",
            "by_name": "max",
        }
    )
    assert named([note], {}, caller="ada")[0].by_name is None


@pytest.mark.asyncio
async def test_nexus_users_are_found_by_their_id_or_their_principal() -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: cast(Any, UserModel.__table__).create(sync))
    now = datetime(2026, 1, 1)
    async with AsyncSession(engine) as db:
        people = (
            ("u-old", "usr_linked", None),
            ("usr_idp", "usr_idp", None),
            ("u-other", None, None),
            ("usr_gone", "usr_gone", now),  # a deleted account: its row stays
        )
        for uid, principal, deleted in people:
            db.add(
                UserModel(
                    id=uid,
                    email=f"{uid}@example.com",
                    name=uid.upper(),
                    principal_id=principal,
                    created_at=now,
                    updated_at=now,
                    deleted_at=deleted,
                )
            )
        await db.commit()
        found = await SqlPeople(db)(["usr_linked", "usr_idp", "usr_gone", "nobody"])
        assert sorted(found, key=lambda p: p.id) == [
            Person("u-old", "usr_linked", "U-OLD", "u-old@example.com"),
            Person("usr_idp", "usr_idp", "USR_IDP", "usr_idp@example.com"),
        ]
        assert await SqlPeople(db)([]) == []
    await engine.dispose()


def test_a_person_without_a_name_is_named_by_their_email() -> None:
    assert Person("u", None, " ", "u@example.com").label == "u@example.com"
    assert Person("u", None, None, None).label is None


class _Roles:
    """``WorkspaceService.roles_in`` that gives the roles it is told, and keeps what it
    was asked."""

    def __init__(self, held: dict[str, str]) -> None:
        self.held = held
        self.asked: list[str] = []

    async def roles_in(self, workspace_id: str, user_ids: Any) -> dict[str, str]:
        self.asked.extend(user_ids)
        return {u: self.held[u] for u in user_ids if u in self.held}


@pytest.mark.asyncio
async def test_a_linked_platform_admin_is_named_and_iam_is_asked_only_for_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A linked user (row id ``u-old``, principal ``usr_linked``) that IAM names a
    platform admin by their principal is named. The users table names them: IAM is not
    asked for their subject. A legacy principal the table does not name is."""
    from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
        work__primary_adapter__people as people_module,
    )

    legacy = "usr_" + "0" * 26
    asked_iam: list[list[str]] = []

    def subjects(principal_ids: Any) -> dict[str, str]:
        asked_iam.append(list(principal_ids))
        return {legacy: "max"}

    async def allowed(*_args: Any, **_kwargs: Any) -> bool:
        return True

    monkeypatch.setattr(people_module, "_subjects", subjects)
    monkeypatch.setattr(people_module.authz.AUTHZ, "allowed", allowed)
    directory = Directory()
    directory.users["u-old"] = Person("u-old", "usr_linked", "Old Admin", "old@example.com")
    directory.add("max")
    roles = _Roles({"usr_linked": "admin", "max": "member"})
    names = PeopleNames(directory, cast(Any, roles))

    found = await names(None, "ws-1", ["usr_linked", legacy, None])

    assert found == {"usr_linked": "Old Admin", legacy: "Max"}
    assert asked_iam == [[legacy]]
    assert sorted(roles.asked) == ["max", "u-old", "usr_linked"]


def test_the_board_gives_the_caller_as_a_task_owner_id_names_them(world: World) -> None:
    """The board's "Mine" filter compares ``owner_id`` with ``you``: the caller's IAM
    principal, which is not their Nexus user id."""
    project = world.as_("ada").post("/workspaces/ws-1/projects", json={"name": "web"})
    assert project.status_code == 201, project.text
    created = world.as_("max").post(
        f"/projects/{project.json()['id']}/tasks", json={"title": "Fix the login"}
    )
    assert created.status_code == 201, created.text
    max_ = world.nexus.principal("max")
    assert max_ != "max"

    board = world.as_("max").get("/workspaces/ws-1/board")
    assert board.status_code == 200, board.text
    assert board.json()["you"] == max_
    (task,) = board.json()["tasks"]
    assert task["owner_id"] == board.json()["you"]

    other = world.as_("vera").get("/workspaces/ws-1/board").json()
    assert other["you"] == world.nexus.principal("vera")
    assert [t["owner_id"] for t in other["tasks"]] != [other["you"]]

    named = world.as_("max").get(f"/workspaces/ws-1/board?task_id={task['id']}").json()
    assert named["you"] == max_
    # The task panel gives it too: a run's agent session names its owner the same way.
    detail = world.as_("max").get(f"/tasks/{task['id']}").json()
    assert detail["you"] == max_
