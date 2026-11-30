"""The Coder and forge account of a Nexus user.

Named after the user's stable id, never after a name the user chooses: a
display name (or an email's local part) anyone can pick could be taken first
by someone else, whose account it then is, and the user would be refused
(``AccessDeniedError``) wherever the account is needed. The name is the same
for Coder and the forge, and the Coder one names the workspace container
(``coder-<account>-<environment>``), where Nexus reaches its sidecar.

Accounts made before under a display name follow their principal to the new
name: the forge renames the account bound to the principal, Coder the one with
the principal's email (``CoderAdapter.ensure_user``).
"""

from __future__ import annotations

import hashlib


def account_username(user_id: str) -> str:
    """``u-`` and 16 hexadecimal digits of the user id's SHA-256: a valid Coder
    (``[a-z0-9]+(-[a-z0-9]+)*``, 32 at most) and Forgejo username."""
    return "u-" + hashlib.sha256(f"nexus-user:{user_id}".encode()).hexdigest()[:16]
