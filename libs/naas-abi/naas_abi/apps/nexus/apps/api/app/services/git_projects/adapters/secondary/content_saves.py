"""Conditional saves of a one-file project (a Sheets workbook, a document).

Documents and Sheets keep their own git code: one branch per project, one content
file (``workbook.html``, ``document.html``) and its ``project.json``. These
functions are the only way they, and their agents' tools, write to it:

* a read returns the content **and its revision**, the branch's commit it was read at;
* a save names the revision it starts from (``base``) and lands only while the
  content is still what it was there, else ``ProjectConflictError``: nothing is
  committed. The content and ``project.json`` go in one commit;
* a commit that left the content alone (a rename, an archive) is no conflict: the
  save lands on top of it and keeps what it wrote;
* a settings write (``update_meta``) is made on the head it read, so it can restore
  neither older content nor older settings.

Every commit is source control's compare-and-swap (``expected_head``), so this holds
across API replicas and agents. ``source_control`` is called as the caller has it:
authorization stays where the feature does it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import (
    ProjectConflictError,
)
from naas_abi_core.services.source_control.names import commit_ok
from naas_abi_core.services.source_control.SourceControlPorts import (
    BranchNotFoundError,
    Commit,
    FileWrite,
    HeadMovedError,
    RepoNotFoundError,
    ValidationError,
)

# A lost race on settings alone is tried again on the new head; each loss means
# another writer landed, so a few attempts are plenty.
_ATTEMPTS = 5

Meta = dict[str, Any]


@dataclass(frozen=True)
class ContentFile:
    """Where one project's content and settings are."""

    repo_id: str
    branch: str
    path: str
    meta_path: str


@dataclass(frozen=True)
class SavedContent:
    text: str
    revision: str


def branch_head(source_control: Any, file: ContentFile) -> str:
    for branch in source_control.list_branches(repo_id=file.repo_id):
        if branch.name == file.branch:
            return branch.commit_sha
    raise BranchNotFoundError(f"{file.repo_id}@{file.branch}")


def read_content(
    source_control: Any, file: ContentFile, *, base: str | None = None
) -> SavedContent:
    """The content on the branch and the revision to save it on.

    With ``base``, the revision the caller acts on, ``ProjectConflictError`` when the
    content changed since.
    """
    revision = branch_head(source_control, file)
    found = source_control.get_file(repo_id=file.repo_id, path=file.path, ref=revision)
    if found.is_binary or found.text is None:
        raise ValidationError(f"{file.path} is not UTF-8 text")
    if base and base != revision and read_content_at(source_control, file, base) != found.text:
        raise ProjectConflictError(base, revision)
    return SavedContent(found.text, revision)


def _text_at(source_control: Any, file: ContentFile, path: str, revision: str) -> str | None:
    try:
        return source_control.get_file(repo_id=file.repo_id, path=path, ref=revision).text
    except RepoNotFoundError:
        return None


def read_content_at(source_control: Any, file: ContentFile, revision: str) -> str | None:
    """The content as it was at ``revision``; None when there was none."""
    return _text_at(source_control, file, file.path, revision)


def _meta_at(source_control: Any, file: ContentFile, revision: str) -> Meta | None:
    """The settings at ``revision``; None when there are none (or they are empty)."""
    text = _text_at(source_control, file, file.meta_path, revision)
    if not text:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _meta_write(file: ContentFile, meta: Meta) -> FileWrite:
    return FileWrite(
        path=file.meta_path, content=json.dumps(meta, indent=2, ensure_ascii=False) + "\n"
    )


def save_content(
    source_control: Any,
    file: ContentFile,
    content: str,
    *,
    base: str | None,
    message: str,
    author: dict[str, str],
    meta: Callable[[Meta | None], Meta | None] | None = None,
    extra: Sequence[FileWrite] = (),
) -> Commit:
    """Commit ``content`` if it is still what it was at ``base``.

    ``base`` is the revision the writer read; None when there was no content to
    read, so content saved since is a conflict. ``meta`` gets the settings on the
    head (None: there are none) and returns those to write with the content, or
    None to leave them. ``extra`` files (a template's assets) go in the same commit.
    """
    if base is not None and not commit_ok(base):
        # A branch name would read as the head, whatever the writer started from.
        raise ProjectConflictError(base, branch_head(source_control, file))
    # Mostly nothing landed since: try on the base, the forge refuses it otherwise.
    head = base or branch_head(source_control, file)
    for _ in range(_ATTEMPTS):
        if head != base:
            known = read_content_at(source_control, file, base) if base else None
            if read_content_at(source_control, file, head) != known:
                break
        files = [FileWrite(path=file.path, content=content), *extra]
        settings = meta(_meta_at(source_control, file, head)) if meta else None
        if settings is not None:
            files.append(_meta_write(file, settings))
        try:
            return source_control.upsert_files(
                repo_id=file.repo_id,
                files=files,
                message=message,
                branch=file.branch,
                expected_head=head,
                **author,
            )
        except HeadMovedError as exc:
            head = exc.head or branch_head(source_control, file)
    raise ProjectConflictError(base or "", head)


def update_meta(
    source_control: Any,
    file: ContentFile,
    change: Callable[[Meta | None], Meta | None],
    *,
    message: str,
    author: dict[str, str],
) -> tuple[Meta | None, str]:
    """Change the settings on the head they are read on; ``(settings, head)`` after.

    ``change`` gets the settings (None: there are none) and returns the new ones, or
    None to write nothing. It runs again when another commit lands first.
    """
    head = branch_head(source_control, file)
    for _ in range(_ATTEMPTS):
        current = _meta_at(source_control, file, head)
        settings = change(None if current is None else dict(current))
        if settings is None:
            return current, head
        try:
            commit = source_control.upsert_files(
                repo_id=file.repo_id,
                files=[_meta_write(file, settings)],
                message=message,
                branch=file.branch,
                expected_head=head,
                **author,
            )
            return settings, commit.sha
        except HeadMovedError as exc:
            head = exc.head or branch_head(source_control, file)
    raise ProjectConflictError(head, head)
