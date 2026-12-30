"""The landing scenario and a branch diff, live on a scratch Forgejo repository.

They run only when these variables are set (else they are skipped):

- ``SOURCE_CONTROL_LIVE_FORGEJO_URL``: the Forgejo, e.g. ``http://127.0.0.1:3000``;
- ``SOURCE_CONTROL_LIVE_FORGEJO_TOKEN``: a token of a user who can write to the
  repository, with the scopes ``write:repository``, ``write:issue`` and
  ``read:user`` (an administrator token, as the adapter runs with, also works);
- ``SOURCE_CONTROL_LIVE_FORGEJO_REPO``: the repository, ``owner/name``, with one
  commit on its default branch and no protection that stops the user.

The branch diff makes two branches from the default branch (``diff-base/…``
and ``diff-task/…``), commits on the task branch, then moves the base branch
on, and checks ``get_diff`` against git's ``base...task``. It deletes both
branches at the end.

The merge conflict makes a target branch (``conflict-base/…``) and two
branches from it: one changes a file's line that the target branch also
changes (a conflict), the other a line of the same file far from it (git
merges it). The reads that tell a conflict find none in the other one. Each
merge is sent at once, while Forgejo checks the new pull request: the other
one merges after its wait, then the conflict is ``MergeConflictError``. It closes the conflicting pull request and deletes the
branches at the end.

On Forgejo 9.0.3 and 11.0.16, with a token of a user who is not an
administrator, all pass: the landing scenario (all its steps), the branch
diff, the merge conflict and the branch protection (Forgejo 11 has the call
that renames a branch, Forgejo 9 has not: the test of the rename holds on both). The repository token step is skipped: Forgejo
has no repository token.
"""

from __future__ import annotations

import contextlib
import os
import uuid
from urllib.parse import quote

import pytest
from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
    ForgejoAdapter,
    _pattern,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    PROPOSAL_CLOSED,
    PROPOSAL_MERGED,
    BranchNotFoundError,
    FileWrite,
    MergeBlockedError,
    MergeConflictError,
    SourceControlError,
    ValidationError,
)
from naas_abi_core.services.source_control.tests.source_control__secondary_adapter__generic_test import (
    GenericSourceControlSecondaryAdapterTest,
)

_URL = "SOURCE_CONTROL_LIVE_FORGEJO_URL"
_TOKEN = "SOURCE_CONTROL_LIVE_FORGEJO_TOKEN"
_REPO = "SOURCE_CONTROL_LIVE_FORGEJO_REPO"


def _live() -> tuple[str, str, str]:
    url, token, repo = (
        os.environ.get(name, "").strip() for name in (_URL, _TOKEN, _REPO)
    )
    if not (url and token and repo):
        pytest.skip(f"set {_URL}, {_TOKEN} and {_REPO} to run the live Forgejo tests")
    return url, token, repo


def _adapter() -> ForgejoAdapter:
    url, token, _ = _live()
    return ForgejoAdapter(base_url=url, admin_token=token)


class TestForgejoAdapterLive(GenericSourceControlSecondaryAdapterTest):
    @pytest.fixture
    def adapter_class(self):
        return ForgejoAdapter

    @pytest.fixture
    def adapter(self):
        return _adapter()

    @pytest.fixture
    def scratch_repo(self):
        return _live()[2]


