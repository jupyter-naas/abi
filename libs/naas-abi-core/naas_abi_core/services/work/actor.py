"""Who did something by hand, as the domains that record it keep it: the ABI principal id, and the name the principal
had then. Shared by the board (notes, moves, archives, edits), the landings of runs and the answers of coordinators.

None of them knows IAM: a primary adapter turns the caller of its `CallContext` into an `Actor`.
"""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Actor:
    # The ABI principal id, as `call_subject()` gives it (IAM's `usr_<ulid>`, `sa_<…>`): what a task's `owner_id`
    # and a coordinator's person hold. It has no `:`, `/` or `#` (`coordinators.domain.models.valid_person`).
    id: str
    # Their name then: a client shows their name now while the principal exists, and this one once it is gone.
    name: str


def actor_json(actor: "Actor | None") -> dict[str, Any] | None:
    return {"id": actor.id, "name": actor.name} if actor is not None else None


def actor_of(principal_id: str | None, name: str | None) -> "Actor | None":
    """The actor two stored fields hold; None for a document written by no one."""
    return Actor(principal_id, name or "") if principal_id is not None else None
