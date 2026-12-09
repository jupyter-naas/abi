"""Who an activity log actor is (#1873, from the System app's data browser).

An actor is the principal id of the call that recorded it: a Nexus user id (``user-…``), an IAM
user id (``usr_…``) or a service account's name. Logs written before IAM name users
``user:<id>`` and anonymous requests ``anonymous``; both still read.
"""

from __future__ import annotations

import re

USER_PREFIX = "user:"  # actors recorded before IAM: user:<Nexus user id>
# A user's principal id: a Nexus user id (``user-…``, or the uuid4 of a user who
# signed up, was invited or signed in by link), or an IAM user id.
_USER_ID = re.compile(
    r"^(user-[0-9A-Za-z_-]+|usr_[0-9a-z]{26}"
    r"|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$"
)


def actor_user_id(actor: str) -> str | None:
    """The user an actor names, or None for a service account or anonymous."""
    if actor.startswith(USER_PREFIX):
        return actor[len(USER_PREFIX) :] or None
    return actor if _USER_ID.match(actor) else None


def actor_kind(actor: str) -> str:
    if actor == "anonymous":
        return "anonymous"
    if actor_user_id(actor) is not None:
        return "user"
    head, sep, _ = actor.partition(":")
    if sep:
        return head or "other"
    return "service"


__all__ = ["USER_PREFIX", "actor_kind", "actor_user_id"]
