"""
NEXUS API - Main Application Entry Point
"""

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from naas_abi.apps.nexus.apps.api.app.api.router import api_router
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.core.database import init_db
from naas_abi.apps.nexus.apps.api.app.core.frame_headers import (
    embed_csp,
    frame_ancestors,
    ignored_frame_origins,
    is_embeddable,
)
from naas_abi.apps.nexus.apps.api.app.core.logging import configure_logging
from naas_abi.apps.nexus.apps.api.app.core.origins import (
    LOCAL_ORIGIN_REGEX,
    local_origins_allowed,
)
from naas_abi.apps.nexus.apps.api.app.core.origins import (
    cors_origins as configured_origins,
)
from naas_abi.apps.nexus.apps.api.app.core.user_content import harden_active_content
from naas_abi.apps.nexus.apps.api.app.services.chat.chat_ingestion_worker import (
    start_chat_ingestion_consumer,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.leader import (
    periodically,
    run_claimed,
)
from naas_abi.apps.nexus.apps.api.app.services.exceptions import (
    register_service_exception_handlers,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.debounce import Debouncer
from naas_abi.apps.nexus.apps.api.app.services.idp.paths import is_idp_path
from naas_abi.apps.nexus.apps.api.app.services.ollama import (
    DEFAULT_MODEL,
    ensure_ollama_ready,
    get_ollama_status,
)
from naas_abi.apps.nexus.apps.api.app.services.websocket import init_websocket
from naas_abi_core.apps.api.app_html_auth import routed_path
from starlette.middleware.base import BaseHTTPMiddleware


async def _prefetch_modules_catalog() -> None:
    """Warm up the marketplace module catalog in a thread-pool worker.

    The catalog scans naas_abi_marketplace via filesystem I/O which is
    synchronous.  Running it via run_in_executor keeps the event loop free.
    """
    _log = logging.getLogger(__name__)
    try:
        from naas_abi.apps.nexus.apps.api.app.services.modules.service import (
            _build_catalog,
        )

        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, _build_catalog)
        _log.info("✓ Marketplace catalog pre-populated at startup")
    except Exception:
        _log.exception("Background modules catalog pre-fetch failed (non-fatal)")


async def _sync_model_catalog() -> None:
    """Reconcile the on-disk AI model catalog into the Postgres store.

    Picks up new models and source-side property changes (e.g. a new
    description) on every boot. Properties a user edited in the frontend are
    preserved and a warning is logged when the source diverges from them.
    """
    _log = logging.getLogger(__name__)
    try:
        from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
        from naas_abi.apps.nexus.apps.api.app.services.providers.adapters.secondary.providers__secondary_adapter__postgres import (  # noqa: E501
            ModelCatalogSecondaryAdapterPostgres,
        )
        from naas_abi.apps.nexus.apps.api.app.services.providers.service import (
            ProviderService,
        )

        async with AsyncSessionLocal() as session:
            service = ProviderService(store=ModelCatalogSecondaryAdapterPostgres(session))
            warnings = await service.sync_models()
        _log.info(
            "✓ Model catalog synced at startup (%d override divergence warning(s))",
            len(warnings),
        )
        # Settings pages opened while this ran may have cached the old catalog.
        await asyncio.to_thread(_invalidate_settings_cache)
    except Exception:
        _log.exception("Background model catalog sync failed (non-fatal)")


def _invalidate_settings_cache() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.settings_cache.middleware import (
        invalidate_on_startup,
    )

    invalidate_on_startup()


_identity_graph_sync_lock: asyncio.Lock | None = None


async def _sync_identity_graph(rebuild: bool = True) -> None:
    """Rebuild graph/nexus-identity from Postgres and the running configuration:
    users and persons, organizations, workspaces, memberships and access roles,
    features and policies, and their setup processes. Event payloads only hold
    ids; this graph resolves them to people. Then the platform's graphs (#2235), from the
    same snapshot, for the administrators to read. One at a time: the boot's and one an
    identity event scheduled would each read everything and rewrite the same graph,
    in this process or another. ``rebuild``: a start, which writes the identity graph even
    unchanged.
    """
    global _identity_graph_sync_lock
    from naas_abi.apps.nexus.apps.api.app.core import database
    from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary import (
        advisory_lock,
    )

    if _identity_graph_sync_lock is None:
        _identity_graph_sync_lock = asyncio.Lock()
    async with _identity_graph_sync_lock:
        # And one API process at a time (#1795): the others wait, then rebuild from
        # what is committed by then.
        async with advisory_lock.held(
            database.async_engine, advisory_lock.IDENTITY_GRAPH_LOCK, what="Identity graph sync"
        ):
            await _sync_identity_graph_now(rebuild)


async def _sync_identity_graph_now(rebuild: bool) -> None:
    _log = logging.getLogger(__name__)
    try:
        from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
        from naas_abi.apps.nexus.apps.api.app.services.identity_graph.factory import (
            identity_graph_service,
        )

        async with AsyncSessionLocal() as session:
            service = identity_graph_service(session)
            # Boot races Fuseki writes from schema load and seeds. A single
            # CLEAR/DROP can lose the dataset lock; retry rather than skip.
            delays = (0.0, 2.0, 8.0)
            result = None
            for attempt, delay in enumerate(delays):
                if delay:
                    await asyncio.sleep(delay)
                try:
                    result = await service.sync(rebuild=rebuild)
                    break
                except Exception:
                    if attempt == len(delays) - 1:
                        raise
                    _log.warning(
                        "Identity graph sync failed (attempt %d/%d); retrying",
                        attempt + 1,
                        len(delays),
                        exc_info=True,
                    )
        assert result is not None
        _log.info(
            "✓ Identity graph synced (%d users, %d organizations, %d workspaces, %d memberships, %s triples)",
            result.users,
            result.organizations,
            result.workspaces,
            result.memberships,
            "unchanged" if result.triples is None else result.triples,
        )
    except Exception:
        _log.exception("Background identity graph sync failed (non-fatal)")


async def _follow_identity_change(_what: str) -> None:
    from naas_abi_core.engine.call_context import as_service_account

    # Housekeeping, whoever's change asked for it: Nexus's own account.
    with as_service_account("api"):
        await _sync_identity_graph(rebuild=False)


# On a large install a sync takes seconds: under a steady flow of changes, the next one
# waits as long as the last one took.
_identity_graph_changes = Debouncer(_follow_identity_change, 2.0, spacing=1.0, max_spacing=60.0)


def _schedule_identity_graph_sync(*_changed: Any) -> None:
    """Rebuild the identity graph and the platform's graphs shortly after a change,
    coalescing bursts (a config seed or a bulk invite commits many in a row)."""
    _identity_graph_changes.schedule("identity graph")


def _follow_access_changes() -> None:
    """The platform's graphs say each person's roles and each workspace's offer, which
    IAM holds: their changes ask for a sync, as the identity events do."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
    from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS

    _identity_graph_changes.bind(asyncio.get_running_loop())
    AUTHZ.on_offers_changed(_schedule_identity_graph_sync)
    MEMBERSHIPS.on_roles_changed(_schedule_identity_graph_sync)


def _install_drive_writers() -> None:
    """Keep .manifest.json and the default folders in every Workspace Files,
    Organization Files and My Files folder."""
    _log = logging.getLogger(__name__)
    try:
        from naas_abi import ABIModule
        from naas_abi.apps.nexus.apps.api.app.services.files.drives.my_drive import MyDriveWriter
        from naas_abi.apps.nexus.apps.api.app.services.files.drives.organization_drive import (
            OrganizationDriveWriter,
        )
        from naas_abi.apps.nexus.apps.api.app.services.files.drives.workspace_drive import (
            WorkspaceDriveWriter,
        )

        def get_storage():  # noqa: ANN202 - the engine's ObjectStorageService
            return ABIModule.get_instance().engine.services.object_storage

        WorkspaceDriveWriter(get_storage=get_storage).install()
        OrganizationDriveWriter(get_storage=get_storage).install()
        MyDriveWriter(get_storage=get_storage).install()
        _log.info("✓ Drive writers installed")
    except Exception:
        _log.exception("Unable to install the drive writers")


async def _backfill_drives() -> None:
    """Write missing Workspace Files, Organization Files and My Files defaults, and
    Platform Files' staff folders."""
    _log = logging.getLogger(__name__)
    try:
        from naas_abi import ABIModule
        from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
        from naas_abi.apps.nexus.apps.api.app.services.files.drives.my_drive import (
            backfill_my_drives,
        )
        from naas_abi.apps.nexus.apps.api.app.services.files.drives.organization_drive import (
            backfill_organization_drives,
        )
        from naas_abi.apps.nexus.apps.api.app.services.files.drives.platform_drive import (
            backfill_platform_drive,
        )
        from naas_abi.apps.nexus.apps.api.app.services.files.drives.workspace_drive import (
            backfill_workspace_drives,
        )

        storage = ABIModule.get_instance().engine.services.object_storage
        async with AsyncSessionLocal() as session:
            workspaces = await backfill_workspace_drives(session, storage)
            organizations = await backfill_organization_drives(session, storage)
            users = await backfill_my_drives(session, storage)
        platform = await backfill_platform_drive(storage)
        if any(any(counts.values()) for counts in (workspaces, organizations, users, platform)):
            _log.info(
                "✓ Drives backfilled: workspaces %s, organizations %s, my files %s, platform %s",
                workspaces,
                organizations,
                users,
                platform,
            )
    except Exception:
        _log.exception("Drive backfill failed")


def _install_identity_event_capture() -> None:
    """Publish a nexus identity-and-access event for every committed change to
    users, organizations, workspaces, memberships and workspace configuration."""
    _log = logging.getLogger(__name__)
    try:
        from urllib.parse import urlsplit

        from naas_abi import ABIModule
        from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings
        from naas_abi.apps.nexus.apps.api.app.services.identity_events.capture import (
            IdentityEventCapture,
        )
        from naas_abi.apps.nexus.apps.api.app.services.identity_graph.iris import (
            deployment_site_iri,
        )

        engine = ABIModule.get_instance().engine
        if not engine.services.events_available():
            _log.warning("EventService not configured; identity events disabled")
            return
        event_service = engine.services.events
        host = urlsplit(getattr(live_settings(), "frontend_url", "") or "").hostname or "unknown"

        IdentityEventCapture(
            # Late-bound: the admin relay wraps publish() after this runs.
            publish=lambda event: event_service.publish(event),
            site_iri=str(deployment_site_iri(host)),
            on_published=_schedule_identity_graph_sync,
        ).install()
        _log.info("✓ Identity event capture installed")
    except Exception:
        _log.exception("Unable to install identity event capture (non-fatal)")


async def _prefetch_agent_class_registry() -> None:
    """Warm up the agent class registry in a thread-pool worker.

    The registry build triggers dynamic imports of all ~160 agent modules, which
    is synchronous and CPU/IO-bound.  Running it via run_in_executor keeps the
    event loop free during startup while ensuring the cache is hot before the
    first GET /agents/ request arrives.
    """
    _log = logging.getLogger(__name__)
    try:
        from naas_abi.apps.nexus.apps.api.app.services.agents.adapters.primary.agents__primary_adapter__FastAPI import (
            _get_agent_class_registry,
        )

        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, _get_agent_class_registry)
        _log.info("✓ Agent class registry pre-populated at startup")
    except Exception:
        _log.exception("Background agent registry pre-fetch failed (non-fatal)")


