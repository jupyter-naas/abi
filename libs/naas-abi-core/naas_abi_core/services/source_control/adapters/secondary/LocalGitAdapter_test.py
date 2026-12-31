from __future__ import annotations

import subprocess

import pytest
from naas_abi_core.services.source_control.adapters.secondary.LocalGitAdapter import (
    LocalGitAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    BranchNameConflictError,
    FileWrite,
    RepoExistsError,
    RepoNotFoundError,
    SourceControlError,
    ValidationError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from naas_abi_core.services.source_control.tests.source_control__secondary_adapter__generic_test import (
    ConditionalWriteContract,
    GenericSourceControlSecondaryAdapterTest,
)


class TestLocalGitAdapter(GenericSourceControlSecondaryAdapterTest, ConditionalWriteContract):
    @pytest.fixture
    def adapter_class(self):
        return LocalGitAdapter

    @pytest.fixture
    def adapter(self, tmp_path):
        return LocalGitAdapter(repos_root=str(tmp_path / "git"))

    @pytest.fixture
    def scratch_repo(self, adapter):
        repo = adapter.ensure_repo(owner="landing", name="scratch")
        return f"{repo.owner}/{repo.name}"

    @pytest.fixture
    def writable(self, tmp_path):
        adapter = LocalGitAdapter(repos_root=str(tmp_path / "git"))
        adapter.ensure_repo(owner="alice", name="proj")
        adapter.create_branch(repo_id="alice/proj", name="slides/deck", from_ref="main")
        return adapter, "alice/proj", "slides/deck"


@pytest.fixture
def adapter(tmp_path):
    return LocalGitAdapter(repos_root=str(tmp_path / "git"))


def test_ensure_repo_and_list_contents(adapter: LocalGitAdapter) -> None:
    repo = adapter.ensure_repo(owner="abi", name="demo")
    repo_id = f"{repo.owner}/{repo.name}"
    entries = adapter.list_contents(repo_id=repo_id)
    assert any(entry.name == "README.md" for entry in entries)
    file = adapter.get_file(repo_id=repo_id, path="README.md")
    assert file.text is not None
    assert "demo" in file.text


@pytest.mark.parametrize("name", ["demo", "Demo"])
def test_create_repo_never_returns_an_existing_repository(
    adapter: LocalGitAdapter, name: str
) -> None:
    adapter.create_repo(owner="abi", name="demo")
    with pytest.raises(RepoExistsError):
        adapter.create_repo(owner="abi", name=name)


def _seed_deck(adapter: LocalGitAdapter, repo_id: str, root: str) -> None:
    for name, content in (("deck.html", "<html></html>\n"), ("project.json", "{}\n")):
        adapter.upsert_file(
            repo_id=repo_id,
            path=f"{root}/{name}",
            content=content,
            message=f"add {name}",
            branch="main",
        )


def test_list_contents_returns_what_is_inside_a_directory(
    adapter: LocalGitAdapter,
) -> None:
    """``git ls-tree <ref> <dir>`` without a trailing slash reports the
    directory entry itself, so a deck folder came back as its own child and
    the files next to ``deck.html`` were never listed.
    """
    repo = adapter.ensure_repo(owner="abi", name="demo")
    repo_id = f"{repo.owner}/{repo.name}"
    root = "slides/ws-demo/deck-one"
    _seed_deck(adapter, repo_id, root)

    entries = adapter.list_contents(repo_id=repo_id, path=root)

    assert [entry.name for entry in entries] == ["deck.html", "project.json"]
    assert [entry.path for entry in entries] == [
        f"{root}/deck.html",
        f"{root}/project.json",
    ]
    assert {entry.type for entry in entries} == {"file"}


def test_list_contents_treats_a_trailing_slash_as_the_same_directory(
    adapter: LocalGitAdapter,
) -> None:
    repo = adapter.ensure_repo(owner="abi", name="demo")
    repo_id = f"{repo.owner}/{repo.name}"
    root = "slides/ws-demo/deck-one"
    _seed_deck(adapter, repo_id, root)

    plain = adapter.list_contents(repo_id=repo_id, path=root)
    slashed = adapter.list_contents(repo_id=repo_id, path=f"{root}/")

    assert [entry.path for entry in slashed] == [entry.path for entry in plain]


def test_list_contents_lists_the_repo_root_without_the_root_itself(
    adapter: LocalGitAdapter,
) -> None:
    repo = adapter.ensure_repo(owner="abi", name="demo")
    repo_id = f"{repo.owner}/{repo.name}"
    _seed_deck(adapter, repo_id, "slides/ws-demo/deck-one")

    for root_path in ("", "/"):
        entries = adapter.list_contents(repo_id=repo_id, path=root_path)
        assert [entry.name for entry in entries] == ["README.md", "slides"]
        assert [entry.type for entry in entries] == ["file", "dir"]


def test_list_contents_is_empty_for_a_path_that_does_not_exist(
    adapter: LocalGitAdapter,
) -> None:
    repo = adapter.ensure_repo(owner="abi", name="demo")
    repo_id = f"{repo.owner}/{repo.name}"
    _seed_deck(adapter, repo_id, "slides/ws-demo/deck-one")

    assert adapter.list_contents(repo_id=repo_id, path="slides/ws-demo/nope") == []


def test_list_contents_of_a_directory_holding_only_a_placeholder(
    adapter: LocalGitAdapter,
) -> None:
    """Git has no empty trees, so the nearest thing a deck can have is an
    assets folder seeded with a single placeholder file.
    """
    repo = adapter.ensure_repo(owner="abi", name="demo")
    repo_id = f"{repo.owner}/{repo.name}"
    root = "slides/ws-demo/deck-one"
    adapter.upsert_file(
        repo_id=repo_id,
        path=f"{root}/assets/.gitkeep",
        content="",
        message="seed assets",
        branch="main",
    )

    entries = adapter.list_contents(repo_id=repo_id, path=f"{root}/assets")

    assert [entry.name for entry in entries] == [".gitkeep"]


def test_branch_and_commit_flow(adapter: LocalGitAdapter) -> None:
    repo = adapter.ensure_repo(owner="abi", name="demo")
    repo_id = f"{repo.owner}/{repo.name}"
    adapter.create_branch(repo_id=repo_id, name="feat/x", from_ref="main")
    adapter.upsert_file(
        repo_id=repo_id,
        path="notes.txt",
        content="hello\n",
        message="add notes",
        branch="feat/x",
    )
    commits = adapter.list_commits(repo_id=repo_id, ref="feat/x", limit=5)
    assert commits
    assert commits[0].message == "add notes"


def test_list_commits_when_branch_name_shadows_a_real_path(
    adapter: LocalGitAdapter,
) -> None:
    """Slides branches are ``slides/<ws>/<slug>`` and the deck lives at the
    same path, so ``git log <ref>`` without ``--`` is ambiguous.
    """
    repo = adapter.ensure_repo(owner="abi", name="demo")
    repo_id = f"{repo.owner}/{repo.name}"
    branch = "slides/ws-demo/quarterly-review"
    adapter.create_branch(repo_id=repo_id, name=branch, from_ref="main")
    adapter.upsert_file(
        repo_id=repo_id,
        path=f"{branch}/deck.html",
        content="<html></html>\n",
        message="add deck",
        branch=branch,
    )
    commits = adapter.list_commits(repo_id=repo_id, ref=branch, limit=5)
    assert commits
    assert commits[0].message == "add deck"


def test_create_branch_conflict(adapter: LocalGitAdapter) -> None:
    repo = adapter.ensure_repo(owner="abi", name="demo")
    repo_id = f"{repo.owner}/{repo.name}"
    adapter.create_branch(repo_id=repo_id, name="feat/x", from_ref="main")
    with pytest.raises(BranchNameConflictError):
        adapter.create_branch(repo_id=repo_id, name="feat/x", from_ref="main")


def test_missing_repo(adapter: LocalGitAdapter) -> None:
    with pytest.raises(RepoNotFoundError):
        adapter.list_branches(repo_id="abi/missing")


def test_upsert_files_is_one_commit(adapter: LocalGitAdapter) -> None:
    repo = adapter.ensure_repo(owner="abi", name="demo")
    repo_id = f"{repo.owner}/{repo.name}"
    adapter.create_branch(repo_id=repo_id, name="slides/ws/demo", from_ref="main")
    before = adapter.list_commits(repo_id=repo_id, ref="slides/ws/demo", limit=20)
    commit = adapter.upsert_files(
        repo_id=repo_id,
        files=(
            FileWrite(path="slides/ws/demo/deck.html", content="<html></html>\n"),
            FileWrite(path="slides/ws/demo/assets/hero.png", content=b"\x89PNG"),
        ),
        message="Seed slides",
        branch="slides/ws/demo",
    )
    after = adapter.list_commits(repo_id=repo_id, ref="slides/ws/demo", limit=20)
    assert commit.message == "Seed slides"
    assert len(after) == len(before) + 1
    assert adapter.get_file(
        repo_id=repo_id, path="slides/ws/demo/deck.html", ref="slides/ws/demo"
    ).text == "<html></html>\n"
    assert (
        adapter.get_file(
            repo_id=repo_id,
            path="slides/ws/demo/assets/hero.png",
            ref="slides/ws/demo",
        ).data
        == b"\x89PNG"
    )


def test_upsert_files_deletes_in_the_same_commit(adapter: LocalGitAdapter) -> None:
    repo = adapter.ensure_repo(owner="abi", name="demo")
    repo_id = f"{repo.owner}/{repo.name}"
    branch = "apps/ws/demo"
    adapter.create_branch(repo_id=repo_id, name=branch, from_ref="main")
    adapter.upsert_files(
        repo_id=repo_id,
        files=(
            FileWrite(path="apps/ws/demo/old.js", content="x"),
            FileWrite(path="apps/ws/demo/index.html", content="<p>1</p>"),
        ),
        message="Seed",
        branch=branch,
    )
    before = adapter.list_commits(repo_id=repo_id, ref=branch, limit=20)
    adapter.upsert_files(
        repo_id=repo_id,
        files=(
            FileWrite(path="apps/ws/demo/old.js", content="", delete=True),
            FileWrite(path="apps/ws/demo/gone.js", content="", delete=True),
            FileWrite(path="apps/ws/demo/index.html", content="<p>2</p>"),
        ),
        message="Rename",
        branch=branch,
    )
    after = adapter.list_commits(repo_id=repo_id, ref=branch, limit=20)
    assert len(after) == len(before) + 1
    names = {
        e.name
        for e in adapter.list_contents(repo_id=repo_id, path="apps/ws/demo", ref=branch)
    }
    assert names == {"index.html"}


def test_delete_repo_removes_the_checkout_and_an_empty_owner(
    adapter: LocalGitAdapter, tmp_path
) -> None:
    adapter.ensure_repo(owner="abi", name="demo")
    adapter.ensure_repo(owner="team", name="one")
    adapter.ensure_repo(owner="team", name="two")

    adapter.delete_repo(repo_id="abi/demo")
    adapter.delete_repo(repo_id="team/one")

    assert [f"{r.owner}/{r.name}" for r in adapter.list_repos()] == ["team/two"]
    assert not (tmp_path / "git" / "abi").exists()
    assert (tmp_path / "git" / "team" / "two").is_dir()
    with pytest.raises(RepoNotFoundError):
        adapter.delete_repo(repo_id="abi/demo")


def test_a_write_on_a_branch_leaves_head_on_the_default_branch(
    adapter: LocalGitAdapter,
) -> None:
    adapter.ensure_repo(owner="abi", name="demo")
    adapter.create_branch(repo_id="abi/demo", name="feature", from_ref="main")
    adapter.upsert_files(
        repo_id="abi/demo",
        files=[FileWrite(path="notes/a.md", content="a\n")],
        message="On feature",
        branch="feature",
    )
    adapter.upsert_file(
        repo_id="abi/demo",
        path="notes/b.md",
        content="b\n",
        message="On feature again",
        branch="feature",
    )
    assert adapter.ensure_repo(owner="abi", name="demo").default_branch == "main"
    # A read with no ref reads the default branch, and the branch can go.
    assert "notes" not in {e.name for e in adapter.list_contents(repo_id="abi/demo")}
    adapter.delete_branch(repo_id="abi/demo", name="feature")


def test_get_diff_names_the_files_a_head_changes(adapter: LocalGitAdapter) -> None:
    adapter.ensure_repo(owner="abi", name="demo")
    base = next(
        b.commit_sha
        for b in adapter.list_branches(repo_id="abi/demo")
        if b.name == "main"
    )
    adapter.create_branch(repo_id="abi/demo", name="feature", from_ref="main")
    commit = adapter.upsert_files(
        repo_id="abi/demo",
        files=[
            FileWrite(path="a.txt", content="one\ntwo\n"),
            FileWrite(path="README.md", content="", delete=True),
        ],
        message="Change",
        branch="feature",
    )
    diff = adapter.get_diff(repo_id="abi/demo", base=base, head=commit.sha)
    files = {f.path: f for f in diff.files}
    assert set(files) == {"a.txt", "README.md"}
    assert (files["a.txt"].status, files["a.txt"].additions) == ("added", 2)
    assert files["README.md"].status == "removed"
    assert adapter.get_diff(repo_id="abi/demo", base=commit.sha, head=commit.sha).files == ()


def test_a_failed_write_also_leaves_head_on_the_default_branch(
    adapter: LocalGitAdapter,
) -> None:
    adapter.ensure_repo(owner="abi", name="demo")
    adapter.create_branch(repo_id="abi/demo", name="feature", from_ref="main")
    adapter.upsert_file(
        repo_id="abi/demo", path="a.md", content="a\n", message="a", branch="feature"
    )
    # The same content again: git has nothing to commit, so the write fails.
    with pytest.raises(SourceControlError):
        adapter.upsert_files(
            repo_id="abi/demo",
            files=[FileWrite(path="a.md", content="a\n")],
            message="again",
            branch="feature",
        )
    with pytest.raises(SourceControlError):
        adapter.upsert_file(
            repo_id="abi/demo", path="a.md", content="a\n", message="again", branch="feature"
        )
    assert adapter.ensure_repo(owner="abi", name="demo").default_branch == "main"
    assert "a.md" not in {e.name for e in adapter.list_contents(repo_id="abi/demo")}
    adapter.delete_branch(repo_id="abi/demo", name="feature")
    # The next write starts from a clean tree.
    adapter.upsert_file(
        repo_id="abi/demo", path="b.md", content="b\n", message="b", branch="main"
    )


def test_get_diff_with_an_unknown_commit_is_invalid(adapter: LocalGitAdapter) -> None:
    adapter.ensure_repo(owner="abi", name="demo")
    head = adapter.list_branches(repo_id="abi/demo")[0].commit_sha
    with pytest.raises(ValidationError):
        adapter.get_diff(repo_id="abi/demo", base=head, head="0" * 40)


def test_local_repositories_have_no_accounts(adapter: LocalGitAdapter) -> None:
    assert adapter.list_git_tokens(user_id="u") == []
    for call in (
        lambda: adapter.remove_collaborator(repo_id="o/r", username="u"),
        lambda: adapter.list_collaborators(repo_id="o/r"),
        lambda: adapter.list_forge_users(),
    ):
        with pytest.raises(NotImplementedError, match="no forge accounts"):
            call()


def test_local_repositories_need_no_git_token(adapter: LocalGitAdapter) -> None:
    minted = adapter.mint_revocable_git_token(user_id="alice")
    assert (minted.name, minted.token) == ("local", "local")
    # Nothing to revoke: a revoke does no harm, twice.
    adapter.revoke_git_token(user_id="alice", name=minted.name)
    adapter.revoke_git_token(user_id="alice", name=minted.name)


def test_upsert_file_checks_out_an_existing_branch(adapter: LocalGitAdapter) -> None:
    """``git checkout --end-of-options <branch> --`` fails on git 2.43 with
    "only one reference expected, 2 given"; the checkout must work with the
    git installed here.
    """
    repo = adapter.ensure_repo(owner="abi", name="demo")
    repo_id = f"{repo.owner}/{repo.name}"
    adapter.create_branch(repo_id=repo_id, name="feat/x", from_ref="main")

    adapter.upsert_file(
        repo_id=repo_id,
        path="notes.txt",
        content="hello\n",
        message="add notes",
        branch="feat/x",
    )

    assert adapter.get_file(repo_id=repo_id, path="notes.txt", ref="feat/x").text == (
        "hello\n"
    )
    assert not any(
        entry.name == "notes.txt"
        for entry in adapter.list_contents(repo_id=repo_id, ref="main")
    )


@pytest.mark.parametrize("branch", ["-f", "--orphan", "--detach"])
def test_checkout_refuses_a_ref_that_reads_as_an_option(
    adapter: LocalGitAdapter, tmp_path, monkeypatch, branch: str
) -> None:
    calls: list[object] = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append(a))

    with pytest.raises(ValidationError):
        adapter._checkout(tmp_path, branch, env={})

    assert calls == []


