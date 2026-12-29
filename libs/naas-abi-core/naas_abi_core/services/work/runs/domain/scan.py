"""The secret scan of what a branch adds on the forge: the added lines of each file go to `SecretScan`, which names the
secrets of the project's agents whose value they hold. No value is read here, and a finding names the secret and the
file, never the value."""

from collections.abc import Callable, Mapping, Sequence

from naas_abi_core.services.work.runs.domain.models import SecretFound, Unopened
from naas_abi_core.services.work.runs.domain.moves import listed
from naas_abi_core.services.work.runs.ports import SecretScan

SHORT = 12  # the commit ids a found secret names


def added_lines(patch: str) -> str | None:
    """The lines a unified diff adds, without their `+`: what the branch brings to the file. Header lines (`+++ b/x`)
    before the first hunk (`@@`) are not lines of the file. None for a patch with no hunk (git's "Binary files …
    differ", or a forge's note in place of a diff): it says nothing of what the file holds, so the file is read
    whole. Lines end at `\n` only, as in a diff: a bare `\r`, a form feed or U+2028 inside a line is part of it, so
    the scan sees the whole line (a value split there would not be found)."""
    lines = patch.split("\n")
    if not any(line.startswith("@@") for line in lines):
        return None
    added: list[str] = []
    in_hunk = False
    for line in lines:
        if line.startswith("@@"):
            in_hunk = True
        elif in_hunk and line.startswith("+"):
            added.append(line[1:])
    return "\n".join(added)


def too_many_files(branch: str) -> str:
    """Why a branch whose file list the forge cut is not scanned, nor opened, nor landed."""
    return (
        f"The forge listed only part of the files {branch} changes, so the secret scan can't see each of them: "
        "nothing opens and nothing lands unchecked. Split the work into smaller branches, then Retry."
    )


def unreadable_file(path: str) -> str:
    """Why a file the forge gives with no content stops the scan, nor opens, nor lands."""
    return (
        f"The forge gave `{path}` with no content the secret scan can read (no text and no bytes), so nothing opens "
        "and nothing lands unchecked. Retry; if it stays so, ask an admin to check the file on the forge."
    )


async def secrets_in_files(
    scan: SecretScan,
    project_id: int,
    files: Sequence[tuple[str, str]],
    commit: str,
    branch: str | None = None,
) -> tuple[SecretFound, ...]:
    """Each secret whose value is in what a file brings (`files`: path and text), once per file, in the order of the
    files: one scan of every file first, then one per file only when that one found a value, to name the files.
    `branch`: the branch the files come from (`SecretScan.held`)."""
    texts = [text for _, text in files if text]
    if not texts:
        return ()
    held = set(await scan.held(project_id, texts, branch))
    if not held:
        return ()
    found: dict[SecretFound, None] = {}
    for path, text in files:
        if not text:
            continue
        for name in await scan.held(project_id, [text], branch):
            if name in held:
                found[SecretFound(name, commit[:SHORT], path)] = None
    return tuple(found)


def unscannable(reasons: Mapping[str, Unopened]) -> str:
    """Why a branch can't be checked for some of the project's secrets, and who can go on: one text for each reason
    (`SecretsUnopened.reasons`), each secret by name, never a value."""
    texts = []
    for why, text in _UNSCANNABLE.items():
        names = [name for name, reason in reasons.items() if reason is why]
        if names:
            texts.append(text(listed(names), len(names) > 1))
    return " ".join((*texts, "Nothing lands unchecked."))


def _refused(names: str, many: bool) -> str:
    them, exist = ("them", "they exist") if many else ("it", "it exists")
    return (
        f"The secret service couldn't scan the branch for {names}: an admin of {'these secrets' if many else 'this secret'} "
        f"checks that {exist} and that the work service may scan {them}, then Retry."
    )


def _not_yours(names: str, many: bool) -> str:
    them = "them" if many else "it"
    return (
        f"It is not known whether an agent that worked on the branch got {names}, and the person who moved the task "
        f"can't use {them}: a person who may use {them} and may land the task (a platform admin, for example) can Retry."
    )


def _not_read(names: str, many: bool) -> str:
    profile = "these profiles" if many else "this profile"
    return (
        f"The scan couldn't read {names}, so it is not known what to scan the branch for: a person who may read "
        f"{profile} and may land the task can Retry."
    )


_UNSCANNABLE: dict[Unopened, Callable[[str, bool], str]] = {
    Unopened.REFUSED: _refused,
    Unopened.NOT_YOURS: _not_yours,
    Unopened.NOT_READ: _not_read,
}
