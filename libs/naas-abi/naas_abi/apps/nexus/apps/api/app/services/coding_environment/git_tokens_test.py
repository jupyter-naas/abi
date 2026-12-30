"""The git tokens that Nexus gives out stay known to the engine by name, through the real
router on a real database with the real migration."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from naas_abi.apps.nexus.apps.api.app.core.database import (
    get_db,
    split_statements,
)
from naas_abi.apps.nexus.apps.api.app.models import (
    CodingEnvironmentModel,
    CodingGitTokenModel,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment import git_tokens
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__FastAPI_test import (  # noqa: E501
    MONOREPO,
    WS,
    Client,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import code_iam
from naas_abi.apps.nexus.apps.api.app.services.iam import container_names, policy_tree
from sqlalchemy import select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

pytestmark = pytest.mark.usefixtures("engine_iam")

MIGRATION = Path(git_tokens.__file__).parents[3] / "migrations" / "0093_coding_git_tokens.sql"


class World:
    def __init__(self, client: Client, url: str) -> None:
        self.client = client
        self.url = url
        self.engine = create_async_engine(url, poolclass=NullPool)
        self.uses = git_tokens.NexusGitTokens(url)

        async def db():
            async with AsyncSession(self.engine, expire_on_commit=False) as session:
                yield session

        client.http.app.dependency_overrides[get_db] = db  # type: ignore[attr-defined]

    def run(self, work):
        async def go():
            async with AsyncSession(self.engine, expire_on_commit=False) as db:
                found = await work(db)
                await db.commit()
                return found

        return asyncio.run(go())

    def rows(self) -> list[CodingGitTokenModel]:
        async def read(db):
            return list((await db.scalars(select(CodingGitTokenModel))).all())

        return self.run(read)

    def forge_tokens(self) -> set[str]:
        adapter = self.client.source_control.adapter
        return {name for names in adapter._git_tokens.values() for name in names}  # type: ignore[attr-defined]


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    url = f"sqlite+aiosqlite:///{tmp_path / 'nexus.db'}"

    async def tables() -> None:
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.run_sync(CodingEnvironmentModel.__table__.create)
            for _start in range(2):  # it runs at each start
                for statement in split_statements(MIGRATION.read_text()):
                    await conn.execute(text(statement))
        await engine.dispose()

    asyncio.run(tables())
    with code_iam() as nexus:
        yield World(Client(nexus), url)


def test_the_table_is_the_models(w: World) -> None:
    def columns(conn) -> set[str]:
        from sqlalchemy import inspect

        return {c["name"] for c in inspect(conn).get_columns("coding_git_tokens")}

    async def read() -> set[str]:
        async with w.engine.connect() as conn:
            return await conn.run_sync(columns)

    assert asyncio.run(read()) == set(CodingGitTokenModel.__table__.columns.keys())


def test_the_token_of_a_clone_is_in_use_until_its_environment_ends(w: World) -> None:
    environment = w.client.provision(repo_id=MONOREPO)

    (row,) = w.rows()
    assert (row.user_id, row.environment_id, row.expires_at) == (
        "member",
        environment["id"],
        None,
    )
    assert w.forge_tokens() == {row.name} == w.uses.held_git_tokens()

    gone = w.client.delete(f"/{environment['id']}", params={"workspace_id": WS})
    assert gone.status_code == 200, gone.text
    assert w.rows() == [] and w.forge_tokens() == set()
    assert w.uses.held_git_tokens() == set()


def test_an_environment_ends_also_when_the_forge_does_not_answer(w: World, monkeypatch) -> None:
    environment = w.client.provision(repo_id=MONOREPO)

    def fails(**_kwargs):
        raise ConnectionError("no answer")

    monkeypatch.setattr(w.client.source_control.adapter, "revoke_git_token", fails)
    gone = w.client.delete(f"/{environment['id']}", params={"workspace_id": WS})
    assert gone.status_code == 200, gone.text
    # Nothing uses it now: the engine's sweep revokes it.
    assert w.uses.held_git_tokens() == set() and len(w.forge_tokens()) == 1


class _Breaks:
    """The database stops at the commit number ``at`` of a request."""

    def __init__(self, w: World, at: int) -> None:
        async def db():
            async with AsyncSession(w.engine, expire_on_commit=False) as session:
                commit, done = session.commit, 0

                async def counted() -> None:
                    nonlocal done
                    done += 1
                    if done >= at:
                        raise OperationalError("COMMIT", {}, Exception("no answer"))
                    await commit()

                session.commit = counted  # type: ignore[method-assign]
                yield session

        w.client.http.app.dependency_overrides[get_db] = db  # type: ignore[attr-defined]


def _provision(w: World):
    return w.client.post(
        "",
        json={
            "workspace_id": WS,
            "name": "dev",
            "template_id": "tmpl-default",
            "repo_id": MONOREPO,
        },
    )


def _sandbox(w: World):
    return w.client.post(
        "/sandbox/runtime", params={"workspace_id": WS, "repo_id": MONOREPO, "branch": "main"}
    )


def _environments(w: World) -> list:
    return w.client.environments.adapter.list_all_environments()


def test_a_token_that_cannot_be_recorded_starts_nothing(w: World) -> None:
    _Breaks(w, at=1)

    answer = _provision(w)
    assert (answer.status_code, "recorded" in answer.text) == (503, True), answer.text
    runtime = _sandbox(w).json()
    assert (runtime["ensured"], "recorded" in runtime["detail"]) == (False, True)

    assert _environments(w) == []
    assert w.rows() == [] and w.forge_tokens() == set()


@pytest.mark.parametrize("start", [_provision, _sandbox])
def test_a_clone_keeps_its_token_when_its_environment_is_not_recorded(w: World, start) -> None:
    _Breaks(w, at=2)  # the name is saved, then the environment's row is not

    assert start(w).status_code == 200

    assert len(_environments(w)) == 1
    (row,) = w.rows()
    assert row.environment_id is None
    assert w.uses.held_git_tokens() == {row.name} == w.forge_tokens()


@pytest.mark.parametrize("start", [_provision, _sandbox])
def test_an_environment_that_does_not_start_ends_its_token(w: World, start, monkeypatch) -> None:
    from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
        ProvisionFailedError,
    )

    seen: list[set[str]] = []

    def fails(**_kwargs):
        seen.append(w.uses.held_git_tokens())  # in use before anything clones
        raise ProvisionFailedError("no place")

    monkeypatch.setattr(w.client.environments.adapter, "provision", fails)
    start(w)

    assert len(seen) == 1 and len(seen[0]) == 1
    assert w.rows() == [] and w.forge_tokens() == set()


def test_the_name_is_tied_to_the_sandbox_runtime(w: World) -> None:
    runtime = _sandbox(w).json()
    (row,) = w.rows()
    assert (row.environment_id, row.expires_at) == (runtime["environment_id"], None)


def test_a_deletion_that_fails_keeps_the_token_in_use(w: World, monkeypatch) -> None:
    from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
        CodingEnvironmentError,
    )

    environment = w.client.provision(repo_id=MONOREPO)

    def fails(**_kwargs):
        raise CodingEnvironmentError("no answer")

    monkeypatch.setattr(w.client.environments.adapter, "delete", fails)
    answer = w.client.delete(f"/{environment['id']}", params={"workspace_id": WS})
    assert answer.status_code == 502, answer.text
    assert w.uses.held_git_tokens() == w.forge_tokens() and len(w.forge_tokens()) == 1


def test_an_environment_that_is_gone_already_is_forgotten(w: World) -> None:
    environment = w.client.provision(repo_id=MONOREPO)
    w.client.environments.adapter.delete(workspace_id=environment["id"])

    answer = w.client.delete(f"/{environment['id']}", params={"workspace_id": WS})

    assert answer.status_code == 404, answer.text
    assert w.rows() == [] and w.forge_tokens() == set()


def test_the_environment_of_someone_else_is_not_forgotten(w: World) -> None:
    environment = w.client.provision(repo_id=MONOREPO)
    names = w.forge_tokens()

    answer = w.client.as_user("other").delete(f"/{environment['id']}", params={"workspace_id": WS})

    assert answer.status_code in (403, 404), answer.text
    assert w.uses.held_git_tokens() == names == w.forge_tokens()


def test_the_deletion_by_an_administrator_ends_the_use(w: World, monkeypatch) -> None:
    """The System page: the administrator cannot revoke the owner's token, and the
    engine's sweep does, as nothing uses it."""
    from naas_abi.apps.nexus.apps.api.app.core import database
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin import factory
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.coding_environment_resources import (  # noqa: E501
        CodingEnvironmentResources,
    )
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.port import SourceUnavailable
    from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
        CodingEnvironmentError,
    )
    from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
        CodingEnvironmentService,
    )
    from sqlalchemy.ext.asyncio import async_sessionmaker

    environment = w.client.provision(repo_id=MONOREPO)
    names = w.forge_tokens()
    monkeypatch.setattr(database, "AsyncSessionLocal", async_sessionmaker(w.engine))
    adapter = w.client.environments.adapter
    resources = CodingEnvironmentResources(
        CodingEnvironmentService(adapter), factory._forgetting_environment
    )

    def delete() -> None:
        asyncio.run(resources.delete(f"environments/{environment['id']}"))

    def fails(**_kwargs):
        raise CodingEnvironmentError("no answer")

    with monkeypatch.context() as patch:
        patch.setattr(adapter, "delete", fails)
        with pytest.raises(SourceUnavailable):
            delete()
        assert w.uses.held_git_tokens() == names

    with monkeypatch.context() as patch:  # nothing is deleted without the database
        gone = create_async_engine("sqlite+aiosqlite:////nowhere/nexus.db", poolclass=NullPool)
        patch.setattr(database, "AsyncSessionLocal", async_sessionmaker(gone))
        with pytest.raises(SourceUnavailable):
            delete()
        assert len(_environments(w)) == 1

    delete()
    assert _environments(w) == [] and w.rows() == []
    assert w.uses.held_git_tokens() == set() and w.forge_tokens() == names


