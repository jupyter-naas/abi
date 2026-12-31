"""Bring the access levels IAM holds up to the parts of a workspace, at every start.

A level (a cap in "<W> access" or "<O> access", a grant in another policy) named its
service's resources in the workspace alone (``${scope}/agent_session:*``), not those in a
part of it (``${scope}/work:project/*/agent_session:*``: the agent sessions of the runs of a
project). So a workspace capped at ``read`` still let its people start those. The levels
written since name both (``access_levels.statements``).

``upgrade_levels`` adds the missing names, in place, to each policy that holds a level
written before. The levels, and every other statement, are kept; a policy that is up to date
is not written. Idempotent.
"""

from __future__ import annotations

import logging
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam.access_levels import with_parts
from naas_abi_core.services.iam.IAMPorts import RevisionConflictError

_log = logging.getLogger(__name__)

_ATTEMPTS = 3


def _upgrade(iam: Any, policy: Any) -> bool:
    """Write ``policy``'s levels up to date; whether they were not. One changed meanwhile
    (a save, another process that starts) is read again."""
    for attempt in range(1, _ATTEMPTS + 1):
        document = with_parts(policy.document)
        if document is None:
            return False
        try:
            iam.update_policy(policy.id, expected_revision=policy.revision, document=document)
            return True
        except RevisionConflictError:
            if attempt == _ATTEMPTS:
                raise
            policy = iam.get_policy(policy.id)
    return False


def upgrade_levels(iam: Any) -> int:
    """Upgrade every policy that holds a level written before; how many were. As the
    caller's account (``api`` at start). One that fails is logged and left for the next
    start."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.levels import _pages

    done = 0
    for policy in _pages(iam.list_policies):
        try:
            done += _upgrade(iam, policy)
        except Exception:  # noqa: BLE001 - the next start tries again
            _log.exception(
                f"The access levels of {policy.id} ({policy.name}) could not be upgraded: "
                "until the next start they do not hold in the projects of the workspace"
            )
    if done:
        from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

        AUTHZ.forget_offers()
    return done
