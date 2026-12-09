"""``start_rebinding`` on a real async session: what is recorded, and which key
stays, when the start or the commit fails."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.models import CodingEnvironmentModel
from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
from naas_abi.apps.nexus.apps.api.app.services.coding_environment import agent_credentials
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.sidecar_binding import (
    start_rebinding,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    PHASE_PROVISIONING,
    PHASE_RUNNING,
    PHASE_STOPPED,
    WorkspaceStatus,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

pytestmark = pytest.mark.usefixtures("engine_iam")

OLD = "http://coder-member-dev:8378"
NEW = "http://coder-u-0123456789abcdef-dev:8378"


class _Coder:
    """A Coder workspace, stopped; ``fail`` makes its start raise, before
    Coder took the build (``queued`` False) or after (True)."""

    def __init__(
        self, *, fail: bool = False, queued: bool = False, after: str = PHASE_RUNNING
    ) -> None:
        self.fail, self.queued, self.after = fail, queued, after
        self.phase = PHASE_STOPPED
        self.given: list[dict[str, str]] = []

    def get_runtime_binding(self, *, workspace_id: str) -> None:
        return None

    def get_status(self, *, workspace_id: str) -> WorkspaceStatus:
        return WorkspaceStatus(id=workspace_id, name="dev", phase=self.phase, agent_ready=False)

    def start(self, *, workspace_id: str, params: dict[str, str] | None = None) -> WorkspaceStatus:
        self.given.append(dict(params or {}))
        if self.queued:
            self.phase = self.after
        if self.fail:
            raise TimeoutError("Coder did not answer")
        self.phase = PHASE_PROVISIONING
        return self.get_status(workspace_id=workspace_id)


async def _session(tmp_path: Path) -> tuple[Any, AsyncSession]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(CodingEnvironmentModel.__table__.create)
    session = async_sessionmaker(engine)()
    session.add(
        CodingEnvironmentModel(
            id="env-1",
            workspace_id="ws-1",
            user_id="member",
            repo_id="abi/monorepo",
            sidecar_base=OLD,
            sidecar_secret="s",
        )
    )
    await session.commit()
    return engine, session


def _alive(key: str) -> bool:
    return asyncio.run(credentials.bearer_credential(key)) is not None


def _run(tmp_path: Path, coding: _Coder, *, failing_commit: bool = False):
    old_key = agent_credentials.mint_agent_key(
        user_id="member", workspace_id="ws-1", sidecar_base=OLD, label="dev"
    )

    async def scenario():
        engine, session = await _session(tmp_path)
        row = (await session.execute(select(CodingEnvironmentModel))).scalars().one()
        if failing_commit:

            async def commit() -> None:
                raise RuntimeError("database down")

            session.commit = commit  # type: ignore[method-assign]
        error: BaseException | None = None
        try:
            await start_rebinding(
                coding=coding,
                db=session,
                row=row,
                user_id="member",
                workspace_id="ws-1",
                expected_base=NEW,
                label="dev",
            )
        except BaseException as exc:  # noqa: BLE001 - the test reads it
            error = exc
        recorded = (await session.execute(select(CodingEnvironmentModel.sidecar_base))).scalar_one()
        await session.close()
        await engine.dispose()
        return recorded, error

    recorded, error = asyncio.run(scenario())
    return old_key, recorded, error


def test_a_commit_that_fails_on_an_async_session_answers_and_keeps_the_old_key(
    tmp_path: Path,
) -> None:
    coding = _Coder()
    old_key, recorded, error = _run(tmp_path, coding, failing_commit=True)
    assert error is None  # the workspace started: no 500
    assert recorded == OLD
    assert _alive(old_key)


def test_a_start_refused_before_coder_took_the_build_moves_nothing(tmp_path: Path) -> None:
    coding = _Coder(fail=True, queued=False)
    old_key, recorded, error = _run(tmp_path, coding)
    assert isinstance(error, TimeoutError)
    assert recorded == OLD and _alive(old_key)
    assert not _alive(coding.given[0]["abi_token"])


def test_a_start_that_failed_after_coder_took_the_build_keeps_its_key(tmp_path: Path) -> None:
    """The build is queued with the new key: revoking it would start the
    container with a revoked key. The move is recorded instead."""
    coding = _Coder(fail=True, queued=True)
    old_key, recorded, error = _run(tmp_path, coding)
    assert isinstance(error, TimeoutError)
    assert recorded == NEW
    assert _alive(coding.given[0]["abi_token"])
    assert not _alive(old_key)


def test_a_key_of_a_move_not_recorded_ends_at_the_next_move(tmp_path: Path) -> None:
    coding = _Coder()
    _run(tmp_path, coding, failing_commit=True)
    first = coding.given[0]["abi_token"]
    coding.phase = PHASE_STOPPED
    (tmp_path / "again").mkdir()
    _run(tmp_path / "again", coding)
    assert not _alive(first)
    assert _alive(coding.given[1]["abi_token"])


def test_a_start_whose_outcome_is_unknown_revokes_no_key(tmp_path: Path) -> None:
    """The start raised and the status cannot be read: the build may hold the
    new key, which stays (unrecorded: the next move revokes it)."""
    coding = _Coder(fail=True, queued=True)

    def unreadable(*, workspace_id: str) -> WorkspaceStatus:
        raise TimeoutError("Coder did not answer")

    coding.get_status = unreadable  # type: ignore[method-assign]
    old_key, recorded, error = _run(tmp_path, coding)
    assert isinstance(error, TimeoutError)
    assert recorded == OLD and _alive(old_key)
    assert _alive(coding.given[0]["abi_token"])


def test_a_start_that_raised_while_the_workspace_shows_provisioning_moves_nothing(
    tmp_path: Path,
) -> None:
    """``provisioning`` is also a workspace still stopping, whose start Coder
    refused (a build is active): not proof that the build took the new key.
    Unknown: nothing is recorded, no key is revoked."""
    coding = _Coder(fail=True, queued=True, after=PHASE_PROVISIONING)
    old_key, recorded, error = _run(tmp_path, coding)
    assert isinstance(error, TimeoutError)
    assert recorded == OLD and _alive(old_key)
    assert _alive(coding.given[0]["abi_token"])