def test_a_token_for_a_computer_is_in_use_until_its_end(w: World) -> None:
    answer = w.client.post("/git-token", json={"workspace_id": WS, "repo_id": MONOREPO})
    assert answer.status_code == 200, answer.text
    ends = datetime.fromisoformat(answer.json()["expires_at"])
    days = timedelta(days=git_tokens.PERSONAL_TOKEN_DAYS)
    assert abs(ends - datetime.now(UTC) - days) < timedelta(minutes=1)

    (row,) = w.rows()
    assert (row.user_id, row.environment_id) == ("member", None)
    # The name only: the token itself is nowhere.
    values = {str(getattr(row, c)) for c in CodingGitTokenModel.__table__.columns.keys()}
    assert answer.json()["token"] not in values
    assert w.uses.held_git_tokens() == {row.name}

    async def end(db) -> None:
        await db.execute(update(CodingGitTokenModel).values(expires_at=datetime(2020, 1, 1)))

    w.run(end)
    assert w.uses.held_git_tokens() == set()
    # The next one drops the row of the ended one.
    w.client.post("/git-token", json={"workspace_id": WS, "repo_id": MONOREPO})
    assert [r.name for r in w.rows()] == list(w.uses.held_git_tokens())


def test_an_environment_that_nexus_does_not_know_holds_nothing(w: World) -> None:
    async def add(db) -> None:
        await git_tokens.remember_for_environment(
            db, "abi-a-1", user_id="member", environment_id="gone"
        )

    w.run(add)
    assert w.uses.held_git_tokens() == set()


