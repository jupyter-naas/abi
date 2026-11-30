"""Forge access that follows IAM, as people's memberships and roles change.

A forge token reaches every repository its user is a collaborator of, so a
collaboration must end when IAM no longer lets the user write the repository:

* every mint of a token drops the collaborations IAM no longer allows
  (``SourceControlService.mint_git_token``), and tokens are short-lived;
* after each membership or role change Nexus makes (``Memberships`` runs its
  ``principal_followers``), ``follow`` drops them at once for that person, and
  every git token of theirs when one is dropped
  (``SourceControlService.reconcile_forge_user``).

``follow`` acts as ``api`` for the person: IAM answers for them. A failure is
logged and never fails the membership change; the next mint drops what is
left, and the tokens end on their own.
"""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    CallContext,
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


if follow_after_change not in MEMBERSHIPS.principal_followers:
    MEMBERSHIPS.principal_followers.append(follow_after_change)
