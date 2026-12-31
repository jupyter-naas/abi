"""The git tokens that Nexus gives out stay known to the engine by name, on a real database
with the real migration.

Code makes no environment any more. The ones that exist (``World.environment`` makes one as
the runtimes do) keep their token until an administrator deletes them (the System page).
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from naas_abi.apps.nexus.apps.api.app.core import database
from naas_abi.apps.nexus.apps.api.app.core.database import (
    get_db,
    split_statements,
)
from naas_abi.apps.nexus.apps.api.app.models import (
    CodingEnvironmentModel,
    CodingGitTokenModel,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment import git_tokens
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__repositories_test import (  # noqa: E501
    MONOREPO,
    WS,
    Client,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import code_iam
from naas_abi.apps.nexus.apps.api.app.services.iam import container_names, policy_tree
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    CodingEnvironmentError,
    WorkspaceNotFoundError,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
    CodingEnvironmentService,
)
from sqlalchemy import select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.concurrency import run_in_threadpool

pytestmark = pytest.mark.usefixtures("engine_iam")

ADDRESS = "http://runtime-member-dev:8378"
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

    def sessions(self) -> async_sessionmaker:
        return async_sessionmaker(self.engine, expire_on_commit=False)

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

    def environment(self, *, user_id: str = "member", address: str | None = ADDRESS) -> str:
        """An environment of ``user_id`` with a clone, and its git token: its id."""
        repos = self.client.source_control
        repos.adapter.ensure_user(external_id=user_id, email="m@example.com", username=user_id)
        minted = repos.adapter.mint_revocable_git_token(user_id=user_id)
        made = self.client.environments.adapter.provision(
            user_id=user_id, template_id="tmpl-default", name="dev", params=None
        )

        async def record(db) -> None:
            await git_tokens.reserve(db, repos, minted.name, user_id=user_id)
            db.add(
                CodingEnvironmentModel(
                    id=made.id, workspace_id=WS, user_id=user_id, sidecar_base=address
                )
            )
            await git_tokens.remember_for_environment(
                db, minted.name, user_id=user_id, environment_id=made.id
            )

        self.run(record)
        return made.id

    def delete(self, environment_id: str) -> None:
        """The deletion of the System page, without its confirmation and its audit."""
        service = CodingEnvironmentService(self.client.environments.adapter)

        async def work() -> None:
            async with git_tokens.ending(environment_id, service):
                await run_in_threadpool(service.delete, workspace_id=environment_id)

        asyncio.run(work())

    def forge_tokens(self) -> set[str]:
        adapter = self.client.source_control.adapter
        return {name for names in adapter._git_tokens.values() for name in names}  # type: ignore[attr-defined]


@pytest.fixture
def w(tmp_path: Path, monkeypatch) -> Iterator[World]:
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
        world = World(Client(nexus), url)
        monkeypatch.setattr(database, "AsyncSessionLocal", world.sessions())
        yield world


def test_the_table_is_the_models(w: World) -> None:
    def columns(conn) -> set[str]:
        from sqlalchemy import inspect

        return {c["name"] for c in inspect(conn).get_columns("coding_git_tokens")}

    async def read() -> set[str]:
        async with w.engine.connect() as conn:
            return await conn.run_sync(columns)

    assert asyncio.run(read()) == set(CodingGitTokenModel.__table__.columns.keys())


def test_the_token_of_a_clone_is_in_use_until_its_environment_ends(w: World) -> None:
    environment = w.environment()

    (row,) = w.rows()
    assert (row.user_id, row.environment_id, row.expires_at) == ("member", environment, None)
    assert w.forge_tokens() == {row.name} == w.uses.held_git_tokens()

    w.delete(environment)

    assert w.rows() == [] and w.uses.held_git_tokens() == set()
    # An administrator cannot revoke it: the engine's sweep does, as nothing uses it.
    assert w.forge_tokens() == {row.name}


class _Breaks:
    """The database stops at the commit number ``at`` of a session."""

    def __init__(self, w: World, at: int, monkeypatch) -> None:
        class Session(AsyncSession):
            done = 0

            async def commit(self) -> None:
                self.done += 1
                if self.done >= at:
                    raise OperationalError("COMMIT", {}, Exception("no answer"))
                await super().commit()

        self.sessions = async_sessionmaker(w.engine, class_=Session, expire_on_commit=False)
        monkeypatch.setattr(database, "AsyncSessionLocal", self.sessions)


def _environments(w: World) -> list:
    return w.client.environments.adapter.list_all_environments()


def test_a_token_that_cannot_be_recorded_is_revoked(w: World, monkeypatch) -> None:
    broken = _Breaks(w, 1, monkeypatch).sessions
    repos = w.client.source_control
    repos.adapter.ensure_user(external_id="member", email="m@e.com", username="member")
    minted = repos.adapter.mint_revocable_git_token(user_id="member")
    ended: list[str] = []
    monkeypatch.setattr(repos, "revoke_git_token", lambda *, name: ended.append(name))

    async def reserve() -> None:
        async with broken() as db:
            await git_tokens.reserve(db, repos, minted.name, user_id="member")

    with pytest.raises(git_tokens.TokenNotRecorded):
        asyncio.run(reserve())
    assert w.rows() == [] and ended == [minted.name]


def test_no_transaction_is_open_while_the_backend_deletes(w: World, monkeypatch) -> None:
    """Another connection writes at that time, and the tokens have an end by then:
    what stops here leaves none in use for ever."""
    environment = w.environment()
    adapter = w.client.environments.adapter
    real, seen = adapter.delete, []

    def delete(**kwargs):
        async def write(db) -> None:
            await db.execute(text("PRAGMA busy_timeout = 0"))
            await db.execute(text("CREATE TABLE other_work (id TEXT)"))

        w.run(write)
        seen.extend((row.expires_at is not None) for row in w.rows())
        assert w.uses.held_git_tokens() == w.forge_tokens()
        real(**kwargs)

    monkeypatch.setattr(adapter, "delete", delete)
    w.delete(environment)

    assert seen == [True]
    assert w.rows() == []


def test_a_deletion_that_the_database_does_not_finish_leaves_an_end(w: World, monkeypatch) -> None:
    environment = w.environment()
    _Breaks(w, 2, monkeypatch)

    with pytest.raises(OperationalError):
        w.delete(environment)

    assert _environments(w) == []
    (row,) = w.rows()
    assert row.expires_at is not None


def _ended_keys(monkeypatch) -> list[tuple[str, str | None]]:
    ended: list[tuple[str, str | None]] = []

    async def revoke(user_id: str, sidecar_base: str | None) -> int:
        ended.append((user_id, sidecar_base))
        return 1

    monkeypatch.setattr(git_tokens.agent_credentials, "arevoke_agent_keys", revoke)
    return ended


@pytest.mark.parametrize("gone_before", [False, True])
def test_the_key_of_the_agent_ends_with_the_environment(
    w: World, monkeypatch, gone_before: bool
) -> None:
    ended = _ended_keys(monkeypatch)
    environment = w.environment()

    if gone_before:
        w.client.environments.adapter.delete(workspace_id=environment)
        with pytest.raises(WorkspaceNotFoundError):
            w.delete(environment)
    else:
        w.delete(environment)

    assert w.rows() == [] and ended == [("member", ADDRESS)]


@pytest.mark.parametrize("address", [ADDRESS, None])
@pytest.mark.parametrize(
    ("other_of", "ends"), [("member", False), ("other", True)], ids=["same person", "another"]
)
def test_a_key_that_another_environment_has_too_stays(
    w: World, monkeypatch, address: str | None, other_of: str, ends: bool
) -> None:
    """The environment was made again with the same name: the same address, the same key."""
    ended = _ended_keys(monkeypatch)
    environment = w.environment(address=address)

    async def made_again(db) -> None:
        db.add(
            CodingEnvironmentModel(
                id="again", workspace_id=WS, user_id=other_of, sidecar_base=address
            )
        )

    w.run(made_again)
    w.delete(environment)

    assert w.rows() == [] and ended == ([("member", address)] if ends else [])


def test_a_deletion_that_fails_keeps_the_token_in_use(w: World, monkeypatch) -> None:
    environment = w.environment()

    def fails(**_kwargs):
        raise CodingEnvironmentError("no answer")

    monkeypatch.setattr(w.client.environments.adapter, "delete", fails)
    with pytest.raises(CodingEnvironmentError):
        w.delete(environment)
    assert w.uses.held_git_tokens() == w.forge_tokens() and len(w.forge_tokens()) == 1
    assert [row.expires_at for row in w.rows()] == [None]


@pytest.mark.parametrize("gone_before", [False, True])
def test_the_deletion_by_an_administrator_ends_the_use(
    w: World, monkeypatch, gone_before: bool
) -> None:
    """The System page: the administrator cannot revoke the owner's token, and the
    engine's sweep does, as nothing uses it."""
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin import factory
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.coding_environment_resources import (  # noqa: E501
        CodingEnvironmentResources,
    )
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.port import SourceUnavailable
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources import (
        ConfirmationRequired,
        ResourceNotFound,
    )
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources_service import (
        ResourceAdminService,
    )

    environment = w.environment()
    names = w.forge_tokens()
    adapter = w.client.environments.adapter
    service = CodingEnvironmentService(adapter)
    services = SimpleNamespace(coding_environment=service)
    resources = CodingEnvironmentResources(
        service, lambda environment_id: factory._ending_environment(environment_id, services)
    )

    audited: list[tuple[str, str]] = []

    class Audit:
        async def record(self, record) -> None:
            audited.append((record.phase, record.error))

    admin = ResourceAdminService({"coding_environment": resources}, Audit())  # type: ignore[arg-type]
    name = f"environments/{environment}"

    def delete(confirm: str = name) -> None:
        asyncio.run(admin.delete("admin", "coding_environment", name, confirm=confirm))

    def fails(**_kwargs):
        raise CodingEnvironmentError("no answer")

    with monkeypatch.context() as patch:
        patch.setattr(adapter, "delete", fails)
        with pytest.raises(SourceUnavailable):
            delete()
        assert w.uses.held_git_tokens() == names
        assert [row.expires_at for row in w.rows()] == [None]

    def hidden(**_kwargs):
        raise WorkspaceNotFoundError("not for you")

    with monkeypatch.context() as patch:  # "not found", and it is there
        patch.setattr(service, "delete", hidden)
        with pytest.raises(ResourceNotFound):
            delete()
        assert w.uses.held_git_tokens() == names
        assert [row.expires_at for row in w.rows()] == [None]

    with monkeypatch.context() as patch:  # nothing is deleted without the database
        gone = create_async_engine("sqlite+aiosqlite:////nowhere/nexus.db", poolclass=NullPool)
        patch.setattr(database, "AsyncSessionLocal", async_sessionmaker(gone))
        with pytest.raises(SourceUnavailable):
            delete()
        assert len(_environments(w)) == 1

    if gone_before:
        adapter.delete(workspace_id=environment)
    with pytest.raises(ConfirmationRequired):
        delete(confirm="environments/other")
    assert w.uses.held_git_tokens() == names

    audited.clear()
    if gone_before:
        with pytest.raises(ResourceNotFound):
            delete()
        assert audited == [("requested", ""), ("failed", "ResourceNotFound")]
    else:
        delete()
        assert audited == [("requested", ""), ("succeeded", "")]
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