async def _move_secrets_to_the_secrets_key(app: FastAPI) -> None:
    """Move what the old ``secret_key`` encrypted under the secrets key:
    workspace secrets and the provider tokens of sessions. Idempotent, and cheap
    once nothing is left under an old key."""
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
    from naas_abi.apps.nexus.apps.api.app.core.secret_key import legacy_secret_keys
    from naas_abi.apps.nexus.apps.api.app.services.secrets.migration import (
        move_to_secrets_key,
    )

    log = logging.getLogger(__name__)
    old_keys = getattr(app.state, "legacy_secret_keys", None)
    if old_keys is None:
        # No engine store to ask: the configured key and the published defaults.
        old_keys = legacy_secret_keys(settings.secret_key, _NoStore())
    async with AsyncSessionLocal() as db:
        moved = await move_to_secrets_key(db, old_keys)
        await db.commit()
    if moved.secrets or moved.session_tokens:
        log.warning(
            "Re-encrypted %d workspace secret(s) and %d session token(s) under the secrets "
            "key (NEXUS_SECRETS_KEY): the old SECRET_KEY encrypts nothing and signs nothing now.",
            moved.secrets,
            moved.session_tokens,
        )
    if moved.unreadable:
        log.warning(
            "%d stored secret(s) or session token(s) are encrypted under a key that is "
            "not known. If you had set SECRET_KEY, set it again to the old value: they move "
            "at the next start.",
            moved.unreadable,
        )


class _NoStore:
    def get(self, key: str, default: object = None) -> object:
        return default

    def set(self, key: str, value: str) -> None:  # pragma: no cover - never written
        raise RuntimeError("no secret store")


