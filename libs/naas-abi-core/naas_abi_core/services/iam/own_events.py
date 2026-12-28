"""The events IAM publishes of its own changes (S6 of #1862, #1868).

The administration changes an administrator makes through Nexus are recorded by
Nexus, synchronously (``IAMChangeEventOntology``, S4). IAM records the changes
it makes for others itself, once they are made: a user created on first
sign-in, its profile refreshed, or linked to one more identity
(``iam:PrincipalChange``, operations ``create_user``, ``update_user``,
``link_user``), a principal's tokens revoked (``iam:TokenRevocation``), a
module's manifest submitted (``iam:ManifestSubmitted``), and a work agent's
account made, changed or deleted for the work service
(``iam:ServiceAccountChange``, operations ``create_agent_account``,
``set_agent_account_reach``, ``suspend_agent_account``,
``delete_agent_account``).

Best effort, as every kernel service's events: IAM is the source of truth, and
the event log may be down or not loaded yet (IAM loads first). The events go to
the emitter the engine gives IAM, else to the process's event service
(``engine.context``), else nowhere. ``emit`` stamps the call's actor and trace
and appends as the engine.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from naas_abi_core import logger

# The service an IAM change is about, on a PrincipalChange (``abi:targetService``).
TARGET_SERVICE = "iam"
SUCCEEDED = "succeeded"


class EventEmitter(Protocol):
    """What IAM needs of the event service: ``EventService.emit``."""

    def emit(self, event: Any) -> Any: ...


def _process_events() -> EventEmitter | None:
    from naas_abi_core.engine.context import get_default_event_service

    return get_default_event_service()


def emit(events: EventEmitter | None, build: Callable[[], Any]) -> None:
    """Publish the event ``build`` makes, through ``events`` or the process's
    event service; never raises. Nothing is built when there is nowhere to send."""
    sink = events if events is not None else _process_events()
    if sink is None:
        return
    try:
        sink.emit(build())
    except Exception as exc:  # noqa: BLE001 - IAM is the source of truth
        logger.warning(f"IAMService: failed to publish event: {exc}")


def principal_change(
    operation: str, principal_id: str, *, detail: str | None = None
) -> Any:
    """A user created, refreshed or linked, as IAM made it."""
    from naas_abi_core.services.iam.ontologies.modules.IAMChangeEventOntology import (
        PrincipalChange,
    )

    return PrincipalChange(
        label=f"{operation} {SUCCEEDED}",
        operation=operation,
        phase=SUCCEEDED,
        target_service=TARGET_SERVICE,
        resource_id=principal_id,
        detail=detail,
    )


def service_account_change(
    operation: str, account_id: str, *, detail: str | None = None
) -> Any:
    """A work agent's account made, changed or deleted, as IAM made it: its id
    and name, never a key or a policy."""
    from naas_abi_core.services.iam.ontologies.modules.IAMChangeEventOntology import (
        ServiceAccountChange,
    )

    return ServiceAccountChange(
        label=f"{operation} {SUCCEEDED}",
        operation=operation,
        phase=SUCCEEDED,
        target_service=TARGET_SERVICE,
        resource_id=account_id,
        detail=detail,
    )


def token_revocation(
    principal_id: str, *, include_keys: bool, keys_revoked: int
) -> Any:
    from naas_abi_core.services.iam.ontologies.modules.IAMEventOntology import (
        TokenRevocation,
    )

    return TokenRevocation(
        principal_id=principal_id,
        include_keys=include_keys,
        keys_revoked=keys_revoked,
    )


def manifest_submitted(
    principal_id: str, module_id: str, project: str, sha256: str, status: str
) -> Any:
    from naas_abi_core.services.iam.ontologies.modules.IAMEventOntology import (
        ManifestSubmitted,
    )

    return ManifestSubmitted(
        principal_id=principal_id,
        module_id=module_id,
        project=project,
        manifest_sha256=sha256,
        manifest_status=status,
    )
