"""Finding a secret's value in what is written: the matching and the refusal shared by the board's guard on
agents' writes and the coordinators' guard on theirs, so both find the same values and say it the same way. A refusal
names the secrets, never a value."""

import re
from collections.abc import Iterable, Sequence
from typing import Protocol

MIN_VALUE = 8  # shorter values would blank out ordinary output when masked; surrounding spaces don't count
PEM_ARMOR = re.compile(r"-----(BEGIN|END) [^-\n]*-----")


class Masked(Protocol):
    """A secret as a guard sees it: its name, and the strings that count as its value (`masking_strings`)."""

    @property
    def name(self) -> str: ...

    @property
    def masks(self) -> Sequence[str]: ...


def held(texts: Iterable[str], secrets: Iterable[Masked]) -> list[str]:
    """The names of the secrets whose value, or a line of a multi-line value that counts as one, is in any of `texts`:
    each once, in the order the secrets are given."""
    texts = list(texts)
    found: list[str] = []
    for secret in secrets:
        if secret.name not in found and any(
            mask and mask in text for mask in secret.masks for text in texts
        ):
            found.append(secret.name)
    return found


def listed(names: Sequence[str]) -> str:
    """ "A", "A and B", "A, B and C"."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def refusal(what: str, names: Sequence[str]) -> str:
    """Why a write is refused: `what` it is (a note, a reply, a command) holds the values of `names`."""
    if len(names) == 1:
        return f"That {what} holds the value of {names[0]}: refer to it by name."
    return f"That {what} holds the values of {listed(names)}: refer to them by name."


def masking_strings(value: str) -> tuple[str, ...]:
    """The strings that count as this value, for masking a command's output and for both guards: the value itself, and
    each of its lines of `MIN_VALUE` characters or more without surrounding spaces (a PEM key's lines), but for PEM armor
    (`-----BEGIN …-----`, `-----END …-----`), which every key of its kind shares. Longest first, so the whole value is
    masked before its lines; each once. The secret service's scan has a copy of this rule (`secret/masking.py`):
    change both together."""
    lines = (line.strip() for line in value.split("\n"))
    kept = (
        line
        for line in lines
        if len(line) >= MIN_VALUE and not PEM_ARMOR.fullmatch(line)
    )
    found = dict.fromkeys([value, *kept])
    return tuple(sorted(found, key=len, reverse=True))