def test_live_branch_diff() -> None:
    adapter = _adapter()
    repo = _live()[2]
    run = uuid.uuid4().hex[:12]
    base, task, folder = f"diff-base/{run}", f"diff-task/{run}", f"diff-{run}"
    default = next(
        b.name
        for b in adapter.list_branches(repo_id=repo)
        if b.name in ("main", "master")
    )

    def write(branch: str, message: str, *files: FileWrite) -> None:
        adapter.upsert_files(
            repo_id=repo, files=list(files), message=message, branch=branch
        )

    try:
        adapter.create_branch(repo_id=repo, name=base, from_ref=default)
        write(
            base,
            "start",
            FileWrite(f"{folder}/app.py", "a = 1\nb = 2\nc = 3\n"),
            FileWrite(f"{folder}/old.txt", "old\n"),
            FileWrite(f"{folder}/shared.txt", "shared\n"),
        )
        adapter.create_branch(repo_id=repo, name=task, from_ref=base)
        write(task, "one", FileWrite(f"{folder}/app.py", "a = 1\nb = 20\nc = 3\n"))
        write(
            task,
            "two",
            FileWrite(f"{folder}/app.py", "a = 1\nb = 20\nc = 3\nd = 4\n"),
            FileWrite(f"{folder}/logo.png", b"\x89PNG\r\n\x1a\n\x00\x00binary"),
            FileWrite(f"{folder}/old.txt", "", delete=True),
        )
        # The base moves on after the task's branch started.
        write(
            base,
            "base moves",
            FileWrite(f"{folder}/shared.txt", "shared\nbase line\n"),
            FileWrite(f"{folder}/base_only.txt", "base\n"),
        )

        diff = adapter.get_diff(repo_id=repo, base=base, head=task)

        assert not diff.truncated
        rows = [
            (f.path, f.status, f.additions, f.deletions, f.patch) for f in diff.files
        ]
        assert rows == [
            (
                f"{folder}/app.py",
                "modified",
                2,
                1,
                "@@ -1,3 +1,4 @@\n a = 1\n-b = 2\n+b = 20\n c = 3\n+d = 4\n",
            ),
            (
                f"{folder}/logo.png",
                "added",
                0,
                0,
                f"Binary files /dev/null and b/{folder}/logo.png differ\n",
            ),
            (f"{folder}/old.txt", "removed", 0, 1, "@@ -1 +0,0 @@\n-old\n"),
        ]
        # Nothing ahead the other way but the base's own changes.
        back = adapter.get_diff(repo_id=repo, base=task, head=base)
        assert [f.path for f in back.files] == [
            f"{folder}/base_only.txt",
            f"{folder}/shared.txt",
        ]
        assert adapter.get_diff(repo_id=repo, base=task, head=task).files == ()
        # A head with a slash that the repository does not have (Forgejo: a 500).
        with pytest.raises(ValidationError):
            adapter.get_diff(repo_id=repo, base=base, head=f"{task}/gone")
    finally:
        for name in (task, base):
            with contextlib.suppress(Exception):
                adapter.delete_branch(repo_id=repo, name=name)


