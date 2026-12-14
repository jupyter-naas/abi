"""Signed-in requests that wait on IAM hold no database connection (#1785).

``get_current_user`` reads the user through the request's session (``get_db``).
With the session Nexus uses (``AsyncSessionLocal``, a ``ReleasingAsyncSession``)
that read gives its connection back at once, so a route that then waits on IAM
(slow here) holds none, and many requests share a small pool. The plain session
it replaced kept the connection "idle in transaction" until the response was
sent: the same requests ran the pool dry.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

import httpx
import pytest
from fastapi import Depends, FastAPI, Request
from naas_abi.apps.nexus.apps.api.app.core.database import (
    AsyncSessionLocal,
    Base,
    get_db,
)
from naas_abi.apps.nexus.apps.api.app.core.released_session import (
    ReleasingAsyncSession,
)
from naas_abi.apps.nexus.apps.api.app.models import UserModel
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.credentials import Credential
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool

REQUESTS = 8
IAM_SECONDS = 0.4


def test_nexus_sessions_release_their_reads() -> None:
    assert AsyncSessionLocal.class_ is ReleasingAsyncSession
    assert AsyncSessionLocal.kw.get("expire_on_commit") is False


def _app(sessions: async_sessionmaker, during_iam: list[int], engine) -> FastAPI:
    app = FastAPI()

    @app.middleware("http")
    async def signed_in(request: Request, call_next):
        # What RequestIdentityMiddleware leaves for a verified session cookie.
        request.state.nexus_credential = Credential(kind="session", user_id="usr-1")
        return await call_next(request)

    async def db():
        async with sessions() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = db

    @app.get("/probe")
    async def probe(user=Depends(get_current_user_required)) -> dict:
        await asyncio.sleep(IAM_SECONDS)  # IAM, the engine, NATS: not the database
        during_iam.append(engine.pool.checkedout())
        return {"user": user.id}

    return app


@pytest.mark.parametrize("cls", [AsyncSession, ReleasingAsyncSession])
def test_signed_in_requests_waiting_on_iam_share_a_small_pool(tmp_path, cls) -> None:
    async def scenario() -> tuple[list[int], list[int]]:
        engine = create_async_engine(
            f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}",
            poolclass=AsyncAdaptedQueuePool,
            pool_size=2,
            max_overflow=0,
            pool_timeout=0.5,
        )
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, class_=cls, expire_on_commit=False)
        async with sessions() as db:
            db.add(
                UserModel(
                    id="usr-1",
                    email="ada@example.org",
                    name="Ada",
                    created_at=datetime(2026, 1, 1),
                    updated_at=datetime(2026, 1, 1),
                )
            )
            await db.commit()
        during_iam: list[int] = []
        transport = httpx.ASGITransport(app=_app(sessions, during_iam, engine))
        async with httpx.AsyncClient(transport=transport, base_url="http://nexus") as client:
            responses = await asyncio.gather(
                *(client.get("/probe") for _ in range(REQUESTS)), return_exceptions=True
            )
        await engine.dispose()
        statuses = [r.status_code if isinstance(r, httpx.Response) else 0 for r in responses]
        return statuses, during_iam

    statuses, during_iam = asyncio.run(scenario())
    if cls is AsyncSession:
        # The reproduction: the first requests keep their connections through
        # the wait, the others time out on the pool.
        assert statuses.count(200) < REQUESTS
    else:
        assert statuses == [200] * REQUESTS
        assert during_iam and max(during_iam) == 0
