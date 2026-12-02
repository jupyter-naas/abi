"""The board guard: an agent's description, note or plan must not hold a secret's value, and neither may a file it
attaches. Agents refer to secrets by name (`work secret run`); a value pasted on the board would reach every
reader, the snapshot and the archive."""

from collections.abc import Iterable, Sequence

from naas_abi_core.services.work.board.domain import leaks
from naas_abi_core.services.work.board.domain.models import InvalidTask, SecretMasks


def held(text: str, secrets: Iterable[SecretMasks]) -> list[str]:
    """The names of the secrets whose value, or a line of a multi-line value that counts as one, is in `text`."""
    return leaks.held([text], secrets)


def check_no_secret(what: str, text: str, secrets: Iterable[SecretMasks]) -> None:
    """Refuses `text` (`what` it is: a note, a description, a plan) when it holds a secret's value, naming the secret and
    never echoing the value: the coordinators' guard says it the same way (`secrets.domain.leaks`)."""
    if names := held(text, secrets):
        raise InvalidTask(leaks.refusal(what, names))


class ByteScan:
    """Looks for secrets' values, as UTF-8, in a file's bytes as they come, a piece at a time: a value split between two
    pieces is found too. The file is never held whole."""

    def __init__(self, secrets: Iterable[SecretMasks]) -> None:
        self._secrets = [
            (secret.name, [mask.encode() for mask in secret.masks if mask])
            for secret in secrets
        ]
        # The end of the bytes seen so far that a value may start in: one byte short of the longest value.
        self._keep = (
            max((len(mask) for _, masks in self._secrets for mask in masks), default=1)
            - 1
        )
        self._tail = b""
        self._held: set[str] = set()

    def feed(self, piece: bytes) -> None:
        window = self._tail + piece
        for name, masks in self._secrets:
            if name not in self._held and any(mask in window for mask in masks):
                self._held.add(name)
        self._tail = window[-self._keep :] if self._keep else b""

    @property
    def held(self) -> list[str]:
        """The names of the secrets whose value was in the bytes, in the order they were given."""
        return [name for name, _ in self._secrets if name in self._held]


def check_file_no_secret(name: str, held: Sequence[str]) -> None:
    """Refuses a file an agent attaches whose bytes held the values of the secrets `held`, naming the file and the
    secrets and never echoing a value."""
    if not held:
        return
    value, them = ("the value", "it") if len(held) == 1 else ("the values", "them")
    raise InvalidTask(
        f"{name} holds {value} of {leaks.listed(held)}: nothing was attached. Take {them} out of the file, and refer to the "
        "secret by name."
    )
