"""What the source control service accepts as a repository segment, a file
path, a branch or ref, a commit and a forge username.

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
# A forge username: Forgejo's alphabet, starting with a letter or a digit.
_USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
# A commit id: an abbreviated or full SHA-1 or SHA-256.
_COMMIT = re.compile(r"[0-9a-fA-F]{7,64}")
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


def repo_id_ok(repo_id: object) -> bool:
    """``<owner>/<name>`` of two plain segments."""
    if not isinstance(repo_id, str):
        return False
    owner, sep, name = repo_id.partition("/")
    return bool(sep) and segment_ok(owner) and segment_ok(name)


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


# The first segments a new branch may not take: git reads a short name in
# ``$GIT_DIR/<name>`` and ``refs/<name>`` before ``refs/heads/<name>``, so a
# branch ``pull/1/head`` would be read as the pull request's ``refs/pull/1/head``.
_GIT_NAMESPACES = frozenset(
    {
        "refs",
        "heads",
        "tags",
        "remotes",
        "pull",
        "notes",
        "stash",
        "for",
        "for-review",
        "keep-around",
        "replace",
        "original",
        "bisect",
        "rewritten",
        "worktree",
        "worktrees",
        "prefetch",
        "agit",
        "merge-requests",
    }
)
# git's pseudo-ref syntax (``HEAD``, ``ORIG_HEAD``, ``AUTO_MERGE``, ...), and the
# same names in any case: a case-insensitive file system (local git on macOS)
# reads ``.git/orig_head`` as ``.git/ORIG_HEAD``. ``ahead`` is no pseudo-ref.
_PSEUDO_REF = re.compile(r"[A-Z_]*HEAD|AUTO_MERGE")
_PSEUDO_REF_ANY_CASE = re.compile(r"(?:[a-z]+_)*head|auto_merge", re.IGNORECASE)
# A full commit id (SHA-1 or SHA-256): a branch of that name comes before the
# commit, in git and in Forgejo (contents, ``old_ref_name``), and would hide it.
# Short ids stay allowed (a date is a common segment): they are not served on
# the shared repository.
_FULL_COMMIT_SEGMENT = re.compile(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}")


def new_branch_name_ok(name: object) -> bool:
    """A name a new branch may take: a valid ref (``ref_ok``) whose first
    segment is no git ref namespace (``pull``, ``notes``, ``tags``, ...; in any
    case, for file systems that ignore it) and no pseudo-ref (``HEAD``,
    ``ORIG_HEAD``, ``FETCH_HEAD``, ..., in any case too), and no segment that is a full commit
    id (40 or 64 hex digits)."""
    if not isinstance(name, str) or not ref_ok(name):
        return False
    segments = name.split("/")
    first = segments[0]
    if (
        first.lower() in _GIT_NAMESPACES
        or _PSEUDO_REF.fullmatch(first)
        or _PSEUDO_REF_ANY_CASE.fullmatch(first)
    ):
        return False
    return not any(_FULL_COMMIT_SEGMENT.fullmatch(s) for s in segments)


def commit_ok(sha: object) -> bool:
    """A commit id (7 to 64 hexadecimal digits)."""
    return isinstance(sha, str) and bool(_COMMIT.fullmatch(sha))


def username_ok(username: object) -> bool:
    """A forge username: one plain segment."""
    return (
        isinstance(username, str)
        and bool(_USERNAME.fullmatch(username))
        and ".." not in username
    )
