"""Fixtures shared by the Nexus API's unit tests."""

from __future__ import annotations

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam


@pytest.fixture(autouse=True)
def secrets_key(monkeypatch):
    """The key the API resolves at start (``core/secret_key.py``); nothing is
    encrypted without one."""
    from naas_abi.apps.nexus.apps.api.app.core import config

    monkeypatch.setattr(config.settings, "secrets_encryption_key", "a-secrets-key-for-tests")


@pytest.fixture(autouse=True)
def no_action_log_between_tests():
    """IAM's action log (core ``services/iam/action_log``), turned on by an engine
    a test starts, stops with the test."""
    from naas_abi_core.services.iam import action_log

    yield
    action_log.close(timeout=0)


@pytest.fixture(autouse=True)
def no_sign_in_log_between_tests():
    """Nexus's sign-in records (``oidc/sign_in_log``, #1941), queued by a sign-in or
    a sign-out a test makes, stop with the test."""
    from naas_abi.apps.nexus.apps.api.app.services.oidc import sign_in_log

    yield
    sign_in_log.close(timeout=0)


@pytest.fixture(autouse=True)
def no_dns(monkeypatch):
    """Domain proofs read DNS (``organizations/domain_proof.py``): no test does. A
    test publishes records by setting ``domain_proof.txt_records`` itself."""
    from naas_abi.apps.nexus.apps.api.app.services.organizations import domain_proof

    monkeypatch.setattr(domain_proof, "txt_records", lambda name: [])


@pytest.fixture(autouse=True)
def usage_events(tmp_path_factory, monkeypatch):
    """The usage limits' events (``services/usage_limits.py``), in a SQLite file of
    the test's own: routes count against the default limits. A test of a limit
    sets ``config.settings.usage_limits`` itself; the engine is returned."""
    import sqlite3

    from naas_abi.apps.nexus.apps.api.app.services import usage_limits
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    path = tmp_path_factory.mktemp("usage") / "events.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE rate_limit_events (id TEXT PRIMARY KEY, identifier TEXT, "
            "endpoint TEXT, created_at TIMESTAMP, units BIGINT NOT NULL DEFAULT 1)"
        )
    # No pool: each request opens its own connection, in whatever event loop runs it.
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=NullPool)
    monkeypatch.setattr(usage_limits, "async_engine", engine)
    return engine


@pytest.fixture
def nexus_iam():
    """A real IAM installed as Nexus's: orgs, workspaces and role attachments are
    set up on it (``workspace``, ``grant``) and routes decide with it. Features
    follow the deployment defaults; build ``NexusIam(flags)`` to change them."""
    nexus = NexusIam()
    with nexus.installed():
        yield nexus


@pytest.fixture
def no_drive_placed():
    """Files places a drive in IAM once per process (``files/placement``): a test with
    an IAM of its own starts with none placed in it."""
    from naas_abi.apps.nexus.apps.api.app.services.files import placement

    placement._PLACED.clear()
    placement._PLACED_ORGS.clear()


@pytest.fixture
def team(nexus_iam: NexusIam) -> NexusIam:
    """``ws-1`` of ``org-1`` with an owner, an admin, a member and a viewer (users
    ``owner``, ``admin``, ``member``, ``viewer``) and ``stranger``, who holds nothing."""
    scope = nexus_iam.workspace("org-1", "ws-1")
    org = nexus_iam.org("org-1")
    for user in ("owner", "admin", "member", "viewer"):
        nexus_iam.grant(user, user, scope)
        nexus_iam.grant(user, user, org)
    nexus_iam.user("stranger")
    return nexus_iam


@pytest_asyncio.fixture
async def nexus_db(tmp_path):
    """A SQLite database holding the Nexus tables, as ``abi dev`` runs them:
    returns the session factory to hand to ``get_db`` overrides."""
    from naas_abi.apps.nexus.apps.api.app.core.database import Base
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture(autouse=True)
def workspace_activity():
    """What the routes record of a workspace's changes goes to memory, never to a
    database: the store, whose ``entries`` a test reads."""
    from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.adapters.secondary.iam_read_access import (  # noqa: E501
        IamReadAccess,
    )
    from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.adapters.secondary.memory import (  # noqa: E501
        InMemoryActivityStore,
    )
    from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.recorder import (
        use_activity_service,
    )
    from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.service import (
        WorkspaceActivityService,
    )

    store = InMemoryActivityStore()
    with use_activity_service(WorkspaceActivityService(store, IamReadAccess())):
        yield store


@pytest.fixture(autouse=True)
def admin_changes(monkeypatch):
    """Nexus's own administration changes (``services/audit.audited_change``: the
    settings' configuration, an organization's domains) are recorded in memory,
    never in an event log: the log, whose ``records`` a test reads (``fail`` refuses
    every record, as an event log that cannot record does)."""
    from naas_abi.apps.nexus.apps.api.app.services import audit
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.in_memory_resources import (  # noqa: E501
        InMemoryAuditLog,
    )

    log = InMemoryAuditLog()
    monkeypatch.setattr(audit, "audit_log", lambda prefix: log)
    return log