async def _prepare_iam() -> None:
    """Register the ``nexus`` catalog; once, move the workspace feature
    overrides, the role features and the sets into policies, then rewrite IAM's
    names to container paths (organizations and workspaces become containers);
    move the role data Nexus kept itself into IAM and give org owners and admins
    their role below their organization. Without an IAM service every Nexus
    decision is a refusal, so the failure is logged loudly and boot goes on.
    Until the sets are moved and the names rewritten, module scopes and features
    are refused (``authz.upgrading``)."""
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal, async_engine
    from naas_abi.apps.nexus.apps.api.app.services.iam import (
        access_model,
        bootstrap,
        container_defaults,
        container_names,
        module_moves,
        policy_tree,
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam import listers as iam_listers
    from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS

    log = logging.getLogger(__name__)
    MEMBERSHIPS.known_user = bootstrap.nexus_user_exists
    from naas_abi.apps.nexus.apps.api.app.services.audit import audit_group_change

    if audit_group_change not in MEMBERSHIPS.audit_sinks:
        MEMBERSHIPS.audit_sinks.append(audit_group_change)
    # A role changed in another process's organization or workspace: its default
    # groups are read from the database.
    container_defaults.CONTAINER_DEFAULTS.session_factory = AsyncSessionLocal
    # Refused until the moves below say the sets are policies and the names
    # container paths: never wider.
    policy_tree.set_pending(True)
    container_names.set_pending(True)
    try:
        async with AsyncSessionLocal() as db:
            await bootstrap.register_catalog()
            # What the policy builder lists of naas_abi's types and the modules'
            # items; a type left out is offered as wildcards.
            try:
                await iam_listers.register()
            except Exception:  # noqa: BLE001 - listing never stops the API
                log.exception("naas_abi's listers are not registered")
            # The moves of the grammar before container paths: they read and write
            # it, so they run before the names are rewritten (IAM takes it from
            # them, as the engine or the API acting for nobody). They read the
            # roles IAM holds: while Nexus keeps memberships IAM does not, nothing
            # moves, nothing is recorded, and every module scope and feature stays
            # refused (logged).
            # One API process moves at a time: the others wait, then find the
            # moves recorded (PostgreSQL; on SQLite one process starts).
            async with container_names.moves_lock(async_engine):
                if not await container_names.before_names(
                    db, lambda: _move_before_container_paths(db, log)
                ):
                    return
                # IAM's names become container paths, once, organizations and
                # workspaces registered as containers (after the moves above).
                await container_names.migrate_names(db)
                # Module scopes a remote module serves now (the X app), once.
                await module_moves.migrate(db)
                report = await bootstrap.migrate_role_data(db)
                if report.applied:
                    log.info("Role data moved into IAM: %s", report)
                # Org owners and admins reach every workspace of their organization.
                made = await MEMBERSHIPS.sync_org_wide_roles()
                if made:
                    log.info("Organization-wide roles given to %d owner(s) and admin(s)", made)
                # Nothing left to move: say so to a start that skipped the moves.
                await policy_tree.migrate_sets(db)
                # Each organization and workspace has its access policy and its
                # members and admins groups (made once for those that predate them).
                await container_defaults.migrate(db)
                # Features added since the offers were written, offered once by each
                # offer that offers features (their levels decide who uses them).
                try:
                    from naas_abi.apps.nexus.apps.api.app.services.iam import (
                        feature_introductions,
                    )

                    await feature_introductions.migrate(db)
                except Exception:  # noqa: BLE001 - retried at the next start
                    await db.rollback()
                    log.exception(
                        "The features introduced were not offered: the next start retries"
                    )
                # Once, after those: per-person attachments become groups (#1587).
                # It stops with nothing recorded on a shape it does not know; one
                # interrupted half way is finished next start. Who gains and loses
                # what is compared after the start (``_complete_access_report``).
                try:
                    await access_model.migrate_access(db)
                except Exception:  # noqa: BLE001 - retried at the next start
                    await db.rollback()
                    log.exception("The access move did not run: the next start retries it")
                # The agents a workspace had turned off, of modules loaded since.
                try:
                    await policy_tree.deny_deferred_agents(db)
                except Exception:  # noqa: BLE001 - they stay set aside for the next start
                    await db.rollback()
                    log.exception("The turned-off agents of modules loaded since were not denied")
    except Exception:
        log.exception("Nexus could not set up its authorization in IAM: every request is refused")


async def _complete_access_report() -> None:
    """The access move's decisions compared, after the start
    (``access_model.complete_report``): the start that moves does not wait for
    them (tens of minutes on a large deployment), and one restarted before they are
    compared compares them again. One API process at a time; another goes on
    without waiting."""
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal, async_engine
    from naas_abi.apps.nexus.apps.api.app.services.iam import access_model, container_names

    try:
        async with container_names.lock_if_free(async_engine, container_names.REPORT_LOCK) as held:
            if held:
                await access_model.complete_report(AsyncSessionLocal)
    except Exception:  # noqa: BLE001 - compared again at the next start
        logging.getLogger(__name__).exception(
            "The access move's decisions were not compared: the next start compares them"
        )


async def _container_defaults_after_seeds() -> None:
    """The seeds' organizations and workspaces get theirs, once the moves are
    recorded (before, the move makes their access policies, which ``migrate``
    adopts at the start that follows), under the moves' lock, so two API processes
    never make the same container's twice."""
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal, async_engine
    from naas_abi.apps.nexus.apps.api.app.services.iam import container_defaults, container_names

    if container_defaults.moves_pending():
        return
    try:
        async with container_names.moves_lock(async_engine):
            async with AsyncSessionLocal() as db:
                await container_defaults.migrate(db)
    except Exception:  # noqa: BLE001 - made at the next start; nobody gains anything meanwhile
        logging.getLogger(__name__).exception(
            "Access policies and default groups of the seeded organizations and workspaces"
        )


_upgrade_watch_task: asyncio.Task[None] | None = None
# How often a process that still refuses module scopes and features re-reads
# whether another API process has recorded the moves.
UPGRADE_WATCH_SECONDS = 60.0


def _watch_upgrade() -> None:
    """While this process waits for a move (``authz.upgrading``), re-read
    ``iam_migrations`` every ``UPGRADE_WATCH_SECONDS``: a replica whose start did
    not make the moves stops refusing once another one has recorded them."""
    global _upgrade_watch_task
    from naas_abi.apps.nexus.apps.api.app.services.iam import authz

    if not authz.upgrading() or (_upgrade_watch_task and not _upgrade_watch_task.done()):
        return

    async def watch() -> None:
        from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
        from naas_abi.apps.nexus.apps.api.app.services.iam import container_names

        log = logging.getLogger(__name__)
        while authz.upgrading():
            await asyncio.sleep(UPGRADE_WATCH_SECONDS)
            try:
                async with AsyncSessionLocal() as db:
                    if not await container_names.refresh_pending(db):
                        log.info("The moves are recorded: module scopes and features are decided")
            except Exception:  # noqa: BLE001 - read again at the next tick
                log.warning("Could not read whether the moves are recorded", exc_info=True)

    _upgrade_watch_task = asyncio.get_running_loop().create_task(watch())


async def _move_before_container_paths(db: Any, log: logging.Logger) -> None:
    """The start-up moves written for the grammar before container paths: the
    per-workspace feature overrides, the role features and the sets. Each is
    recorded once done; a failure is retried at the next start and never keeps
    the rest of authorization from being set up."""
    from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings
    from naas_abi.apps.nexus.apps.api.app.services.iam import (
        feature_overrides,
        policy_tree,
        role_features,
    )

    try:
        await feature_overrides.migrate_feature_overrides(db, live_settings().feature_flags)
    except Exception:
        await db.rollback()
        log.exception("The workspace feature overrides were not moved")
    # No role brings a feature: what each role had in each workspace becomes that
    # workspace's policy, once, for who holds the role there.
    try:
        await role_features.migrate_role_features(db, live_settings().feature_flags)
    except Exception:
        await db.rollback()
        log.exception("The role features were not moved into workspace policies")
    # The sets and the workspace toggles become a tree of policies, once, nobody
    # gaining or losing access (after the moves above).
    await policy_tree.migrate_sets(db)


async def _hint_unlinked_users() -> None:
    """Accounts of the old login that no identity provider signs in yet: they are
    linked at the first sign-in through the built-in provider, once the provider
    knows them (``abi user migrate``). Said once at start, beyond the people the
    configuration lists (those are made at the provider by the seeds)."""
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
    from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.secondary.postgres import (
        OidcSessionSecondaryAdapterPostgres,
    )

    try:
        async with AsyncSessionLocal() as db:
            unlinked = await OidcSessionSecondaryAdapterPostgres(db).list_legacy_users()
    except Exception:  # noqa: BLE001 - a hint, never a reason not to start
        return
    configured = {str(u.email).strip().lower() for u in settings.users}
    waiting = [u for u in unlinked if u.email.lower() not in configured]
    if waiting:
        logging.getLogger(__name__).warning(
            "%d account(s) of the old login are not linked to an identity provider yet. "
            "Run `abi user migrate` (then `--apply`): each person signs in with the code "
            "the built-in provider mails them, and keeps their roles and data.",
            len(waiting),
        )


def _warn_of_the_shared_pages_sso_secret() -> None:
    """``PAGES_SSO_SECRET`` signed every portal's token; each app has its own now.
    Read where ``Settings`` read it: the process environment and ``.env``."""
    from naas_abi.apps.nexus.apps.api.app.core.config import settings_environment
    from naas_abi.apps.nexus.apps.api.app.services.apps.pages_sso import shared_secret_warning

    message = shared_secret_warning(settings_environment())
    if message:
        logging.getLogger(__name__).warning(message)


async def _migrate_pending_invitations() -> None:
    """Pending invitations become invited people, once (``services/invites/migration.py``),
    in the background: the identity provider they name may answer after the API
    starts. Not while IAM's names wait to become container paths (the grants are
    named in them): the next start does it."""
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal, async_engine
    from naas_abi.apps.nexus.apps.api.app.services.iam import authz
    from naas_abi.apps.nexus.apps.api.app.services.invites.runtime import migrate_when_ready

    if authz.upgrading():
        logging.getLogger(__name__).info(
            "Pending invitations are moved to the people directory once IAM's moves are recorded"
        )
        return
    await migrate_when_ready(AsyncSessionLocal, async_engine)


def _start_notifications() -> None:
    """Configure the engine's notification service and relay its live changes. With no
    engine (a test, standalone Nexus) or no service, nothing to do: the routes answer 503."""
    from naas_abi.apps.nexus.apps.api.app.services.notifications import runtime as notifications

    log = logging.getLogger(__name__)
    try:
        from naas_abi import ABIModule

        engine = ABIModule.get_instance().engine
        if not engine.services.notification_available():
            log.info("No notification service: notifications stay off")
            return
        if not notifications.configure(engine, settings.frontend_url):
            log.info("The notification service is another engine's: not configured here")
    except Exception:  # noqa: BLE001 - the rest of Nexus starts
        log.exception("Unable to configure the notification service")
        return
    try:
        notifications.start_live_relay()
    except Exception:  # noqa: BLE001 - the inbox then updates on reload only
        log.exception("Unable to start the notification live relay")


def _start_work_changes() -> None:
    """Subscribe this process's work hub to the board changes on the bus, for the SSE
    streams of ``/api/work/workspaces/{id}/changes``. With no work service or no bus,
    nothing to do: the stream answers 503 and the board updates on reload only."""
    from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
        work__primary_adapter__changes as work_changes,
    )

    try:
        work_changes.start_on_engine()
        # uvicorn waits for the open responses before the shutdown: the streams end
        # at the exit signal.
        work_changes.stop_on_exit()
    except Exception:  # noqa: BLE001 - the rest of Nexus starts
        logging.getLogger(__name__).exception("Unable to start the work board changes")