def _head(adapter: LocalGitAdapter, repo_id: str, branch: str) -> str:
    return adapter.list_commits(repo_id=repo_id, ref=branch, limit=1)[0].sha


def test_get_diff_reports_the_files_changed_between_two_commits(
    adapter: LocalGitAdapter,
) -> None:
    """A deck's history diff (``/slides/projects/{slug}/history/diff``) works on
    the local runtime, as on Forgejo: added, modified, deleted and renamed files,
    with their line counts and patch."""
    repo = adapter.ensure_repo(owner="abi", name="demo")
    repo_id = f"{repo.owner}/{repo.name}"
    branch = "slides/q3-review"
    adapter.create_branch(repo_id=repo_id, name=branch, from_ref="main")
    adapter.upsert_files(
        repo_id=repo_id,
        files=(
            FileWrite(
                path="slides/q3-review/deck.json", content='{\n  "slides": []\n}\n'
            ),
            FileWrite(path="slides/q3-review/notes.md", content="one\ntwo\n"),
            FileWrite(path="slides/q3-review/old.txt", content="gone\n"),
        ),
        message="feat(slides): create q3-review",
        branch=branch,
    )
    base = _head(adapter, repo_id, branch)
    adapter.upsert_files(
        repo_id=repo_id,
        files=(
            FileWrite(
                path="slides/q3-review/deck.json",
                content='{\n  "slides": [1]\n}\n',
            ),
            FileWrite(path="slides/q3-review/old.txt", content="", delete=True),
            FileWrite(path="slides/q3-review/project.json", content="{}\n"),
            FileWrite(path="slides/q3-review/notes.md", content="", delete=True),
            FileWrite(path="slides/q3-review/speaker.md", content="one\ntwo\n"),
        ),
        message="feat(slides): edit q3-review",
        branch=branch,
    )
    head = _head(adapter, repo_id, branch)

    diff = adapter.get_diff(repo_id=repo_id, base=base, head=head)

    by_path = {f.path: f for f in diff.files}
    assert set(by_path) == {
        "slides/q3-review/deck.json",
        "slides/q3-review/old.txt",
        "slides/q3-review/project.json",
        "slides/q3-review/speaker.md",
    }
    changed = by_path["slides/q3-review/deck.json"]
    assert (changed.status, changed.additions, changed.deletions) == ("modified", 1, 1)
    assert changed.patch and '+  "slides": [1]' in changed.patch
    assert by_path["slides/q3-review/old.txt"].status == "removed"
    assert by_path["slides/q3-review/project.json"].status == "added"
    renamed = by_path["slides/q3-review/speaker.md"]
    assert (renamed.status, renamed.old_path) == (
        "renamed",
        "slides/q3-review/notes.md",
    )
    assert adapter.get_diff(repo_id=repo_id, base=head, head=head).files == ()