def test_a_forge_without_tokens_leaves_no_row(w: World) -> None:
    from naas_abi_core.services.source_control.SourceControlPorts import GitToken

    async def add(db):
        await git_tokens.remember_for_environment(db, None, user_id="member", environment_id="e-1")
        return await git_tokens.remember_for_person(
            db, GitToken(name="", token=""), user_id="member"
        )

    assert w.run(add) is None
    assert w.rows() == []


def test_an_error_is_never_an_empty_answer(tmp_path: Path) -> None:
    """The engine then revokes nothing as unused."""
    uses = git_tokens.NexusGitTokens(f"sqlite+aiosqlite:///{tmp_path / 'empty.db'}")
    with pytest.raises(OperationalError):
        uses.held_git_tokens()
    with pytest.raises(OperationalError):
        uses.ready()


def test_the_rights_are_whole_once_both_moves_are_recorded(w: World) -> None:
    async def table(db) -> None:
        await db.execute(text("CREATE TABLE iam_migrations (name TEXT PRIMARY KEY)"))

    async def record(db, name: str) -> None:
        await db.execute(text("INSERT INTO iam_migrations VALUES (:n)"), {"n": name})

    w.run(table)
    assert not w.uses.ready()
    w.run(lambda db: record(db, policy_tree.MIGRATION_NAME))
    assert not w.uses.ready()
    w.run(lambda db: record(db, container_names.MIGRATION_NAME))
    assert w.uses.ready()