def _install_workspace_models() -> None:
    """The engine asks Nexus which chat model a remote module's turn uses in the
    workspace it runs in (its offer's Models section, ``iam/workspace_models``). Read on
    this loop. With no engine (a test), nothing to register."""
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.services.iam import workspace_models

    try:
        from naas_abi import ABIModule

        registry = ABIModule.get_instance().engine.services.model_registry
    except Exception:  # noqa: BLE001 - no engine here: no remote module turns either
        logging.getLogger(__name__).warning(
            "No model registry: remote modules' turns keep their own models"
        )
        return
    workspace_models.install_substitute(registry, asyncio.get_running_loop())


def _install_agent_session_offer_check() -> None:
    """The engine's ``agent_session`` service asks Nexus whether a session's workspace
    offers the feature and the profile's model (``agent_sessions/offer_check``), read on
    this loop. Until a host registers it, the service refuses every start. With no
    engine, or no such service, nothing to register."""
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.services.agent_sessions import offer_check

    try:
        from naas_abi import ABIModule

        engine = ABIModule.get_instance().engine
        services = engine.services
        if not services.agent_session_available():
            return
        service = services.agent_session
        configured = engine.configuration.services.agent_session
    except Exception:  # noqa: BLE001 - no engine here: no agent sessions either
        return
    # A NATS client of another engine with the offer check on: refused (NOT_SERVING).
    offer_check.install(
        service,
        asyncio.get_running_loop(),
        offer_check=configured is None or configured.offer_check,
    )


def _install_work_workspace_names() -> None:
    """The work service names workspaces in its coordinators' and Masters' briefs by the
    names Nexus keeps (``coordinator_labels.install_workspace_names``), read on this loop.
    With no engine, or no work service, nothing to register: it names them by their ids."""
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.services.work import coordinator_labels

    try:
        from naas_abi import ABIModule

        services = ABIModule.get_instance().engine.services
        if not services.work_available():
            return
        service = services.work
    except Exception:  # noqa: BLE001 - no engine here: no work agents either
        return
    coordinator_labels.install_workspace_names(service, asyncio.get_running_loop())


