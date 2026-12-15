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

On Forgejo 9.0.3 and 11.0.16, with a token of a user who is not an
administrator, both pass: the landing scenario (all its steps) and the branch
diff. The repository token step is skipped: Forgejo has no repository token.
"""

from __future__ import annotations

import contextlib
import os
import uuid

import pytest
from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
    ForgejoAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    FileWrite,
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