def test_get_diff_refuses_what_is_not_a_commit_id(adapter: LocalGitAdapter) -> None:
    repo = adapter.ensure_repo(owner="abi", name="demo")
    repo_id = f"{repo.owner}/{repo.name}"
    head = _head(adapter, repo_id, "main")
    for bad in ("--output=/tmp/x", "main", "HEAD~1", f"{head}..{head}"):
        with pytest.raises(ValidationError):
            adapter.get_diff(repo_id=repo_id, base=bad, head=head)
    with pytest.raises(RepoNotFoundError):
        adapter.get_diff(repo_id="abi/missing", base=head, head=head)


def test_the_default_branch_stays_main_after_a_write_on_another_branch(
    adapter: LocalGitAdapter,
) -> None:
    """Each write checks its branch out: the default branch is not whatever was
    written last, or a new deck branch would start from another deck's."""
    repo = adapter.ensure_repo(owner="abi", name="demo")
    repo_id = f"{repo.owner}/{repo.name}"
    adapter.create_branch(repo_id=repo_id, name="slides/one", from_ref="main")
    adapter.upsert_file(
        repo_id=repo_id,
        path="slides/one/deck.json",
        content="{}\n",
        message="add deck",
        branch="slides/one",
    )

    (listed,) = adapter.list_repos()
    assert listed.default_branch == "main"
    assert [e.name for e in adapter.list_contents(repo_id=repo_id)] == ["README.md"]


