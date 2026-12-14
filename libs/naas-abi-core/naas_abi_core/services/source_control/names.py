"""What the source control service accepts as a forge, a repository id or
segment, a file path, a branch or ref, a commit and a forge username.

A full repository id names its forge: ``<forge>:<owner>/<name>`` on a named
forge (``github:acme/app``), a bare ``<owner>/<name>`` on the engine's default
forge. Adapters get ``<owner>/<name>`` only.

Each value names something inside one repository, whatever adapter serves it:
the forge puts them in API URLs, the local adapter in file paths and git
arguments. A value that could name something else (a dot segment, a query or
fragment, a control character, an option) is refused here, before any adapter
sees it.
"""

from __future__ import annotations

import re

# One path segment of a repository id (owner, name).
_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# A named forge (``forges:`` in the engine config), the part of a repository
# id before ``:``: lowercase, so a repository's IAM key stays lowercase.
_FORGE = re.compile(r"[a-z][a-z0-9-]{0,31}")
# The most segments an owner has on a forge with nested owners: GitLab's limit
# of 20 levels of groups and subgroups.
MAX_OWNER_SEGMENTS = 20
# A forge username: Forgejo's alphabet, starting with a letter or a digit.
_USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
# A commit id: an abbreviated or full SHA-1 or SHA-256.
_COMMIT = re.compile(r"[0-9a-fA-F]{7,64}")
_FULL_COMMIT = re.compile(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# Never in a file path: they end the URL path or separate segments elsewhere.
_PATH_FORBIDDEN = frozenset("?#\\")
# Never in a ref: git's own rules (``git check-ref-format``), plus ``#``.
_REF_FORBIDDEN = frozenset(" ~^:?*[\\#")
_MAX_REF = 255
_MAX_PATH = 4096


def segment_ok(value: object) -> bool:
    """One segment of a repository id: letters, digits, ``.``, ``_``, ``-``,
    starting with a letter or a digit."""
    return (
        isinstance(value, str)
        and bool(_SEGMENT.fullmatch(value))
        and value not in (".", "..")
    )


def owner_ok(owner: object, *, nested: bool = False) -> bool:
    """A repository's owner: one plain segment, or with ``nested`` (a forge
    whose adapter has ``nested_owners``, as GitLab's subgroups) 1 to
    ``MAX_OWNER_SEGMENTS`` plain segments joined by ``/``."""
    if not isinstance(owner, str):
        return False
    segments = owner.split("/")
    if len(segments) > (MAX_OWNER_SEGMENTS if nested else 1):
        return False
    return all(segment_ok(segment) for segment in segments)


def repo_id_ok(repo_id: object, *, nested: bool = False) -> bool:
    """``<owner>/<name>`` of plain segments: two of them, or with ``nested`` an
    owner of up to ``MAX_OWNER_SEGMENTS`` segments. The id an adapter gets: it
    holds no forge."""
    if not isinstance(repo_id, str):
        return False
    owner, sep, name = repo_id.rpartition("/")
    return bool(sep) and owner_ok(owner, nested=nested) and segment_ok(name)


def forge_ok(forge: object) -> bool:
    """A forge's name: 1 to 32 lowercase letters, digits and ``-``, starting
    with a letter."""
    return isinstance(forge, str) and bool(_FORGE.fullmatch(forge))


def split_repo_id(repo_id: object) -> tuple[str, str] | None:
    """A full repository id as ``(forge, <owner>/<name>)``: ``github:acme/app``
    is ``("github", "acme/app")``, ``acme/app`` (the default forge) is
    ``("", "acme/app")``. None when the forge part is not a forge's name. The
    ``<owner>/<name>`` part is not checked here: whether its owner may nest is
    its forge's to say (``repo_id_ok``)."""
    if not isinstance(repo_id, str):
        return None
    forge, sep, local = repo_id.partition(":")
    if not sep:
        return "", repo_id
    if not forge_ok(forge):
        return None
    return forge, local


def join_repo_id(forge: str, local_id: str) -> str:
    """The full id of the repository ``<owner>/<name>`` on ``forge``: bare on
    the default forge (``""``), ``<forge>:<owner>/<name>`` on a named one."""
    return f"{forge}:{local_id}" if forge else local_id


def full_repo_id(repo: object) -> str:
    """The full id of a ``Repo`` that the service returned (its ``forge``,
    ``owner`` and ``name``): the id that every operation takes. Never
    ``Repo.id``, which is the forge's own and differs between adapters."""
    owner = getattr(repo, "owner", "")
    name = getattr(repo, "name", "")
    return join_repo_id(getattr(repo, "forge", "") or "", f"{owner}/{name}")


def path_segments(path: str) -> list[str] | None:
    """The segments of a file path inside a repository, or None when it is not
    one. A leading ``/`` (the repository root) and a trailing ``/`` (a
    directory) are accepted; the root itself is the empty list."""
    if not isinstance(path, str) or len(path) > _MAX_PATH:
        return None
    if _CONTROL.search(path) or any(c in _PATH_FORBIDDEN for c in path):
        return None
    inner = path.strip("/")
    if not inner:
        return []
    segments = inner.split("/")
    for segment in segments:
        if segment in ("", ".", "..") or segment.lower() == ".git":
            return None
    return segments


def file_path_ok(path: object, *, root_ok: bool = False) -> bool:
    """A file or directory inside the repository's tree, never its ``.git``.
    ``root_ok`` accepts the repository root (``""`` or ``/``)."""
    segments = path_segments(path) if isinstance(path, str) else None
    if segments is None:
        return False
    return bool(segments) or root_ok


def ref_ok(ref: object) -> bool:
    """A branch or tag name, or a commit id, by git's rules: never an option,
    a dot segment, a range or a revision expression."""
    if not isinstance(ref, str) or not ref or len(ref) > _MAX_REF:
        return False
    if _CONTROL.search(ref) or any(c in _REF_FORBIDDEN for c in ref):
        return False
    if ref.startswith(("-", "/")) or ref.endswith(("/", ".", ".lock")):
        return False
    if ".." in ref or "//" in ref or "@{" in ref or ref == "@":
        return False
    return all(
        segment and not segment.startswith(".") and not segment.endswith(".lock")
        for segment in ref.split("/")
    )


def commit_ok(sha: object) -> bool:
    """A commit id (7 to 64 hexadecimal digits)."""
    return isinstance(sha, str) and bool(_COMMIT.fullmatch(sha))


def full_commit_ok(sha: object) -> bool:
    """A full commit id: 40 (SHA-1) or 64 (SHA-256) hexadecimal digits."""
    return isinstance(sha, str) and bool(_FULL_COMMIT.fullmatch(sha))


def username_ok(username: object) -> bool:
    """A forge username: one plain segment."""
    return (
        isinstance(username, str)
        and bool(_USERNAME.fullmatch(username))
        and ".." not in username
    )