async def _offer_moves() -> None:
    """What moves into each access policy, once each (``search_sources_offer``,
    ``ontologies_offer``, ``files_offer``, ``graphs_offer``, ``models_offer``,
    ``maps_offer``, ``given_data_offer``), what each organization's people hold
    (``org_people_view``), each organization's one access policy, its own
    (``organization_access``: a copy of "<O> access", where IAM will not give it in place,
    carries what the moves above wrote), and, last, what its organization's access denies
    taken out of each workspace's offer (``organization_refusals``, issue #2052), then each
    organization's access still in an older form made an allow-list
    (``organization_allow_lists``, issue #2137), and the created ontologies the workspaces
    offer opened in their organizations' (``created_ontologies_bound``, issue #2295). Not
    while IAM's moves wait: the next start does it."""
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
    from naas_abi.apps.nexus.apps.api.app.services.iam import (
        authz,
        created_ontologies_bound,
        files_offer,
        given_data_offer,
        graphs_offer,
        maps_offer,
        models_offer,
        ontologies_offer,
        org_people_view,
        organization_access,
        organization_allow_lists,
        organization_refusals,
        search_sources_offer,
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam import runtime as iam_runtime

    if authz.upgrading():
        return
    for move in (
        search_sources_offer,
        ontologies_offer,
        files_offer,
        graphs_offer,
        org_people_view,
        models_offer,
        maps_offer,
        given_data_offer,
        organization_access,
        organization_refusals,
        organization_allow_lists,
        created_ontologies_bound,
    ):
        try:
            async with AsyncSessionLocal() as db:
                await move.migrate(db, iam_runtime.iam())
        except Exception:  # noqa: BLE001 - retried at the next start
            logging.getLogger(__name__).exception(f"{move.MIGRATION_NAME} could not run")


async def _copy_audit_history() -> None:
    """What ``audit_logs`` holds, copied once into the event log: the administration
    changes as their change types (``audit_events_v1``, #1866), then the sign-ins,
    sign-outs and token revocations (``auth_events_v1``, #1941). Each is written there
    only now. Retried at the next start when it cannot run (no event log, a failure)."""
    from naas_abi.apps.nexus.apps.api.app.core.database import async_engine
    from naas_abi.apps.nexus.apps.api.app.services.oidc import auth_logs_migration
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary import (
        audit_logs_migration,
    )
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.event_audit_log import (  # noqa: E501
        engine_events,
    )

    log = logging.getLogger(__name__)
    for migration, what in (
        (audit_logs_migration, "audit"),
        (auth_logs_migration, "sign-in"),
    ):
        try:
            report = await migration.migrate(lambda: async_engine, engine_events())
        except Exception:  # noqa: BLE001 - retried at the next start
            log.exception(
                f"The {what} history was not copied into the event log: the next start retries"
            )
            continue
        if report is not None:
            log.info(f"The {what} history copied into the event log: {report.to_json()}")


async def _restore_lost_ontologies() -> None:
    """The ontologies made in workspaces whose catalog entry a platform rebuild removed
    before #2199, given back to the workspace that made them (``ontology/sharing``); then
    the version histories of ontologies deleted long ago, purged (#2200). Retried at the
    next start when it cannot run."""
    from naas_abi.apps.nexus.apps.api.app.services.ontology.sharing import (
        restore_lost_ontologies,
    )
    from naas_abi.apps.nexus.apps.api.app.services.registry import ServiceRegistry

    try:
        await restore_lost_ontologies(ServiceRegistry.instance().ontology)
    except Exception:  # noqa: BLE001 - retried at the next start
        logging.getLogger(__name__).exception(
            "Lost ontologies were not restored: the next start retries"
        )
    try:
        # The histories of ontologies deleted 30 days ago (#2200); a deletion purges too.
        await ServiceRegistry.instance().ontology.purge_histories()
    except Exception:  # noqa: BLE001 - retried at the next start or deletion
        logging.getLogger(__name__).exception("Old ontology histories were not purged")


async def _place_workspace_resources() -> None:
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
    from naas_abi.apps.nexus.apps.api.app.services.iam import placements

    try:
        async with AsyncSessionLocal() as db:
            await placements.place_existing(db)
    except Exception:
        logging.getLogger(__name__).exception("Nexus could not place its workspaces' resources")


async def _retire_workspace_tasks() -> None:
    """Archive Workspace Tasks' rows to the engine's object storage and drop its tables
    (``core/workspace_tasks_archive.py``), as Nexus's own service account. Never stops the
    start: what fails is logged, and the next start tries again."""
    from naas_abi.apps.nexus.apps.api.app.core.database import async_engine
    from naas_abi.apps.nexus.apps.api.app.core.workspace_tasks_archive import (
        retire_workspace_tasks,
    )
    from naas_abi_core.engine.call_context import as_service_account

    def storage():  # noqa: ANN202 - the engine's ObjectStorageService, None without an engine
        try:
            from naas_abi import ABIModule

            return ABIModule.get_instance().engine.services.object_storage
        except Exception:  # noqa: BLE001 - standalone Nexus: no object storage
            return None

    with as_service_account("api"):
        await retire_workspace_tasks(async_engine, storage)


# A job every API process asks for at start, run by the one whose claim lands: the
# others starting within this many seconds skip it (#1795).
BOOT_JOB_SECONDS = 60.0
RATE_LIMIT_CLEANUP_SECONDS = 24 * 3600.0
# This process's own background tasks, cancelled at shutdown.
_BACKGROUND: set[asyncio.Task[Any]] = set()


def _start_coordination() -> None:
    """Shared invalidation, limits and claims (``services/coordination``), and the
    Socket.IO rooms on the same broadcast when it reaches other processes."""
    log = logging.getLogger(__name__)
    try:
        from naas_abi.apps.nexus.apps.api.app.services.coordination import (
            runtime as coordination,
        )

        coordination.start_coordination()
        if coordination.shared():
            from naas_abi.apps.nexus.apps.api.app.services.websocket.broadcast_manager import (
                BroadcastSocketIOManager,
                use_manager,
            )
            from naas_abi.apps.nexus.apps.api.app.services.websocket.runtime import sio

            use_manager(sio, BroadcastSocketIOManager(coordination.broadcast()))
            log.info("✓ Coordination with the other API processes on the engine's bus")
    except Exception:  # noqa: BLE001 - one process still works alone
        log.exception("Coordination could not start: this process works alone")


def _stop_coordination() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.coordination import runtime as coordination
    from naas_abi.apps.nexus.apps.api.app.services.websocket.runtime import sio

    listener = getattr(sio.manager, "thread", None)
    if listener is not None and hasattr(listener, "cancel"):
        listener.cancel()
    coordination.stop_coordination()


async def _cleanup_rate_limit_events() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.rate_limit import (
        cleanup_old_rate_limit_events,
    )

    await cleanup_old_rate_limit_events()


async def _startup(app: FastAPI) -> None:
    """Application startup handler."""
    configure_logging()

    from naas_abi.apps.nexus.apps.api.app.services.registry_bootstrap import (
        initialize_nexus_service_registry,
    )

    initialize_nexus_service_registry()

    # How this process works with the other API processes (#1795): the engine's bus
    # and key-value store when it has them, this process alone otherwise.
    _start_coordination()

    # What every start does once for all: one API process at a time (#1795).
    from naas_abi.apps.nexus.apps.api.app.core import database
    from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary import (
        advisory_lock,
    )

    async with advisory_lock.held(
        database.async_engine, advisory_lock.BOOT_LOCK, what="The start-up section"
    ):
        await _boot_section(app)

    await _after_boot(app)
    _check_relying_apps()

    # The Slides render check's Chromium, warm before the first save (#2205).
    from naas_abi.apps.nexus.apps.api.app.services.slides.deck_check import start_render_pool

    start_render_pool()

    # The agent's export_deck on the export service (#2208), on this process's loop.
    from naas_abi.apps.nexus.apps.api.app.services.slides.agent import register_deck_exporter

    register_deck_exporter(app)


def _check_relying_apps() -> None:
    """The registered relying apps against the engine's identity providers
    (#2046): an app naming no provider, or whose client is Nexus's own there,
    stops the start (``relying_apps.runtime.check_registered_apps``)."""
    from naas_abi.apps.nexus.apps.api.app.services.relying_apps.runtime import (
        check_registered_apps,
    )

    check_registered_apps()


async def _boot_section(app: FastAPI) -> None:
    """Migrations, the secrets' move, IAM's preparation, the seeds and what follows
    them: idempotent, and run by one API process at a time (``_startup`` holds the
    boot lock), so processes starting together never race on the schema or on a
    find-or-create."""
    # Initialize database (run migrations) with retry logic
    try:
        await init_db()
        print("✓ Database ready")
    except ConnectionError as e:
        print(f"✗ Database initialization failed: {e}")
        print("  API will not start without database connection.")
        raise

    # Workspace Tasks was removed: its tables are archived to object storage, then dropped.
    await _retire_workspace_tasks()

    await _move_secrets_to_the_secrets_key(app)

    # Nexus's authorization lives in IAM: its action catalog and feature policies,
    # and (once) the memberships and superadmin flags it kept itself before.
    await _prepare_iam()
    await _offer_moves()
    _install_workspace_models()
    _install_agent_session_offer_check()
    _install_work_workspace_names()
    _watch_upgrade()
    await _hint_unlinked_users()
    _warn_of_the_shared_pages_sso_secret()

    # Apply config-driven user/org/workspace seeds from config.yaml.
    from naas_abi.apps.nexus.apps.api.app.core.org_seed import apply_configuration_seeds

    # Before seeds: users, workspaces and memberships the configuration creates
    # or changes are logged as identity events, triggered via "configuration".
    _install_identity_event_capture()
    # Also before seeds, so users and workspaces the configuration creates get their drives set up.
    _install_drive_writers()
    from naas_abi_core.engine.call_context import as_service_account
    from naas_abi_core.services.event.context import event_triggered_via

    # Housekeeping for no user: Nexus's own service account.
    with as_service_account("api"):
        via = event_triggered_via.set("configuration")
        try:
            await apply_configuration_seeds()
        finally:
            event_triggered_via.reset(via)

    # After seeds, so every workspace of the configuration exists: the kernel
    # resources Nexus keeps for each are placed in it, which is what lets its
    # members' roles reach them.
    await _place_workspace_resources()
    # The organizations and workspaces the seeds made get their access policy
    # and default groups (those the routes create get them at once).
    await _container_defaults_after_seeds()


async def _after_boot(app: FastAPI) -> None:
    """What each API process starts for itself once the boot section is done."""
    # Maps feeds, layers and basemaps declared by modules (artifacts/maps/{layers/**,basemaps/*}/manifest.json),
    # then config Maps ids (workspaces[].maps) that nothing provides. Both only
    # log errors, never fail the start.
    from naas_abi.apps.nexus.apps.api.app.services.maps.adapters.primary.workspace_defaults import (  # noqa: E501
        report_unknown_workspace_map_ids,
    )
    from naas_abi.apps.nexus.apps.api.app.services.maps.manifests import (
        register_module_manifests,
    )

    try:
        from naas_abi import ABIModule

        abi_module = ABIModule.get_instance()
        modules = [
            abi_module,
            *(m for m in abi_module.engine.modules.values() if m is not abi_module),
        ]
    except Exception:  # noqa: BLE001 - standalone Nexus: no ABI engine, no module manifests
        modules = []
    register_module_manifests(app, modules)
    # Remote modules (their own worker, in NATS discovery) serve theirs: a first
    # read, bounded, then a refresh in this process for those that start later or
    # change (#1979).
    from naas_abi.apps.nexus.apps.api.app.services.maps.remote.factory import (
        get_remote_maps_source,
    )
    from naas_abi.apps.nexus.apps.api.app.services.maps.remote.sync import (
        start_remote_maps_sync,
    )
    from naas_abi_core.engine.call_context import as_service_account

    with as_service_account("api"):
        await start_remote_maps_sync(app, get_remote_maps_source())
    report_unknown_workspace_map_ids(app)

    # An ABI restart clears the settings pages' 24h API cache (after seeds, which
    # may have changed users, workspaces and organizations).
    await asyncio.to_thread(_invalidate_settings_cache)

    _follow_access_changes()
    # Tasks copy the context they are created in: Nexus's own housekeeping.
    with as_service_account("api"):
        # After seeds, so seeded users/workspaces are in the graph on first boot. By
        # one of the API processes starting together (#1795).
        asyncio.create_task(
            run_claimed("identity_graph.start", BOOT_JOB_SECONDS, _sync_identity_graph)
        )
        # After seeds too: users and workspaces created before the drive writers get theirs.
        asyncio.create_task(run_claimed("drives.backfill", BOOT_JOB_SECONDS, _backfill_drives))
        # After seeds and the moves: pending invitations become invited people.
        asyncio.create_task(_migrate_pending_invitations())
        # The audit_logs history, copied once into the event log (#1866, #1941), by
        # one of the API processes starting together.
        asyncio.create_task(
            run_claimed("audit_history.copy", BOOT_JOB_SECONDS, _copy_audit_history)
        )
        # The access move's report: who gains and loses what, compared from IAM as
        # it was before the move, while the API serves.
        asyncio.create_task(_complete_access_report())
        # Ontologies a platform rebuild took out of their workspace's catalog (#2199),
        # given back, by one of the API processes starting together.
        asyncio.create_task(
            run_claimed("ontology.restore", BOOT_JOB_SECONDS, _restore_lost_ontologies)
        )

    # The graph read model (#1737): bound to this loop, reconciled once in the background.
    try:
        from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.jobs import (
            start_graph_read_model,
        )

        start_graph_read_model()
    except Exception:
        logging.getLogger(__name__).exception("Unable to start the graph read model")

    try:
        start_chat_ingestion_consumer(app)
    except Exception:
        logging.getLogger(__name__).exception("Unable to start chat ingestion consumer")

    # Folder archives prepared in the background (#1786 S2): this process's worker
    # (its own threads, never the event loop) and the hourly purge of expired zips.
    try:
        from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.runtime import (
            start_archive_jobs,
        )

        await start_archive_jobs()
    except Exception:
        logging.getLogger(__name__).exception("Unable to start the prepared archives")

    # The analytics rollups: the log's consumer, the one-time backfill and the daily
    # purge of raw events (services/analytics/jobs.py), after seeds so the
    # backfill stamps seeded workspaces' organizations.
    try:
        from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
        from naas_abi.apps.nexus.apps.api.app.services.analytics.jobs import (
            start_analytics_jobs,
        )

        start_analytics_jobs(AsyncSessionLocal)
    except Exception:
        logging.getLogger(__name__).exception("Unable to start the analytics rollups")

    # The notification service: its gate (the platform's offer of "notifications"), the
    # web app's base URL for its email links, and the relay of its live changes to each
    # person's Socket.IO room (services/notifications).
    _start_notifications()
    _start_work_changes()

    # Pre-populate the agent class registry in the background so the first
    # GET /agents/ request returns instantly from cache instead of waiting
    # for all agent modules to be imported.  create_task returns immediately.
    asyncio.create_task(_prefetch_agent_class_registry())

    # Pre-populate the marketplace catalog so first GET /modules/ is instant.
    asyncio.create_task(_prefetch_modules_catalog())

    # Reconcile the AI model catalog into Postgres (new models + source changes),
    # preserving any frontend property overrides. By one of the processes starting.
    asyncio.create_task(run_claimed("model_catalog.sync", BOOT_JOB_SECONDS, _sync_model_catalog))

    # The rate limiter's old attempts, removed daily by one API process.
    with as_service_account("api"):
        _BACKGROUND.add(
            asyncio.create_task(
                periodically(
                    "rate_limit.cleanup",
                    RATE_LIMIT_CLEANUP_SECONDS,
                    _cleanup_rate_limit_events,
                    first_delay=60.0,
                )
            )
        )

    # # Auto-start Ollama and pull the project's default chat model
    # print("Checking Ollama status...")
    # # Gate autostart behind config flag to avoid process management in prod
    # required_model = DEFAULT_MODEL
    # if settings.enable_ollama_autostart:
    #     ollama_result = await ensure_ollama_ready(required_model=required_model)
    # else:
    #     # Do not attempt to start; only report current status
    #     from naas_abi.apps.nexus.apps.api.app.services.ollama import (
    #         get_installed_models,
    #         is_ollama_running,
    #     )
    #     running = await is_ollama_running()
    #     models = await get_installed_models() if running else []
    #     ollama_result = {
    #         "ollama_installed": running or bool(models),
    #         "ollama_running": running,
    #         "ollama_started_by_nexus": False,
    #         "model_available": any(required_model in m for m in models),
    #         "model_pulled": False,
    #         "models": models,
    #         "error": None,
    #     }
    # app.state.ollama_status = ollama_result
    # if ollama_result["ollama_running"]:
    #     started_msg = " (started by NEXUS)" if ollama_result.get("ollama_started_by_nexus") else ""
    #     print(f"Ollama: running{started_msg} - models: {ollama_result['models']}")
    # elif ollama_result["ollama_installed"]:
    #     print(
    #         "Ollama: installed but not running - "
    #         f"{ollama_result.get('error', 'not started')} "
    #         f"(autostart={'on' if settings.enable_ollama_autostart else 'off'})"
    #     )
    # else:
    #     print("Ollama: not installed - install from https://ollama.ai for local AI")


async def _shutdown(app: FastAPI) -> None:
    """Application shutdown handler."""
    from naas_abi.apps.nexus.apps.api.app.services.analytics.jobs import stop_analytics_jobs

    stop_analytics_jobs()
    from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
        work__primary_adapter__changes as work_changes,
    )

    work_changes.HUB.stop()

    maps_remote_sync = getattr(app.state, "maps_remote_sync", None)
    if maps_remote_sync is not None:
        maps_remote_sync.cancel()

    from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.runtime import (
        stop_archive_jobs,
    )

    await stop_archive_jobs()

    for task in list(_BACKGROUND):
        task.cancel()
    _BACKGROUND.clear()
    _stop_coordination()

    from naas_abi.apps.nexus.apps.api.app.services.slides.deck_check import stop_render_pool

    stop_render_pool()

    from naas_abi.apps.nexus.slides.export_port import set_deck_exporter

    set_deck_exporter(None)

    from naas_abi.apps.nexus.apps.api.app.services.oidc import sign_in_log

    # The sign-ins and sign-outs still queued go to the event log (#1941).
    sign_in_log.close(timeout=5.0)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan handler."""
    await _startup(app)
    yield
    await _shutdown(app)


# FastAPI's own interactive docs (development only) are HTML with scripts.
_DOCS_PATHS = frozenset({"/docs", "/redoc", "/docs/oauth2-redirect"})
# The engine's landing page (``naas_abi_core.apps.api``): a fixed template with
# its configured title and logo escaped in, no user bytes.
_LANDING_PATH = "/"


def _with_own_policy(own: str | None, global_policy: str) -> str:
    own = (own or "").strip().rstrip(";").strip()
    return f"{own}; {global_policy}" if own else global_policy


# Security Headers Middleware
class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add security headers to all responses."""

    async def dispatch(self, request: Request, call_next):
        # Skip security headers for WebSocket upgrade requests
        # The routed path, not ``request.url``: the URL is rebuilt from ``Host``.
        path = routed_path(request)
        if path.startswith("/ws/") or request.headers.get("upgrade") == "websocket":
            return await call_next(request)

        response: Response = await call_next(request)

        # Not switchable: user bytes of an active type (SVG, HTML, script) never
        # run on this origin, which holds the session cookie. Sandboxed apps
        # (embeddable paths) and the dev docs carry policies of their own.
        # The built-in IdP's login pages are the one active content this origin
        # serves as itself: they are sandboxed by their own policy (no script),
        # which the net would turn into a download.
        trusted = is_idp_path(path)
        if (
            not trusted
            and not is_embeddable(path)
            and path not in _DOCS_PATHS
            and path != _LANDING_PATH
        ):
            harden_active_content(response.headers)

        if settings.enable_security_headers:
            # Prevent MIME type sniffing
            response.headers["X-Content-Type-Options"] = "nosniff"

            # Prevent clickjacking — allow /app-html/ and /app-preview/ assets
            # to be embedded in iframes.
            embeddable = is_embeddable(path)
            if embeddable:
                # Only configured origins may frame these paths, never the
                # request's own Origin or Referer. Local dev origins arrive
                # through the CORS origins (`abi dev up` sets
                # ABI_CORS_EXTRA_ORIGINS).
                ancestors = frame_ancestors(
                    getattr(settings, "frontend_url", ""),
                    getattr(request.app.state, "abi_cors_origins", ()),
                )
                response.headers["Content-Security-Policy"] = embed_csp(
                    response.headers.get("Content-Security-Policy"), ancestors
                )
            else:
                response.headers["X-Frame-Options"] = "DENY"

            # Referrer policy, unless the route set a stricter one (remote apps).
            response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")

            # Permissions policy (restrict features)
            response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"

            # HSTS (only in production)
            if settings.environment == "production":
                response.headers["Strict-Transport-Security"] = (
                    "max-age=31536000; includeSubDomains"
                )

            # CSP (if configured) — skip bundled and preview app HTML; embed CSP set above.
            if not embeddable and not trusted:
                # The route's own policy (a sandbox) stays in front of the global one.
                own_policy = response.headers.get("Content-Security-Policy")
                if settings.content_security_policy:
                    response.headers["Content-Security-Policy"] = _with_own_policy(
                        own_policy, settings.content_security_policy
                    )
                elif settings.environment == "production":
                    # Strict default CSP for production (no 'unsafe-*').
                    # Generate a per-response nonce in case any HTML is ever served via this app.
                    import secrets

                    nonce = secrets.token_urlsafe(16)
                    csp = (
                        "default-src 'self'; "
                        "base-uri 'self'; "
                        "frame-ancestors 'none'; "
                        "object-src 'none'; "
                        f"script-src 'self' 'nonce-{nonce}'; "
                        "style-src 'self'; "
                        "img-src 'self' data: https:; "
                        "font-src 'self' data:; "
                        "connect-src 'self' https:; "
                        "upgrade-insecure-requests"
                    )
                    response.headers["Content-Security-Policy"] = _with_own_policy(own_policy, csp)
                    # Expose nonce for any upstream that may render templates (informational only)
                    response.headers["X-CSP-Nonce"] = nonce

        return response


