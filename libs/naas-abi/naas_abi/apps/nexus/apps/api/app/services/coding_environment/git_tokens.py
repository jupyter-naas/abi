"""The git tokens that Nexus gives out, by name, so that the engine knows which are in use.

The engine revokes each git token of its own that nothing uses
(``source_control/forge_access.py``). Its own sandboxes name theirs; Nexus names here:

* the token in the clone of a coding environment, in use while the environment exists;
* the token that a person took from the Code page for their own computer, in use for
  ``PERSONAL_TOKEN_DAYS``.

Only names are kept, never a token. ``NexusGitTokens`` answers the engine: in the API
process, or in the engine process when the two are apart, where Nexus has no database pool.
So it opens a connection of its own for each question. An error is an answer too: the
engine then revokes no token as unused.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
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
)
from naas_abi_core.services.source_control.SourceControlService import SourceControlService
from sqlalchemy import delete, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

# How long a token that a person took for their own computer works.
PERSONAL_TOKEN_DAYS = 30

_T = TypeVar("_T")


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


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


async def end_environment_tokens(
    db: AsyncSession, sc: SourceControlService | None, *, environment_id: str
) -> None:
    """The environment is deleted: its tokens are revoked now, as their owner, who is the
    caller. One that cannot be revoked now is the engine's sweep's, as nothing uses it."""
    names = (
        await db.scalars(
            select(CodingGitTokenModel.name).where(
                CodingGitTokenModel.environment_id == environment_id
            )
        )
    ).all()
    for name in names:
        try:
            if sc is not None:
                await run_in_threadpool(sc.revoke_git_token, name=name)
        except Exception as exc:  # noqa: BLE001 - the environment is gone all the same
            logger.warning(f"Git token {name} not revoked yet: {type(exc).__name__}")
    await db.execute(
        delete(CodingGitTokenModel).where(CodingGitTokenModel.environment_id == environment_id)
    )
    await db.commit()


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