def test_live_merge_conflict() -> None:
    adapter = _adapter()
    repo = _live()[2]
    run = uuid.uuid4().hex[:12]
    base, clash, clean = (
        f"conflict-base/{run}",
        f"conflict-task/{run}",
        f"conflict-clean/{run}",
    )
    path = f"conflict-{run}/lines.txt"
    lines = [f"line {i}\n" for i in range(40)]

    def write(branch: str, line: int, text: str) -> None:
        now = adapter.get_file(repo_id=repo, path=path, ref=branch).text or ""
        changed = now.splitlines(keepends=True)
        changed[line] = text
        adapter.upsert_files(
            repo_id=repo,
            files=[FileWrite(path, "".join(changed))],
            message=f"line {line}",
            branch=branch,
        )

    default = next(
        b.name
        for b in adapter.list_branches(repo_id=repo)
        if b.name in ("main", "master")
    )
    numbers: list[int] = []
    try:
        adapter.create_branch(repo_id=repo, name=base, from_ref=default)
        adapter.upsert_files(
            repo_id=repo,
            files=[FileWrite(path, "".join(lines))],
            message="start",
            branch=base,
        )
        adapter.create_branch(repo_id=repo, name=clash, from_ref=base)
        adapter.create_branch(repo_id=repo, name=clean, from_ref=base)
        write(clash, 3, "task side\n")
        write(clean, 35, "far from the base's change\n")
        write(base, 3, "base side\n")

        # Both sides changed the file, but git merges it: the merge, sent
        # while Forgejo checks the new pull request, merges after its wait.
        mergeable = adapter.create_proposal(
            repo_id=repo,
            title="clean",
            body="",
            source_branch=clean,
            target_branch=base,
        )
        numbers.append(mergeable.number)
        # The reads that tell a conflict (when Forgejo still checks after the
        # waits) compare its lines: far apart, no conflict.
        refused = MergeBlockedError("Please try again later", status=405)
        told = adapter._still_refused(
            repo, mergeable.number, mergeable.head_sha, refused
        )
        assert told is refused
        result = adapter.merge(
            repo_id=repo, number=mergeable.number, head_sha=mergeable.head_sha
        )
        assert result.merged
        got = adapter.get_proposal(repo_id=repo, number=mergeable.number)
        assert got.state == PROPOSAL_MERGED
        merged = adapter.get_file(repo_id=repo, path=path, ref=base).text or ""
        assert "base side" in merged
        assert "far from the base's change" in merged

        # The same line changed on both sides: a conflict, after the waits.
        conflicting = adapter.create_proposal(
            repo_id=repo,
            title="conflict",
            body="",
            source_branch=clash,
            target_branch=base,
        )
        numbers.append(conflicting.number)
        with pytest.raises(MergeConflictError, match=path):
            adapter.merge(
                repo_id=repo,
                number=conflicting.number,
                head_sha=conflicting.head_sha,
            )
        still = adapter.get_proposal(repo_id=repo, number=conflicting.number)
        assert still.state != PROPOSAL_MERGED
    finally:
        for number in numbers:
            with contextlib.suppress(Exception):
                if (
                    adapter.get_proposal(repo_id=repo, number=number).state
                    != PROPOSAL_MERGED
                ):
                    adapter.update_proposal(
                        repo_id=repo, number=number, state=PROPOSAL_CLOSED
                    )
        for name in (clash, clean, base):
            with contextlib.suppress(Exception):
                adapter.delete_branch(repo_id=repo, name=name)


def test_live_branch_protection_keeps_what_a_pattern_rule_asks() -> None:
    adapter = _adapter()
    repo = _live()[2]
    run = uuid.uuid4().hex[:12]
    branch, pattern = f"pattern-{run}/1", f"pattern-{run}/*"
    default = next(
        b.name
        for b in adapter.list_branches(repo_id=repo)
        if b.name in ("main", "master")
    )
    rules = adapter._repo(repo, "/branch_protections")
    asks = {
        "required_approvals": 2,
        "enable_status_check": True,
        "status_check_contexts": ["ci"],
        "block_on_rejected_reviews": True,
    }
    try:
        adapter._request(
            "POST", rules, json={"rule_name": pattern, "enable_push": True, **asks}
        )
        with pytest.raises(BranchNotFoundError):  # no rule before the branch is there
            adapter.set_branch_protection(
                repo_id=repo, branch=branch, service_only=True
            )
        adapter.create_branch(repo_id=repo, name=branch, from_ref=default)
        for _ in range(2):
            with _renamable(adapter, repo):
                adapter.set_branch_protection(
                    repo_id=repo, branch=branch, service_only=True
                )
        path = f"/branches/{branch.replace('/', '%2F')}"
        read = adapter._request("GET", adapter._repo(repo, path))
        # The older pattern wins over ours: the exact name wins over both.
        assert read["effective_branch_protection_name"] == branch
        held = adapter._request("GET", f"{rules}/{branch.replace('/', '%2F')}")
        assert {key: held[key] for key in asks} == asks
        assert held["merge_whitelist_usernames"] == [adapter._own_login()]
    finally:
        for name in (branch, pattern, _pattern(branch)):
            with contextlib.suppress(Exception):
                adapter._request("DELETE", adapter._rule_path(repo, name))
        with contextlib.suppress(Exception):
            adapter.delete_branch(repo_id=repo, name=branch)


def _renames(adapter: ForgejoAdapter, repo: str) -> bool:
    """Whether this Forgejo has the call that renames a branch."""
    try:
        adapter._request(
            "PATCH",
            adapter._repo(repo, f"/branches/none-{uuid.uuid4().hex}"),
            json={"name": "none-2"},
        )
    except SourceControlError as exc:
        return exc.status != 405
    return True