async def health_check() -> dict[str, str]:
    """Health check endpoint."""
    return {"status": "healthy", "service": "nexus-api"}


async def ollama_status():
    """Get current Ollama status - models, running state, etc."""
    return await get_ollama_status()


async def ollama_pull_model(model: str = DEFAULT_MODEL):
    """Trigger a model pull. Returns immediately, pull runs in background."""
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.services.ollama import is_ollama_running, pull_model

    if not await is_ollama_running():
        return {"success": False, "error": "Ollama is not running"}

    # Start pull in background
    asyncio.create_task(pull_model(model))
    return {"success": True, "message": f"Pulling {model} in background..."}


async def ollama_ensure_ready(model: str = DEFAULT_MODEL):
    """Ensure Ollama is running and the requested model is available.

    Returns a lightweight status with a `ready` flag consumed by the frontend
    to decide whether to retry the pending chat request automatically.
    """
    result = await ensure_ollama_ready(required_model=model)
    ready = bool(
        result.get("ollama_running")
        and (result.get("model_available") or result.get("model_pulled"))
    )
    return {"ready": ready, "status": result}


def _register_startup_handlers(app: FastAPI) -> None:
    async def on_startup() -> None:
        await _startup(app)

    async def on_shutdown() -> None:
        await _shutdown(app)

    # The router holds the hooks (FastAPI dropped them from the app with
    # Starlette 1.0); the app's lifespan runs them.
    app.router.on_startup.append(on_startup)
    app.router.on_shutdown.append(on_shutdown)


