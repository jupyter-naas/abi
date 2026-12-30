"""The git tokens that Nexus gives out, by name, so that the engine knows which are in use.

The engine revokes each git token of its own that nothing uses
(``source_control/forge_access.py``). Its own sandboxes name theirs; Nexus names here:

* the token in the clone of a coding environment, in use while the environment exists.
  Its name is saved before the environment is made (``reserved``): a clone never holds a
  token that the engine calls unused;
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
from naas_abi_core import logger
from naas_abi_core.services.source_control.SourceControlPorts import (
    GIT_TOKEN_PREFIX,
    GitToken,
    SourceControlError,
)
from naas_abi_core.services.source_control.SourceControlService import SourceControlService
from sqlalchemy import delete, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

# How long a token that a person took for their own computer works.
PERSONAL_TOKEN_DAYS = 30
# How long the token of an environment is in use when nothing says that the environment
# was made: its row could not be saved after it, or the process ended meanwhile.
RESERVED_DAYS = 30

_T = TypeVar("_T")


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class TokenNotRecorded(SourceControlError):
    """Nexus cannot save the name of a new git token, so nothing may use it."""


async def reserve(
    db: AsyncSession, sc: SourceControlService | None, token_name: str | None, *, user_id: str
) -> None:
    """Save the name of the token before something clones with it. When that fails, the
    token is revoked and ``TokenNotRecorded`` is raised: the caller starts nothing."""
    if not token_name or not token_name.startswith(GIT_TOKEN_PREFIX):
        return
    now = _now()
    try:
        db.add(
            CodingGitTokenModel(
                name=token_name,
                user_id=user_id,
                created_at=now,
                expires_at=now + timedelta(days=RESERVED_DAYS),
            )
        )
        await db.commit()
    except Exception as exc:
        await db.rollback()
        await revoke_now(sc, [token_name])
        logger.error(f"Git token {token_name} was not recorded: {type(exc).__name__}")
        raise TokenNotRecorded(
            "The git token of the environment could not be recorded, so nothing was "
            "started. Try again."
        ) from exc


async def release(
    db: AsyncSession, sc: SourceControlService | None, token_name: str | None
) -> None:
    """Nothing clones with the reserved token after all: it ends now."""
    if not token_name:
        return
    await revoke_now(sc, [token_name])
    try:
        await db.execute(delete(CodingGitTokenModel).where(CodingGitTokenModel.name == token_name))
        await db.commit()
    except Exception as exc:  # noqa: BLE001 - it ends after RESERVED_DAYS at the latest
        await db.rollback()
        logger.warning(f"Git token {token_name} is still recorded: {type(exc).__name__}")


@asynccontextmanager
async def reserved(
    db: AsyncSession, sc: SourceControlService | None, token_name: str | None, *, user_id: str
) -> AsyncIterator[None]:
    """Around what makes an environment with the token: saved before, ended when it fails.
    ``remember_for_environment`` then ties it to the environment."""
    await reserve(db, sc, token_name, user_id=user_id)
    try:
        yield
    except Exception:
        await release(db, sc, token_name)
        raise


async def remember_for_environment(
    db: AsyncSession, token_name: str | None, *, user_id: str, environment_id: str
) -> None:
    """The clone of ``environment_id`` holds the token. The caller commits, with the
    environment's own row. A forge that mints no token (local repositories) has none."""
    if token_name and token_name.startswith(GIT_TOKEN_PREFIX):
        await db.merge(
            CodingGitTokenModel(
                name=token_name,
                user_id=user_id,
                environment_id=environment_id,
                created_at=_now(),
                expires_at=None,
            )
        )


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


async def forget_environment(db: AsyncSession, environment_id: str) -> list[str]:
    """Drop the row of an environment and the names of its tokens, which are returned.
    Not committed: the caller deletes the environment, then commits. So a database that
    does not answer stops the deletion, and a deletion that fails forgets nothing."""
    names = (
        await db.scalars(
            select(CodingGitTokenModel.name).where(
                CodingGitTokenModel.environment_id == environment_id
            )
        )
    ).all()
    await db.execute(
        delete(CodingGitTokenModel).where(CodingGitTokenModel.environment_id == environment_id)
    )
    await db.execute(
        delete(CodingEnvironmentModel).where(CodingEnvironmentModel.id == environment_id)
    )
    return list(names)


@asynccontextmanager
async def forgetting(environment_id: str) -> AsyncIterator[None]:
    """Around the deletion of anyone's environment by an administrator, who cannot revoke
    the owner's tokens: nothing uses them now, so the engine's sweep does."""
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        await forget_environment(db, environment_id)
        yield
        await db.commit()


async def revoke_now(sc: SourceControlService | None, names: Iterable[str]) -> None:
    """Revoke tokens as their owner, who is the caller. One that cannot be revoked now is
    the engine's sweep's, as nothing uses it."""
    for name in names:
        try:
            if sc is not None:
                await run_in_threadpool(sc.revoke_git_token, name=name)
        except Exception as exc:  # noqa: BLE001 - the sweep takes it
            logger.warning(f"Git token {name} not revoked yet: {type(exc).__name__}")


async def names_in_use(db: AsyncSession) -> set[str]:
    environments = select(CodingEnvironmentModel.id)
    found = await db.scalars(
        select(CodingGitTokenModel.name).where(
            or_(
                CodingGitTokenModel.environment_id.in_(environments),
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
                self._database_url or settings.database_url, poolclass=NullPool
            )
            try:
                async with AsyncSession(engine) as db:
                    return await question(db)
            finally:
                await engine.dispose()

        return asyncio.run(ask())
