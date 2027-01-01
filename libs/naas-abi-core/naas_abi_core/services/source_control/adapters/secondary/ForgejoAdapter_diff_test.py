"""``ForgejoAdapter.get_diff`` on recorded answers of Forgejo 9 and Forgejo 11,
and on made-up answers for the limits.

The recordings in ``forgejo_recordings/`` are the answers of Forgejo 9.0.3 and
11.0.16 to each request ``get_diff`` made, on a new repository ``alice/proj``
(read as the user ``alice``, who is not an administrator):

- ``main`` has ``app.py``, ``old.txt``, ``keep.txt``, ``notes.txt`` (no newline
  at its end), ``src/lib/util.py``, ``src/lib/move_me.txt`` and an empty
  ``src/empty.py``.
- ``task`` changes ``app.py`` in two commits, adds the binary ``logo.png``,
  removes ``old.txt`` and ``src/empty.py``, changes ``notes.txt`` and
  ``src/lib/util.py``, adds ``docs/guide.md`` and an empty ``docs/empty.py``,
  moves ``src/lib/move_me.txt`` to ``docs/moved.txt``, and changes
  ``keep.txt``, then changes it back.
- Then ``main`` adds ``main_only.txt`` and a line to ``keep.txt``.
- ``task2`` starts at ``task``, merges ``main`` in, and adds ``t2.txt``; then
  ``main`` adds ``main3.txt``.

Forgejo 9's compare has no ``files``; Forgejo 11's lists ``app.py`` and
``keep.txt`` two times, with no patch and no counts. Both must give git's
``main...task``: each changed path one time, with its patch and counts, and
nothing of ``main``'s own changes.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from naas_abi_core.services.source_control.adapters.secondary import (
    ForgejoAdapter as forgejo,
)
from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
    ForgejoAdapter,
    _split_unified_diff,
    _unified_patch,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    DiffFile,
    RepoNotFoundError,
    SourceControlError,
    ValidationError,
)

RECORDINGS = Path(__file__).parent / "forgejo_recordings"
VERSIONS = ("forgejo9", "forgejo11")


class Answer:
    def __init__(self, status: int, body: Any) -> None:
        self.status_code = status
        self._body = body
        self.text = body if isinstance(body, str) else json.dumps(body)
        self.content = self.text.encode()

    def json(self) -> Any:
        return self._body


class Forge:
    """Answers each request from ``answers``, keyed ``"GET /repos/…?query"``
    (the path after ``/api/v1``). A request with no answer fails the test."""

    def __init__(self, answers: dict[str, dict]) -> None:
        self.answers = answers
        self.asked: list[str] = []

    def request(self, method, url, headers=None, json=None, timeout=None):
        parts = urlsplit(url)
        key = f"{method} {parts.path.removeprefix('/api/v1')}"
        if parts.query:
            key += f"?{parts.query}"
        self.asked.append(key)
        assert key in self.answers, f"no answer for {key}"
        answer = self.answers[key]
        return Answer(answer["status"], answer["body"])


def _recorded(version: str) -> dict[str, dict]:
    data = json.loads((RECORDINGS / f"get_diff_{version}.json").read_text())
    return data["answers"]


def _adapter(forge: Forge) -> ForgejoAdapter:
    return ForgejoAdapter(
        base_url="https://forge.example.com", admin_token="admin-token", session=forge
    )


def _rows(files: tuple[DiffFile, ...]) -> list[tuple]:
    return [
        (f.path, f.status, f.additions, f.deletions, f.patch, f.old_path) for f in files
    ]


# git's `main...task`, file by file (`git diff main...task` gives the same
# patches; it also pairs the two empty files as a rename).
TASK = [
    (
        "app.py",
        "modified",
        2,
        1,
        "@@ -1,3 +1,4 @@\n a = 1\n-b = 2\n+b = 20\n c = 3\n+d = 4\n",
        None,
    ),
    ("docs/empty.py", "added", 0, 0, "", None),
    ("docs/guide.md", "added", 1, 0, "@@ -0,0 +1 @@\n+# Guide\n", None),
    ("docs/moved.txt", "renamed", 0, 0, "", "src/lib/move_me.txt"),
    (
        "logo.png",
        "added",
        0,
        0,
        "Binary files /dev/null and b/logo.png differ\n",
        None,
    ),
    (
        "notes.txt",
        "modified",
        2,
        1,
        (
            "@@ -1,2 +1,3 @@\n one\n-two\n\\ No newline at end of file\n"
            "+two\n+three\n\\ No newline at end of file\n"
        ),
        None,
    ),
    ("old.txt", "removed", 0, 1, "@@ -1 +0,0 @@\n-old\n", None),
    ("src/empty.py", "removed", 0, 0, "", None),
    (
        "src/lib/util.py",
        "modified",
        1,
        1,
        "@@ -1,2 +1,2 @@\n def f():\n-    return 1\n+    return 2\n",
        None,
    ),
]


@pytest.mark.parametrize("version", VERSIONS)
def test_a_branch_gives_each_changed_file_once_with_its_patch(version) -> None:
    forge = Forge(_recorded(version))
    diff = _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")
    assert _rows(diff.files) == TASK
    assert not diff.truncated
    # main's own changes after the task's branch started are not the task's.
    assert not {"keep.txt", "main_only.txt"} & {f.path for f in diff.files}


@pytest.mark.parametrize("version", VERSIONS)
def test_a_branch_that_merged_main_diffs_from_the_newest_merge_base(version) -> None:
    forge = Forge(_recorded(version))
    diff = _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task2")
    assert _rows(diff.files) == sorted(
        TASK + [("t2.txt", "added", 1, 0, "@@ -0,0 +1 @@\n+t2\n", None)]
    )
    # Two parents outside the branch (where it started, and the main it
    # merged): one compare says which one holds the other.
    assert sum(1 for key in forge.asked if "/compare/" in key) == 2


@pytest.mark.parametrize("version", VERSIONS)
def test_a_blob_the_forge_does_not_give_whole_has_no_patch(version) -> None:
    # Recorded with ``[api] DEFAULT_MAX_BLOB_SIZE = 16``: Forgejo answers the
    # blob of ``big.txt`` (29 bytes, then 49) with ``"content": ""`` and its
    # size. Its new text must not look empty: no patch, so a secret scan reads
    # the whole file.
    data = json.loads((RECORDINGS / f"get_diff_blob_limit_{version}.json").read_text())
    forge = Forge(data["answers"])
    diff = _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")
    assert _rows(diff.files) == [
        ("big.txt", "modified", 0, 0, None, None),
        ("s.txt", "modified", 1, 1, "@@ -1 +1 @@\n-one\n+two\n", None),
    ]


@pytest.mark.parametrize("version", VERSIONS)
def test_a_head_the_repository_lacks_is_invalid(version) -> None:
    # Forgejo answers 500 (its text, git's "bad revision", only to an
    # administrator); the head's commit is missing.
    forge = Forge(_recorded(version))
    with pytest.raises(ValidationError):
        _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="gone")


# -- made-up answers ----------------------------------------------------------


def _blob(sha: str, data: bytes) -> tuple[str, dict]:
    return (
        f"GET /repos/alice/proj/git/blobs/{sha}",
        {
            "status": 200,
            "body": {
                "sha": sha,
                "size": len(data),
                "encoding": "base64",
                "content": base64.b64encode(data).decode(),
            },
        },
    )


def _tree(sha: str, entries: list[dict], page: int = 1, total: int | None = None):
    return (
        f"GET /repos/alice/proj/git/trees/{sha}?page={page}",
        {
            "status": 200,
            "body": {
                "sha": sha,
                "tree": entries,
                "page": page,
                "total_count": len(entries) if total is None else total,
                "truncated": total is not None,
            },
        },
    )


def _entry(path: str, sha: str, kind: str = "blob", **more: Any) -> dict:
    mode = {"blob": "100644", "tree": "040000", "commit": "160000"}[kind]
    return {"path": path, "sha": sha, "type": kind, "mode": mode, "size": 4, **more}


def _compare(commits: list[tuple[str, list[str]]], total: int | None = None):
    return (
        "GET /repos/alice/proj/compare/main...task",
        {
            "status": 200,
            "body": {
                "total_commits": len(commits) if total is None else total,
                "commits": [
                    {"sha": sha, "parents": [{"sha": p} for p in parents]}
                    for sha, parents in commits
                ],
            },
        },
    )


def test_no_commit_ahead_is_an_empty_diff_after_one_request() -> None:
    forge = Forge(dict([_compare([])]))
    diff = _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")
    assert diff.files == () and not diff.truncated
    assert len(forge.asked) == 1


def test_a_branch_with_no_common_history_adds_every_file() -> None:
    forge = Forge(
        dict(
            [
                _compare([("c1", [])]),
                _tree("c1", [_entry("a.txt", "b1")]),
                _blob("b1", b"one\n"),
            ]
        )
    )
    diff = _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")
    assert _rows(diff.files) == [
        ("a.txt", "added", 1, 0, "@@ -0,0 +1 @@\n+one\n", None)
    ]


def test_a_tree_is_read_page_by_page() -> None:
    forge = Forge(
        dict(
            [
                _compare([("c1", ["m"])]),
                _tree("m", [_entry("a.txt", "b1")], total=1),
                _tree("c1", [_entry("a.txt", "b1")], page=1, total=2),
                _tree("c1", [_entry("z.txt", "b2")], page=2, total=2),
                _blob("b2", b"z\n"),
            ]
        )
    )
    diff = _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")
    assert [f.path for f in diff.files] == ["z.txt"]
    assert "GET /repos/alice/proj/git/trees/c1?page=2" in forge.asked


def test_a_folder_is_read_only_when_its_tree_changed() -> None:
    forge = Forge(
        dict(
            [
                _compare([("c1", ["m"])]),
                _tree("m", [_entry("same", "t1", "tree"), _entry("dir", "t2", "tree")]),
                _tree(
                    "c1", [_entry("same", "t1", "tree"), _entry("dir", "t3", "tree")]
                ),
                _tree("t2", [_entry("x.txt", "b1", size=2)]),
                _tree("t3", [_entry("x.txt", "b2", size=2)]),
                _blob("b1", b"1\n"),
                _blob("b2", b"2\n"),
            ]
        )
    )
    diff = _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")
    assert _rows(diff.files) == [
        ("dir/x.txt", "modified", 1, 1, "@@ -1 +1 @@\n-1\n+2\n", None)
    ]
    assert not any("/git/trees/t1" in key for key in forge.asked)


def test_a_long_list_is_cut(monkeypatch) -> None:
    monkeypatch.setattr(forgejo, "MAX_DIFF_FILES", 2)
    entries = [_entry(f"f{i}.txt", "b1") for i in range(5)]
    forge = Forge(
        dict(
            [
                _compare([("c1", ["m"])]),
                _tree("m", []),
                _tree("c1", entries),
                _blob("b1", b"x\n"),
            ]
        )
    )
    diff = _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")
    assert [f.path for f in diff.files] == ["f0.txt", "f1.txt"]
    assert diff.truncated


def test_a_shorter_commit_list_than_its_total_is_cut() -> None:
    forge = Forge(
        dict(
            [
                _compare([("c1", ["m"])], total=2),
                _tree("m", []),
                _tree("c1", []),
            ]
        )
    )
    diff = _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")
    assert diff.truncated


def test_a_large_blob_has_no_patch_and_is_not_read(monkeypatch) -> None:
    monkeypatch.setattr(forgejo, "MAX_DIFF_BLOB", 3)
    forge = Forge(
        dict(
            [
                _compare([("c1", ["m"])]),
                _tree("m", [_entry("big.txt", "b1", size=2)]),
                _tree("c1", [_entry("big.txt", "b2", size=4)]),
            ]
        )
    )
    diff = _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")
    assert _rows(diff.files) == [("big.txt", "modified", 0, 0, None, None)]
    assert not any("/git/blobs/" in key for key in forge.asked)


def test_a_binary_change_is_git_s_binary_line() -> None:
    forge = Forge(
        dict(
            [
                _compare([("c1", ["m"])]),
                _tree("m", [_entry("i.png", "b1", size=12)]),
                _tree("c1", [_entry("i.png", "b2", size=2)]),
                _blob("b1", b"text before\n"),
                _blob("b2", b"\x00\x01"),
            ]
        )
    )
    diff = _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")
    assert _rows(diff.files) == [
        ("i.png", "modified", 0, 0, "Binary files a/i.png and b/i.png differ\n", None)
    ]


def test_a_mode_change_and_a_submodule() -> None:
    forge = Forge(
        dict(
            [
                _compare([("c1", ["m"])]),
                _tree("m", [_entry("run.sh", "b1"), _entry("lib", "s1", "commit")]),
                _tree(
                    "c1",
                    [
                        {**_entry("run.sh", "b1"), "mode": "100755"},
                        _entry("lib", "s2", "commit"),
                    ],
                ),
            ]
        )
    )
    diff = _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")
    assert _rows(diff.files) == [
        (
            "lib",
            "modified",
            1,
            1,
            "@@ -1 +1 @@\n-Subproject commit s1\n+Subproject commit s2\n",
            None,
        ),
        ("run.sh", "modified", 0, 0, "", None),
    ]


def test_a_blob_shorter_than_its_size_has_no_patch() -> None:
    blob = _blob("b2", b"new\n")
    blob[1]["body"]["size"] = 9
    forge = Forge(
        dict(
            [
                _compare([("c1", ["m"])]),
                _tree("m", [_entry("a.txt", "b1", size=4)]),
                _tree("c1", [_entry("a.txt", "b2", size=9)]),
                _blob("b1", b"old\n"),
                blob,
            ]
        )
    )
    diff = _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")
    assert _rows(diff.files) == [("a.txt", "modified", 0, 0, None, None)]


def test_a_submodule_that_becomes_a_file_shows_the_file_s_text() -> None:
    forge = Forge(
        dict(
            [
                _compare([("c1", ["m"])]),
                _tree("m", [_entry("lib", "s1", "commit")]),
                _tree("c1", [_entry("lib", "b1", size=5)]),
                _blob("b1", b"text\n"),
            ]
        )
    )
    diff = _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")
    assert _rows(diff.files) == [
        (
            "lib",
            "modified",
            1,
            1,
            "@@ -1 +1 @@\n-Subproject commit s1\n+text\n",
            None,
        )
    ]


def test_another_server_error_is_raised_again() -> None:
    forge = Forge(
        {
            "GET /repos/alice/proj/compare/main...task": {"status": 500, "body": ""},
            "GET /repos/alice/proj": {"status": 200, "body": {"name": "proj"}},
            "GET /repos/alice/proj/git/commits/task?stat=false&verification=false&files=false": {
                "status": 200,
                "body": {"sha": "c1"},
            },
        }
    )
    with pytest.raises(SourceControlError) as caught:
        _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")
    assert not isinstance(caught.value, ValidationError)
    assert caught.value.status == 500


def test_a_server_error_on_a_missing_repository_is_not_found() -> None:
    forge = Forge(
        {
            "GET /repos/alice/proj/compare/main...task": {"status": 500, "body": ""},
            "GET /repos/alice/proj": {"status": 404, "body": {"message": "nope"}},
        }
    )
    with pytest.raises(RepoNotFoundError):
        _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")


def test_a_branch_head_with_a_slash_is_one_segment() -> None:
    forge = Forge(
        {
            "GET /repos/alice/proj/compare/main...feat/x": {"status": 500, "body": ""},
            "GET /repos/alice/proj": {"status": 200, "body": {"name": "proj"}},
            "GET /repos/alice/proj/git/commits/feat%2Fx?stat=false&verification=false&files=false": {
                "status": 404,
                "body": {"message": "feat/x"},
            },
        }
    )
    with pytest.raises(ValidationError):
        _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="feat/x")


# -- patches ------------------------------------------------------------------


def _apply(old: list[str], patch: str) -> list[str]:
    """``old`` with the hunks of ``patch`` applied (a check of the patch)."""
    out: list[str] = []
    done = 0
    lines = patch.splitlines(keepends=True)
    at = 0
    while at < len(lines):
        header = lines[at]
        assert header.startswith("@@ -"), header
        old_range = header.split()[1][1:]
        start, _, count = old_range.partition(",")
        begin = int(start) if count == "0" else int(start) - 1
        out += old[done:begin]
        done = begin
        at += 1
        while at < len(lines) and not lines[at].startswith("@@"):
            line = lines[at]
            at += 1
            ends = not (at < len(lines) and lines[at].startswith("\\ "))
            if not ends:
                at += 1
            body = line[1:] if ends else line[1:-1]
            if line[0] in " -":
                assert old[done] == body
                done += 1
            if line[0] in " +":
                out.append(body)
    return out + old[done:]


def test_patches_apply_and_count_their_lines() -> None:
    import random

    rng = random.Random(7)
    words = ["a\n", "b\n", "c\n", "d\n", "e"]
    for _ in range(2000):
        sides = []
        for _side in range(2):
            lines = [rng.choice(words) for _ in range(rng.randint(0, 14))]
            sides.append(
                [line if line.endswith("\n") else f"{line}\n" for line in lines[:-1]]
                + lines[-1:]
            )
        old, new = sides
        patch, additions, deletions = _unified_patch(old, new)
        assert _apply(old, patch) == new
        rows = patch.splitlines()
        assert additions == sum(1 for row in rows if row.startswith("+"))
        assert deletions == sum(1 for row in rows if row.startswith("-"))
        assert (patch == "") == (old == new)


def test_a_small_change_in_a_long_file_has_one_short_hunk() -> None:
    old = [f"line {i % 7}\n" for i in range(5000)]
    new = old[:2500] + ["changed\n"] + old[2501:]
    patch, additions, deletions = _unified_patch(old, new)
    assert (additions, deletions) == (1, 1)
    assert patch.startswith("@@ -2498,7 +2498,7 @@\n")
    assert len(patch.splitlines()) == 9


def test_a_pull_request_diff_keeps_the_binary_line() -> None:
    raw = (
        "diff --git a/i.png b/i.png\nindex 1..2 100644\n"
        "Binary files a/i.png and b/i.png differ\n"
        "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-1\n+2\n"
    )
    patches = _split_unified_diff(raw)
    assert patches["i.png"] == "Binary files a/i.png and b/i.png differ\n"
    assert patches["a.txt"] == "@@ -1 +1 @@\n-1\n+2\n"


def _commit(sha: str, *parents: str) -> dict:
    return {"sha": sha, "parents": [{"sha": parent} for parent in parents]}


def _compare_of(base: str, head: str, *commits: dict) -> tuple[str, dict]:
    return (
        f"GET /repos/alice/proj/compare/{base}...{head}",
        {
            "status": 200,
            "body": {"total_commits": len(commits), "commits": list(commits)},
        },
    )


def test_a_branch_with_two_merge_bases_gives_no_diff() -> None:
    # The branch merged two lines that main merged too, and kept the old side of
    # one file: from either merge base the diff hides what the merge changes.
    branch = _commit("head", "one", "two")
    forge = Forge(
        dict(
            [
                _compare_of("main", "task", branch),
                _compare_of("two", "one", _commit("one", "start")),
            ]
        )
    )
    with pytest.raises(ValidationError, match="more than one merge base"):
        _adapter(forge).get_diff(repo_id="alice/proj", base="main", head="task")


def test_a_later_parent_that_holds_two_others_is_the_one_merge_base() -> None:
    # ``main`` merged two long-lived branches, then the branch took ``main``:
    # the two do not hold each other, and the merge of both on ``main`` holds
    # each. git gives one merge base.
    branch = [_commit("head", "work", "both"), _commit("work", "one", "two")]
    forge = Forge(
        dict(
            [
                _compare_of("two", "one", _commit("one", "start")),
                _compare_of("one", "both", _commit("both", "one", "two")),
                _compare_of("two", "both", _commit("both", "one", "two")),
                _compare_of("both", "one"),
                _compare_of("both", "two"),
            ]
        )
    )
    for commits in (branch, branch[::-1]):  # whatever parent is read first
        ends = _adapter(forge)._diff_ends("alice/proj", commits, one_base=True)
        assert ends == ("head", "both")