def _configure_middleware(app: FastAPI) -> None:
    cors_origins = configured_origins(app)
    logger = logging.getLogger(__name__)
    cors_kwargs = {
        "allow_origins": cors_origins,
        "allow_credentials": True,
        "allow_methods": ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        # X-CSRF-Token: a cookie session's requests that change state (services/oidc).
        "allow_headers": [
            "Authorization",
            "Content-Type",
            "Accept",
            "X-Requested-With",
            "X-Nexus-Cache",
            "X-CSRF-Token",
        ],
        "expose_headers": ["Content-Length", "Content-Range", "X-Nexus-Cache"],
    }
    # In local development the web dev server can bind any free port (the allocator bumps
    # to the next port when one is still in TIME_WAIT after a restart), so accept any
    # localhost origin to avoid CORS breakage on every restart. Never enabled outside local/dev.
    # The terminal WebSocket checks a handshake's Origin with the same rule (core/origins).
    if local_origins_allowed():
        cors_kwargs["allow_origin_regex"] = LOCAL_ORIGIN_REGEX
    logger.info(
        f"[CORS] Configured origins: {cors_origins} (regex: {cors_kwargs.get('allow_origin_regex')})"
    )
    # The same entries make the embeddable paths' frame-ancestors, which keeps
    # only real origins (core/frame_headers): name the rest once, here.
    ignored = ignored_frame_origins(getattr(settings, "frontend_url", ""), cors_origins)
    if ignored:
        logger.warning(f"[frame-ancestors] ignored origins: {ignored}")
    # Settings pages' 24h API cache. Added before CORS so it sits inside it: cached
    # answers still go out through CORS and get its headers.
    from naas_abi.apps.nexus.apps.api.app.services.settings_cache.middleware import (
        SettingsCacheMiddleware,
    )

    app.add_middleware(SettingsCacheMiddleware)
    # During a view (services/view_as): read-only and confined to one workspace. Right
    # outside the cache, which it must refuse before the cache answers anything, and
    # inside CORS, so its refusals carry the headers the web app needs to read them.
    from naas_abi.apps.nexus.apps.api.app.services.view_as.adapters.primary.view_as__primary_adapter__ASGI import (  # noqa: E501
        ViewGuardMiddleware,
    )

    app.add_middleware(ViewGuardMiddleware)
    # Request bodies of /api/ stay under one limit (413 past it), read before any
    # route or form parser spools them. Inside CORS, so the web app reads the 413.
    from naas_abi.apps.nexus.apps.api.app.core.request_body import RequestBodyLimitMiddleware

    app.add_middleware(RequestBodyLimitMiddleware, max_bytes=settings.max_request_body_bytes)
    app.add_middleware(CORSMiddleware, **cors_kwargs)
    app.add_middleware(SecurityHeadersMiddleware)

    # Each request is the boundary of IAM's action log (#1865): the actions it was
    # allowed are recorded once it succeeded.
    from naas_abi.apps.nexus.apps.api.app.services.iam.action_scope import (
        ActionScopeMiddleware,
    )

    app.add_middleware(ActionScopeMiddleware)

    # Per-actor HTTP activity log. Reads ActivityLogService from
    # app.state.activity_log_service (wired by the engine); if absent,
    # the middleware is a no-op.
    from naas_abi.apps.nexus.apps.api.app.services.activity_log.HttpActivityLogMiddleware import (
        HttpActivityLogMiddleware,
    )

    app.add_middleware(HttpActivityLogMiddleware)

    # Who and which workspace each request acts for, stamped on every event.
    from naas_abi.apps.nexus.apps.api.app.services.identity_events.middleware import (
        RequestIdentityMiddleware,
    )

    app.add_middleware(RequestIdentityMiddleware)

    # Remote app pages preflight from an opaque origin, which the CORS
    # middleware refuses: answered outside it.
    from naas_abi.apps.nexus.apps.api.app.services.apps.remote.http_routes import (
        RemoteAppPreflight,
        redact_grants_in_access_log,
    )

    app.add_middleware(RemoteAppPreflight)
    # A remote app's path holds its grant: never print it in the access log.
    redact_grants_in_access_log()
    # No terminal byte in uvicorn's WebSocket lines, and a terminal socket's path only.
    from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__terminal import (  # noqa: E501
        install_websocket_log_filter,
    )

    install_websocket_log_filter()

    # OpenShell's OCSF records (POST <path>/v1/logs), when the engine's agent_session
    # has a receiver: outside the user API (its sign-in, its activity log, its CORS).
    from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__OTLP import (  # noqa: E501
        OcsfReceiverMiddleware,
    )

    app.add_middleware(OcsfReceiverMiddleware)

    # Outermost: one span per request, around everything else (no-op unless the
    # engine config enables telemetry).
    from naas_abi.apps.nexus.apps.api.app.core.tracing import TracingMiddleware

    app.add_middleware(TracingMiddleware)


async def serve_app_html(path: str) -> FileResponse:
    """Serve a browser asset from any loaded module's apps directory.

    Resolution uses the pre-built asset-path map from the apps catalog scan
    so no module lookup is needed at request time.
    """
    from naas_abi.apps.nexus.apps.api.app.services.apps.adapters.primary.apps__primary_adapter__FastAPI import (
        _scan_apps_html_paths,
    )

    html_map = _scan_apps_html_paths()
    file_path = html_map.get(path)
    if not file_path:
        raise HTTPException(status_code=404, detail=f"App HTML not found: {path}")

    if not Path(file_path).is_file():
        raise HTTPException(status_code=404, detail="File not found on disk")

    return FileResponse(file_path)


async def serve_provider_logo(provider_id: str) -> FileResponse:
    """Serve a marketplace AI provider's logo from disk.

    Public (no auth) so plain ``<img>`` tags can load it, and
    config-independent so logos render for providers that aren't enabled —
    matching the provider catalog, which lists every module regardless of state.
    """
    from naas_abi.apps.nexus.apps.api.app.services.providers.model_catalog import (
        resolve_provider_logo_for_id,
    )

    file_path = resolve_provider_logo_for_id(provider_id)
    if file_path is None:
        raise HTTPException(status_code=404, detail=f"No logo for provider {provider_id!r}")
    return FileResponse(file_path)


