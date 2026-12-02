"""The leak guard on what a coordinator writes, as the board's is on task agents': a reply, a message, an answer sent
to an agent's open request, a note, a task or a reason holding the value of a secret its scope may use is refused,
naming the secret and never echoing the value, and nothing is written. It is a second line of defence: a coordinator
never sees a value, as `secret.run` hands values to one command, its output masked.

A project's coordinator's writes are checked against what its project's agents get, a workspace's against what each of
its workspace's projects gets and the workspace's own, and the organisation coordinator's, which uses none, against
every secret of its organisation."""

from collections.abc import Iterable
from typing import Any

from naas_abi_core.services.work.board.domain import leaks
from naas_abi_core.services.work.coordinators.domain.models import (
    InvalidRequest,
    Kind,
    Place,
)
from naas_abi_core.services.work.coordinators.domain.secret_models import SecretsScope
from naas_abi_core.services.work.coordinators.secret_ports import CoordinatorSecrets

# Each `coordinator.*` operation that writes, and how a refusal names what it would have written.
WRITES = {
    "answer": "answer",  # sent to a task agent's open request, and logged in the chat
    "reply": "reply",
    "send": "message",
    "tell": "message",
    "note": "note",
    "new": "task",
    "add-subtask": "subtask",
    "escalate": "reason",
    "ask": "request",
    "file": "reason",
    "fold": "reason",
    "subtask": "reason",
    "drop": "reason",
    "wrap-up": "summary",  # a thread's summary, shown in its coordinator's main chat
    "thread-open": "thread",  # its title and opening, from a coordinator's main chat
    "master-ask": "request",  # its diagnosis, for the owner
    "master-send": "message",  # sent to its Master
}
# Operations that write nothing a value could hide in, so the guard leaves them alone: `after`, `follow` and `unfollow`
# carry task numbers alone; `threads`, `thread`, status, show, log, chat, session, proposals and `master-status` read;
# remind, restart, resume, move, retry-landing and reopen-pr act on a task with an agent's or a column's name at most.
NOT_WRITES = frozenset(
    {
        "after",
        "follow",
        "unfollow",
        "threads",
        "thread",
        "status",
        "show",
        "log",
        "chat",
        "session",
        "proposals",
        "master-status",
        "remind",
        "restart",
        "resume",
        "move",
        "retry-landing",
        "reopen-pr",
    }
)


def project_label(place: Place, project_name: str) -> str:
    return f"{place.workspace}/{project_name}"


def guarded_scopes(place: Place) -> list[SecretsScope] | None:
    """Whose secrets a coordinator's writes are checked against: None, every secret, for the organisation
    coordinator's."""
    if place.key.kind is Kind.ORGANISATION or place.workspace_id is None:
        return None
    scopes = [
        SecretsScope(place.workspace_id, p.id, project_label(place, p.name))
        for p in place.projects
    ]
    if place.key.kind is Kind.WORKSPACE:
        scopes.append(SecretsScope(place.workspace_id, None, place.workspace))
    return scopes


def texts(value: Any) -> Iterable[str]:
    """Every string in a request's arguments, however deep."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from texts(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from texts(item)


def what_is_written(op: str) -> str | None:
    """How a refusal names what the operation writes, or None for one that writes nothing."""
    return WRITES.get(op)


def written(args: dict[str, Any]) -> list[str]:
    """What a write puts somewhere, to check: every string of its arguments."""
    return list(texts(args))


class SecretGuard:
    def __init__(self, secrets: CoordinatorSecrets) -> None:
        self._secrets = secrets

    async def check(self, place: Place, what: str, written: Any) -> None:
        """Refuses `written` (a request's arguments, strings, or a string) when it holds a value of the coordinator's
        scope, as the board's guard refuses an agent's (`board.domain.leaks`). The secrets are read once, and only when
        there is text to check."""
        strings = [text for text in texts(written) if text]
        if not strings:
            return
        if names := leaks.held(
            strings, await self._secrets.masks(guarded_scopes(place))
        ):
            raise InvalidRequest(leaks.refusal(what, names))