def _renamable(adapter: ForgejoAdapter, repo: str):
    """The error of a branch that can be renamed, on a Forgejo that renames."""
    if _renames(adapter, repo):
        return pytest.raises(SourceControlError, match="makes it again")
    return contextlib.nullcontext()


@pytest.mark.parametrize("name", ["protect-{run}", "protect/{run}/x{{y}},z]"])
def test_live_branch_protection_holds_against_a_rename(name) -> None:
    """Forgejo 11: a branch whose rule has its exact name is renamed, and the rule
    goes with it. One that ABI protects is not, for its administrator neither."""
    adapter = _adapter()
    repo = _live()[2]
    run = uuid.uuid4().hex[:12]
    branch = name.format(run=run)
    default = next(
        b.name
        for b in adapter.list_branches(repo_id=repo)
        if b.name in ("main", "master")
    )
    path = adapter._repo(repo, f"/branches/{quote(branch, safe='')}")
    try:
        adapter.create_branch(repo_id=repo, name=branch, from_ref=default)
        adapter.set_branch_protection(repo_id=repo, branch=branch, service_only=True)
        read = adapter._request("GET", path)
        assert read["effective_branch_protection_name"] == _pattern(branch)
        with pytest.raises(SourceControlError):
            adapter._request("PATCH", path, json={"name": f"old-{run}"})
        assert adapter._request("GET", path)["protected"]
        names = [b.name for b in adapter.list_branches(repo_id=repo)]
        assert branch in names and f"old-{run}" not in names
    finally:
        with contextlib.suppress(Exception):
            adapter._request("DELETE", adapter._rule_path(repo, _pattern(branch)))
        for each in (branch, f"old-{run}"):
            with contextlib.suppress(Exception):
                adapter.delete_branch(repo_id=repo, name=each)


def test_live_branch_protection_for_the_service_only() -> None:
    """Made, then changed (a second call finds the rule), and the adapter's own
    account still writes on the branch and merges into it."""
    adapter = _adapter()
    repo = _live()[2]
    run = uuid.uuid4().hex[:12]
    target, work = f"protect-base/{run}", f"protect-task/{run}"
    default = next(
        b.name
        for b in adapter.list_branches(repo_id=repo)
        if b.name in ("main", "master")
    )
    rule = adapter._rule_path(repo, _pattern(target))
    try:
        adapter.create_branch(repo_id=repo, name=target, from_ref=default)
        adapter.set_branch_protection(
            repo_id=repo, branch=target, required_approvals=0, required_checks=[]
        )
        for _ in range(2):
            adapter.set_branch_protection(
                repo_id=repo, branch=target, service_only=True
            )
        held = adapter._request("GET", rule)
        assert adapter._rule(repo, target) is None  # it became the pattern
        me = [adapter._own_login()]
        assert held["push_whitelist_usernames"] == me
        assert held["merge_whitelist_usernames"] == me
        assert held["enable_push_whitelist"] and held["enable_merge_whitelist"]
        assert held["apply_to_admins"]

        write = FileWrite(f"protect-{run}.txt", "one\n")
        adapter.upsert_files(
            repo_id=repo, files=[write], message="own account", branch=target
        )
        adapter.create_branch(repo_id=repo, name=work, from_ref=target)
        adapter.upsert_files(
            repo_id=repo,
            files=[FileWrite(f"protect-{run}-2.txt", "two\n")],
            message="work",
            branch=work,
        )
        proposal = adapter.create_proposal(
            repo_id=repo,
            title=f"Protection {run}",
            body="",
            source_branch=work,
            target_branch=target,
        )
        assert adapter.merge(repo_id=repo, number=proposal.number).merged
    finally:
        with contextlib.suppress(Exception):
            adapter._request("DELETE", rule)
        for name in (work, target):
            with contextlib.suppress(Exception):
                adapter.delete_branch(repo_id=repo, name=name)