def _register_routes(app: FastAPI) -> None:
    # Include API router
    app.include_router(api_router, prefix="/api")
    # Graph map layers: always mounted (empty until a module registers one), so
    # the web's request is a list, not a 404. Needs the ABI engine.
    try:
        from naas_abi.apps.nexus.apps.api.app.services.maps.adapters.primary.fastapi import (
            install_maps_layers,
        )

        install_maps_layers(app)
    except ValueError:
        logging.getLogger(__name__).info("Maps graph layers: no ABI engine, not mounted")

    app.add_api_route("/health", health_check, methods=["GET"])
    from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (
        get_current_user_required,
        require_superadmin,
    )
    from naas_abi_core.apps.api.app_html_auth import require_app_html_token

    # Status reveals the internal Ollama URL and models: signed-in users only.
    # Pulling models and starting the server act on the host: superadmins only.
    app.add_api_route(
        "/api/ollama/status",
        ollama_status,
        methods=["GET"],
        dependencies=[Depends(get_current_user_required)],
    )
    app.add_api_route(
        "/api/ollama/pull",
        ollama_pull_model,
        methods=["POST"],
        dependencies=[Depends(require_superadmin)],
    )
    app.add_api_route(
        "/api/ollama/ensure-ready",
        ollama_ensure_ready,
        methods=["POST"],
        dependencies=[Depends(require_superadmin)],
    )
    # The core API's middleware already guards /app-html/; checking here too keeps
    # the route closed when Nexus is served without that middleware.
    # Apps of remote modules, forwarded over NATS. The catalog URL redirects
    # to a grant URL, before the /app-html/ catch-all below; the grant is the
    # only credential of /app-remote/.
    from naas_abi.apps.nexus.apps.api.app.services.apps.remote.http_routes import (
        METHODS as REMOTE_APP_METHODS,
    )
    from naas_abi.apps.nexus.apps.api.app.services.apps.remote.http_routes import (
        open_remote_app,
        redirect_remote_app_root,
        serve_remote_app,
        serve_remote_app_socket,
    )

    # Every method: a user's request is redirected with a 307, which keeps it.
    # A request with no user is refused: a script presents an ``abi_gk_`` link
    # from POST /api/apps/access-token.
    app.add_api_route(
        "/app-html/remote/{module_id}/{app}/{path:path}",
        open_remote_app,
        methods=REMOTE_APP_METHODS,
        dependencies=[Depends(require_app_html_token)],
        include_in_schema=False,
    )
    app.add_api_route(
        "/app-html/remote/{module_id}/{app}",
        open_remote_app,
        methods=REMOTE_APP_METHODS,
        dependencies=[Depends(require_app_html_token)],
        include_in_schema=False,
    )
    app.add_api_route(
        "/app-remote/{grant}/{module_id}/{app}/{path:path}",
        serve_remote_app,
        methods=REMOTE_APP_METHODS,
        include_in_schema=False,
    )
    app.add_api_route(
        "/app-remote/{grant}/{module_id}/{app}",
        redirect_remote_app_root,
        methods=["GET", "HEAD"],
        include_in_schema=False,
    )
    # A page's WebSockets, at relative URLs below its grant root. The catalog URL
    # takes none: a browser does not follow a redirect on a handshake.
    app.add_api_websocket_route(
        "/app-remote/{grant}/{module_id}/{app}/{path:path}",
        serve_remote_app_socket,
    )
    # The built-in identity provider, at its issuer URL: public (a login page
    # has nobody to authenticate yet), forwarded over NATS to the one module
    # bound to it (services/idp).
    from naas_abi.apps.nexus.apps.api.app.services.idp.http_routes import (
        METHODS as IDP_METHODS,
    )
    from naas_abi.apps.nexus.apps.api.app.services.idp.http_routes import serve_idp

    app.add_api_route(
        "/idp/{path:path}",
        serve_idp,
        methods=IDP_METHODS,
        include_in_schema=False,
    )
    app.add_api_route(
        "/app-html/{path:path}",
        serve_app_html,
        methods=["GET"],
        dependencies=[Depends(require_app_html_token)],
    )
    from naas_abi.apps.nexus.apps.api.app.services.apps.projects.adapters.primary.app_projects__primary_adapter__FastAPI import (
        redirect_app_preview_root,
        serve_app_preview,
    )

    app.add_api_route("/app-preview/{token}/{path:path}", serve_app_preview, methods=["GET"])
    app.add_api_route("/app-preview/{token}", redirect_app_preview_root, methods=["GET"])
    app.add_api_route("/provider-logos/{provider_id}", serve_provider_logo, methods=["GET"])


def _first_existing_file(relative: str, *roots: Path) -> Path | None:
    """Return the first existing file under ``roots`` for a relative path."""
    rel = Path(relative)
    if rel.is_absolute() or ".." in rel.parts:
        return None
    for root in roots:
        if not root.is_dir():
            continue
        candidate = (root / rel).resolve()
        try:
            candidate.relative_to(root.resolve())
        except ValueError:
            continue
        if candidate.is_file():
            return candidate
    return None


def _mount_static_assets(app: FastAPI) -> None:
    # Serve static assets (logos, avatars). ``storage/logos`` in the project
    # root overlays the engine package defaults.
    abi_logos_path = Path(__file__).parent.parent / "public" / "logos"
    project_logos_path = Path.cwd() / "storage" / "logos"

    @app.get("/logos/{path:path}")
    async def serve_logo(path: str) -> FileResponse:
        found = _first_existing_file(path, project_logos_path, abi_logos_path)
        if found is None:
            raise HTTPException(status_code=404, detail="Logo not found")
        return FileResponse(found)

    avatars_path = Path(__file__).parent.parent / "public" / "avatars"
    if avatars_path.exists():
        app.mount("/avatars", StaticFiles(directory=str(avatars_path)), name="avatars")

    # Serve organization logos
    org_logos_path = Path(__file__).parent.parent / "public" / "organizations"
    if org_logos_path.exists():
        app.mount(
            "/organizations", StaticFiles(directory=str(org_logos_path)), name="organizations"
        )

    # Serve uploaded workspace logos
    uploads_path = Path(__file__).parent.parent / "uploads"
    uploads_path.mkdir(parents=True, exist_ok=True)
    app.mount("/uploads", StaticFiles(directory=str(uploads_path)), name="uploads")


def create_app(app: FastAPI | None = None):
    """Create or patch a FastAPI app with NEXUS configuration."""
    if app is None:
        app = FastAPI(
            title="NEXUS API",
            description="The coordination platform API by naas.ai, powered by ABI",
            version="0.0.1",
            docs_url="/docs" if settings.debug or settings.environment == "development" else None,
            redoc_url="/redoc" if settings.debug or settings.environment == "development" else None,
            lifespan=lifespan,
        )
        attach_startup_handlers = False
    else:
        attach_startup_handlers = True

    existing_asgi = getattr(app.state, "_nexus_asgi_app", None)
    if existing_asgi is not None:
        return existing_asgi

    if not getattr(app.state, "_nexus_api_patched", False):
        if attach_startup_handlers:
            _register_startup_handlers(app)
        register_service_exception_handlers(app)
        _configure_middleware(app)
        _register_routes(app)
        _mount_static_assets(app)
        from naas_abi.apps.nexus.apps.api.app.services.apps.app_html_access import (
            register_nexus_app_html_jwt_auth,
        )

        register_nexus_app_html_jwt_auth()
        app.state._nexus_api_patched = True

    # Wrap app with WebSocket support (must be LAST, after all middleware)
    from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary import (
        ontology__primary_adapter__socket as ontology_socket,
    )
    from naas_abi.apps.nexus.apps.api.app.services.websocket import runtime as websocket_runtime

    ontology_socket.register(websocket_runtime.sio)
    asgi_app = init_websocket(app)
    app.state._nexus_asgi_app = asgi_app
    return asgi_app


app = create_app()


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=9879, reload_dirs=["src", "libs"], reload=True)  # nosec B104 - dev entrypoint only (__main__), not reachable in production
