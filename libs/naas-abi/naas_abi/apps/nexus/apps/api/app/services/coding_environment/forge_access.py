"""Forge access that follows IAM, as people's memberships and roles change.

A forge token reaches every repository its user is a collaborator of, so a
collaboration must end when IAM no longer lets the user write the repository:

* every mint of a token drops the collaborations IAM no longer allows
  (``SourceControlService.mint_git_token``), and tokens are short-lived;
* after each membership or role change Nexus makes (``Memberships`` runs its
  ``principal_followers``), ``follow`` drops them at once for that person, and
  every git token of theirs when one is dropped
  (``SourceControlService.reconcile_forge_user``).

* when an account is deactivated or deleted (``ACCESS_ENDED_FOLLOWERS`` of the
  accounts service), ``end_access`` ends every collaboration and token of theirs;
* ``sweep_forever`` (started with the API) revokes the expired tokens of every
  forge user each hour: Forgejo's tokens do not expire on their own.

``follow`` acts as ``api`` for the person: IAM answers for them. A failure is
logged and never fails the membership or account change; the next mint drops
what is left, and the sweep ends expired tokens.
"""

from __future__ import annotations

import asyncio
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.accounts.service import ACCESS_ENDED_FOLLOWERS
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
    user,
)


def acting_for(principal_id: str) -> CallContext:
    """``api`` on behalf of the person, with no container and no narrowing."""
    return CallContext(principal=service_account("api"), on_behalf_of=user(principal_id))


def _engine_source_control() -> Any | None:
    try:
        from naas_abi import ABIModule  # noqa: PLC0415

        return ABIModule.get_instance().engine.services.source_control
    except Exception:  # noqa: BLE001 - no engine, or no source control: nothing to follow
        return None


def follow(principal_id: str, *, source_control: Any | None = None) -> list[str]:
    """Drop the forge access IAM no longer gives ``principal_id``; the
    repositories dropped."""
    service = source_control if source_control is not None else _engine_source_control()
    if service is None:
        return []
    with use_call_context(acting_for(principal_id)):
        dropped = service.reconcile_forge_user()
    if dropped:
        logger.info(
            f"Forge access of {principal_id} ended on {', '.join(dropped)}: "
            "its collaborations and git tokens were removed"
        )
    return dropped


def follow_after_change(principal_id: str) -> None:
    """``follow``, after a membership change: best effort."""
    try:
        follow(principal_id)
    except Exception:  # noqa: BLE001 - the membership change stands
        logger.exception(f"The forge access of {principal_id} could not follow IAM")


def end_access(principal_id: str, *, source_control: Any | None = None) -> list[str]:
    """End every forge access of ``principal_id`` (a deactivated or deleted
    account), as ``api``: each collaboration and each git token, whatever IAM
    would answer for them now."""
    service = source_control if source_control is not None else _engine_source_control()
    if service is None:
        return []
    try:
        with as_service_account("api"):
            dropped = service.end_forge_access(principal_id=principal_id)
    except NotImplementedError:
        # A source control that is not this engine's (over NATS): its owner
        # holds the forge, and ends its access there.
        logger.warning(
            f"Forge access of {principal_id} was not ended here: the source control "
            "is another engine's (over NATS), whose forge keeps it"
        )
        return []
    logger.info(f"Forge access of {principal_id} ended: account deactivated or deleted")
    return dropped


def end_after_access_ends(principal_id: str) -> None:
    """``end_access``, after an account is deactivated or deleted: best effort."""
    try:
        end_access(principal_id)
    except Exception:  # noqa: BLE001 - the account change stands
        logger.exception(f"The forge access of {principal_id} could not be ended")


# How often the expired git tokens of every forge user are revoked.
SWEEP_SECONDS = 3600


def sweep(*, source_control: Any | None = None) -> int:
    """Revoke the expired git tokens of every forge user, as ``api``: a token
    ends with its life even when its user never mints again."""
    service = source_control if source_control is not None else _engine_source_control()
    if service is None:
        return 0
    with as_service_account("api"):
        return int(service.sweep_git_tokens())


async def sweep_forever() -> None:
    """``sweep`` every ``SWEEP_SECONDS``, for as long as the API runs."""
    while True:
        try:
            swept = await asyncio.to_thread(sweep)
            if swept:
                logger.info(f"{swept} expired git token(s) revoked")
        except NotImplementedError:
            return  # a source control that is not this engine's: its owner sweeps
        except Exception:  # noqa: BLE001 - tried again at the next tick
            logger.exception("The expired git tokens could not be revoked")
        await asyncio.sleep(SWEEP_SECONDS)


if follow_after_change not in MEMBERSHIPS.principal_followers:
    MEMBERSHIPS.principal_followers.append(follow_after_change)
if end_after_access_ends not in ACCESS_ENDED_FOLLOWERS:
    ACCESS_ENDED_FOLLOWERS.append(end_after_access_ends)