def test_a_write_after_a_conditional_one_keeps_it(adapter: LocalGitAdapter) -> None:
    """A conditional write swaps the ref without the checkout; the checkout's
    index must not carry the old tree into the next commit."""
    adapter.ensure_repo(owner="alice", name="proj")
    adapter.upsert_file(
        repo_id="alice/proj", path="a.txt", content="a", message="a", branch="main"
    )
    adapter.upsert_files(
        repo_id="alice/proj",
        files=[FileWrite("b.txt", "b")],
        message="b",
        branch="main",
        expected_head=_head(adapter, "alice/proj", "main"),
    )

    adapter.upsert_file(
        repo_id="alice/proj", path="c.txt", content="c", message="c", branch="main"
    )

    for path, text in (("a.txt", "a"), ("b.txt", "b"), ("c.txt", "c")):
        assert adapter.get_file(repo_id="alice/proj", path=path).text == text


def test_a_conditional_write_deletes_and_keeps_the_rest(adapter: LocalGitAdapter) -> None:
    adapter.ensure_repo(owner="alice", name="proj")
    adapter.upsert_files(
        repo_id="alice/proj",
        files=[FileWrite("d/a.txt", "a"), FileWrite("d/b.bin", b"\x00\xff")],
        message="seed",
        branch="main",
    )

    adapter.upsert_files(
        repo_id="alice/proj",
        files=[FileWrite("d/a.txt", "", delete=True), FileWrite("d/c.txt", "c")],
        message="change",
        branch="main",
        expected_head=_head(adapter, "alice/proj", "main"),
    )

    listed = [e.path for e in adapter.list_contents(repo_id="alice/proj", path="d")]
    assert listed == ["d/b.bin", "d/c.txt"]
    assert adapter.get_file(repo_id="alice/proj", path="d/b.bin").data == b"\x00\xff"


def test_a_conditional_write_never_goes_through_a_committed_link(
    adapter: LocalGitAdapter, tmp_path
) -> None:
    adapter.ensure_repo(owner="alice", name="proj")
    repo = tmp_path / "git" / "alice" / "proj"
    (repo / "link").symlink_to(tmp_path)
    subprocess.run(["git", "add", "link"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "link"],
        cwd=repo,
        check=True,
    )
    for path in ("link", "link/x"):
        with pytest.raises(ValidationError):
            adapter.upsert_files(
                repo_id="alice/proj",
                files=[FileWrite(path, "x")],
                message="m",
                branch="main",
                expected_head=_head(adapter, "alice/proj", "main"),
            )
    assert not (tmp_path / "x").exists()


def test_the_service_refuses_an_expected_head_that_is_no_commit_id(
    adapter: LocalGitAdapter,
) -> None:
    adapter.ensure_repo(owner="alice", name="proj")
    service = SourceControlService(adapter)
    for bad in ("main", "HEAD~1", "--all"):
        with pytest.raises(ValidationError):
            service.upsert_files(
                repo_id="alice/proj",
                files=[FileWrite("a.txt", "a")],
                message="m",
                branch="main",
                expected_head=bad,
            )
