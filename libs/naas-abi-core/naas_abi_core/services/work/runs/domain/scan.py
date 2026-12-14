"""The secret scan of what a branch adds on the forge: the added lines of each file go to `SecretScan`, which names the
secrets of the project's agents whose value they hold. No value is read here, and a finding names the secret and the
file, never the value."""

from collections.abc import Sequence

from naas_abi_core.services.work.runs.domain.models import SecretFound
from naas_abi_core.services.work.runs.domain.moves import listed
from naas_abi_core.services.work.runs.ports import SecretScan

SHORT = 12  # the commit ids a found secret names


def added_lines(patch: str) -> str:
    """The lines a unified diff adds, without their `+`: what the branch brings to the file. Header lines (`+++ b/x`)
    before the first hunk (`@@`) are not lines of the file."""
    lines = patch.splitlines()
    hunks = any(line.startswith("@@") for line in lines)
    added: list[str] = []
    in_hunk = not hunks
    for line in lines:
        if line.startswith("@@"):
            in_hunk = True
        elif in_hunk and line.startswith("+"):
            added.append(line[1:])
    return "\n".join(added)


async def secrets_in_files(
    scan: SecretScan,
    project_id: int,
    files: Sequence[tuple[str, str]],
    commit: str,
) -> tuple[SecretFound, ...]:
    """Each secret whose value is in what a file brings (`files`: path and text), once per file, in the order of the
    files: one scan of every file first, then one per file only when that one found a value, to name the files."""
    texts = [text for _, text in files if text]
    if not texts:
        return ()
    held = set(await scan.held(project_id, texts))
    if not held:
        return ()
    found: dict[SecretFound, None] = {}
    for path, text in files:
        if not text:
            continue
        for name in await scan.held(project_id, [text]):
            if name in held:
                found[SecretFound(name, commit[:SHORT], path)] = None
    return tuple(found)


def unscannable(names: Sequence[str]) -> str:
    """Why a branch can't be checked for some of the project's secrets, and what to do: by name, never a value."""
    them = "them" if len(names) > 1 else "it"
    return (
        f"The secret service couldn't scan the branch for {listed(list(names))}: check that {them} exist and that "
        f"you may use {them}, then Retry. Nothing lands unchecked."
    )
