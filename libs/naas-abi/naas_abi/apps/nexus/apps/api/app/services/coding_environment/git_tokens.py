"""The git tokens that Nexus gives out, by name, so that the engine knows which are in use.

The engine revokes each git token of its own that nothing uses
(``source_control/forge_access.py``). Its own sandboxes name theirs; Nexus names here:

* the token in the clone of a coding environment, in use while the environment exists.
  Nexus makes no such environment any more: the rows are those of older versions;
* the token that a person took from the Code page for their own computer, in use for
  ``PERSONAL_TOKEN_DAYS``.

Only names are kept, never a token. ``NexusGitTokens`` answers the engine: in the API
process, or in the engine process when the two are apart, where Nexus has no database pool.
So it opens a connection of its own for each question. An error is an answer too: the
engine then revokes no token as unused.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import TypeVar

from naas_abi.apps.nexus.apps.api.app.models import (
    CodingEnvironmentModel,
    CodingGitTokenModel,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment import agent_credentials
from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    WorkspaceNotFoundError,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
    CodingEnvironmentService,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    GIT_TOKEN_PREFIX,
    GitToken,
)
from sqlalchemy import and_, delete, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

# How long a token that a person took for their own computer works.
PERSONAL_TOKEN_DAYS = 30
# How long the token of an environment stays in use when the deletion of the environment
# does not finish.
ENDING_DAYS = 30

_T = TypeVar("_T")


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


async def remember_for_person(
    db: AsyncSession, token: GitToken, *, user_id: str
) -> datetime | None:
    """A person takes the token for their own computer: when it stops working (UTC).
    Committed before the person gets it. None for a forge that mints no token."""
    if not token.name.startswith(GIT_TOKEN_PREFIX):
        return None
    now = _now()
    ends = now + timedelta(days=PERSONAL_TOKEN_DAYS)
    await db.execute(
        delete(CodingGitTokenModel).where(
            CodingGitTokenModel.user_id == user_id,
            CodingGitTokenModel.expires_at < now,
        )
    )
    db.add(CodingGitTokenModel(name=token.name, user_id=user_id, created_at=now, expires_at=ends))
    await db.commit()
    return ends


@asynccontextmanager
async def ending(environment_id: str, service: CodingEnvironmentService) -> AsyncIterator[None]:
    """Around the deletion of an environment by an administrator (the System page), on a
    session of its own: see ``_ending``."""
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        async with _ending(db, environment_id, gone=lambda: is_gone(service, environment_id)):
            yield


@asynccontextmanager
async def _ending(
    db: AsyncSession, environment_id: str, *, gone: Callable[[], bool]
) -> AsyncIterator[None]:
    """The environment's row, its git tokens and its agent's key (unless another
    environment of the person has the same one) end with it. An administrator cannot
    revoke the owner's git tokens: the engine's sweep does, as nothing uses them now.

    No transaction is open while the backend works. So the tokens first get an end date
    (``ENDING_DAYS``), which a deletion that fails takes back: whatever stops in the
    middle, no token stays in use for ever. A database that does not answer stops the
    deletion before it starts.

    ``WorkspaceNotFoundError`` is also the answer for an environment that the caller may
    not see. ``gone`` tells (as Nexus itself, in a worker thread): only one that is
    really gone is forgotten. The error goes on to the caller in both cases."""
    row = await db.get(CodingEnvironmentModel, environment_id)
    agent = (str(row.user_id), row.sidecar_base) if row is not None else None
    of_it = CodingGitTokenModel.environment_id == environment_id

    async def until(end: datetime | None) -> None:
        await db.execute(update(CodingGitTokenModel).where(of_it).values(expires_at=end))
        await db.commit()

    async def forget() -> None:
        # The key is found by the person and the sidecar's address, which another
        # environment of theirs can have too: made again with the same name, or without
        # an address. The key is then also that one's, and stays.
        shared = agent is not None and await db.scalar(
            select(CodingEnvironmentModel.id)
            .where(
                CodingEnvironmentModel.id != environment_id,
                CodingEnvironmentModel.user_id == agent[0],
                CodingEnvironmentModel.sidecar_base.is_not_distinct_from(agent[1]),
            )
            .limit(1)
        )
        await db.execute(delete(CodingGitTokenModel).where(of_it))
        await db.execute(
            delete(CodingEnvironmentModel).where(CodingEnvironmentModel.id == environment_id)
        )
        await db.commit()
        if agent is not None and not shared:
            await agent_credentials.arevoke_agent_keys(*agent)

    async def keep() -> None:
        try:
            await until(None)
        except Exception as exc:  # noqa: BLE001 - the deletion's own error is told
            await db.rollback()
            logger.error(
                f"The git tokens of environment {environment_id} end in {ENDING_DAYS} "
                f"days, and it was not deleted: {type(exc).__name__}"
            )

    await until(_now() + timedelta(days=ENDING_DAYS))
    try:
        yield
    except WorkspaceNotFoundError:
        if await run_in_threadpool(_really, gone):
            await forget()
        else:
            await keep()
        raise
    except Exception:
        await keep()
        raise
    await forget()


def _really(gone: Callable[[], bool]) -> bool:
    try:
        return gone()
    except Exception as exc:  # noqa: BLE001 - not known: the environment may be there
        logger.warning(f"An environment was not looked for: {type(exc).__name__}")
        return False


def is_gone(service: CodingEnvironmentService, environment_id: str) -> bool:
    """Whether the backend has no such environment, asked as Nexus itself: what a caller
    may not see answers them as if it was not there."""
    try:
        with as_service_account("api"):
            service.get_status(workspace_id=environment_id)
    except WorkspaceNotFoundError:
        return True
    return False


async def names_in_use(db: AsyncSession) -> set[str]:
    environments = select(CodingEnvironmentModel.id)
    found = await db.scalars(
        select(CodingGitTokenModel.name).where(
            or_(
                and_(
                    CodingGitTokenModel.environment_id.in_(environments),
                    CodingGitTokenModel.expires_at.is_(None),
                ),
                CodingGitTokenModel.expires_at > _now(),
            )
        )
    )
    return set(found.all())


async def rights_are_whole(db: AsyncSession) -> bool:
    """Whether the start-up moves of IAM's names and sets are recorded: while one waits,
    IAM does not say everything that people may do."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import container_names, policy_tree

    done = set(
        (
            await db.scalars(
                text("SELECT name FROM iam_migrations WHERE name IN (:a, :b)"),
                {"a": policy_tree.MIGRATION_NAME, "b": container_names.MIGRATION_NAME},
            )
        ).all()
    )
    return done == {policy_tree.MIGRATION_NAME, container_names.MIGRATION_NAME}


class NexusGitTokens:
    """``forge_access.GitTokenUses`` of Nexus, asked from the engine's own thread."""

    def __init__(self, database_url: str | None = None) -> None:
        self._database_url = database_url
        self._whole = False

    def ready(self) -> bool:
        if not self._whole:
            self._whole = self._ask(rights_are_whole)
        return self._whole

    def held_git_tokens(self) -> Iterable[str]:
        return self._ask(names_in_use)

    def _ask(self, question: Callable[[AsyncSession], Awaitable[_T]]) -> _T:
        from naas_abi.apps.nexus.apps.api.app.core.config import settings
        from sqlalchemy.ext.asyncio import create_async_engine
        from sqlalchemy.pool import NullPool

        async def ask() -> _T:
            engine = create_async_engine(
                self._database_url or settings.database_url,
                poolclass=NullPool,
                hide_parameters=True,
            )
            try:
                async with AsyncSession(engine) as db:
                    return await question(db)
            finally:
                await engine.dispose()

        return asyncio.run(ask())
