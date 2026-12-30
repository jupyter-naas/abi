"""The git name and email of a session's owner: the author and the committer of
the commits that their agent makes.

IAM's record of the person gives them, read at each start of the agent. An email in
the display name is taken out (``iam.person_name``). With no name left, the part of
the email before the "@" is the name. With no email there is
no identity (``NoGitIdentityError``): the start fails and says why.

**A read that fails decides nothing.** ``read_git_identity`` tries it again, and
in the end raises ``GitIdentityNotReadError``: what needed it does not run. An
agent (or a git command of a Master) never starts with no name because of it,
nor with another person's.

A launch gets them as git's own variables (``GitIdentity.environment``), which
win over every git configuration file, so an agent that changes ``user.name``
changes nothing. The email of the person is visible to everyone who can read
the commits.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentSessionError,
    ServiceNotRunningError,
)
from naas_abi_core.services.iam.person_name import without_emails

# The seconds between the tries of a read that failed.
READ_WAITS: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0, 8.0, 15.0)
MAX_NAME = 200

NO_EMAIL = (
    "The commits of your agent carry your name and your email, and your account "
    "has no email: ask an administrator to add it"
)
NOT_READ = (
    "Your name and your email, which the commits of your agent carry, could not "
    "be read. Nothing was started: try again"
)

# Line breaks and other control characters, half characters (no UTF-8), and the
# characters git removes from a name or an email (they delimit the email in a
# commit).
_NOT_IN_IDENTITY = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff<>]+")
# What git strips from both ends of a name: one made only of these is empty for
# git, which then refuses the commit.
_STRIPPED_BY_GIT = " .,:;\"\\'"


class NoGitIdentityError(AgentSessionError):
    """The person has no email in IAM: no commit can name them."""

    code = "NO_GIT_IDENTITY"
    status = 422


class GitIdentityNotReadError(ServiceNotRunningError):
    """IAM did not give the person's name and email. Nobody said no: the same
    call may work later."""

    code = "GIT_IDENTITY_NOT_READ"


@dataclass(frozen=True)
class GitIdentity:
    """A person, as the author and the committer of a commit."""

    name: str
    email: str

    def environment(self) -> dict[str, str]:
        return {
            "GIT_AUTHOR_NAME": self.name,
            "GIT_AUTHOR_EMAIL": self.email,
            "GIT_COMMITTER_NAME": self.name,
            "GIT_COMMITTER_EMAIL": self.email,
        }


# ``person`` (the owner of a session) -> their identity. None: nobody to name
# (no IAM, or an owner that is a service account).
GitIdentityReader = Callable[[str], GitIdentity | None]


def git_identity(display_name: str | None, email: str | None) -> GitIdentity:
    """The identity of a person with this name and this email in IAM."""
    address = _clean(email).replace(" ", "")
    local = address.split("@", 1)[0]
    if not local.strip(_STRIPPED_BY_GIT):
        raise NoGitIdentityError(NO_EMAIL)
    name = _clean(without_emails(display_name))[:MAX_NAME].strip()
    return GitIdentity(name if name.strip(_STRIPPED_BY_GIT) else local, address)


def _clean(text: str | None) -> str:
    return " ".join(_NOT_IN_IDENTITY.sub(" ", text or "").split())


def identity_in_iam(iam: Any, person: str) -> GitIdentity | None:
    """``person``'s identity from IAM, read as ``engine``: by their principal
    id, or, for a user of the old Nexus login, by their Nexus id. None without
    IAM (single-user development), and for an owner that is not a user."""
    if iam is None:
        return None
    with as_service_account("engine"):
        record = iam.resolve_user(person) or iam.get_principal(person)
    if record.kind != "user":
        return None
    return git_identity(record.display_name, record.email)


async def read_git_identity(
    read: GitIdentityReader,
    person: str,
    waits: Sequence[float] = READ_WAITS,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> GitIdentity | None:
    """``read(person)`` in a worker thread, tried again after each of ``waits``
    when it fails, then ``GitIdentityNotReadError``. A person with no email is
    an answer, not a failure: ``NoGitIdentityError`` at once."""
    for wait in (*waits, None):
        try:
            return await asyncio.to_thread(read, person)
        except NoGitIdentityError:
            raise
        except Exception as exc:  # noqa: BLE001 - tried again, then refused
            # Its type only: the record holds a person's name and email.
            logger.warning(
                f"agent_session: the git name of {person} was not read "
                f"({type(exc).__name__})"
            )
        if wait is not None:
            await sleep(wait)
    raise GitIdentityNotReadError(NOT_READ)
