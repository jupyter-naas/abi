"""The shared git-backed project layer on a real git repository (local git)."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass

import pytest
from naas_abi.apps.nexus.apps.api.app.services.git_projects.adapters.secondary.source_control import (  # noqa: E501
    GitProjectRepository,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import (
    ProjectAuthor,
    ProjectConflictError,
    ProjectExistsError,
    ProjectNotFoundError,
)
from naas_abi_core.services.source_control.adapters.secondary.LocalGitAdapter import (
    LocalGitAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

ALICE = ProjectAuthor(user_id="u-1", name="Alice", email="alice@example.com")


@dataclass(frozen=True)
class Key:
    slug: str

    @property
    def branch(self) -> str:
        return f"things/{self.slug}"

    @property
    def root(self) -> str:
        return f"things/{self.slug}"

    @property
    def meta_path(self) -> str:
        return f"{self.root}/project.json"


@pytest.fixture
def repo(tmp_path) -> GitProjectRepository[Key]:
    sc = SourceControlService(LocalGitAdapter(repos_root=str(tmp_path / "git")))
    sc.ensure_repo(owner="abi", name="team")
    return GitProjectRepository(sc, "abi/team", branch_prefix=lambda _ws: "things/")


def _seed(repo: GitProjectRepository[Key], key: Key) -> str:
    repo.create(key)
    return repo.commit(
        key,
        writes={"doc.json": b'{"a": 1}\n', "parts/one.md": b"one\n"},
        deletes=[],
        meta={"title": "One"},
        message="feat: create",
        author=ALICE,
    )


def test_a_project_is_its_branch_and_its_directory(repo) -> None:
    key = Key("one")
    _seed(repo, key)
    with pytest.raises(ProjectExistsError):
        repo.create(key)
    assert [slug for slug, _ in repo.list_projects("ws-1")] == ["one"]
    assert repo.read_meta(key) == {"title": "One"}
    assert repo.read_file(key, "doc.json") == b'{"a": 1}\n'
    assert repo.read_file(key, "nope.json") is None
    assert {(e.name, e.path, e.type) for e in repo.list_dir(key)} == {
        ("doc.json", "doc.json", "file"),
        ("parts", "parts", "dir"),
        ("project.json", "project.json", "file"),
    }
    assert [e.path for e in repo.list_dir(key, "parts")] == ["parts/one.md"]
    assert repo.list_dir(key, "missing") == []
    assert set(repo.read_files(key)) == {"doc.json", "parts/one.md", "project.json"}
    with pytest.raises(ProjectNotFoundError):
        repo.read_files(Key("missing"))


def test_a_diff_reports_only_the_projects_own_files(repo) -> None:
    one, two = Key("one"), Key("two")
    base = _seed(repo, one)
    _seed(repo, two)
    head = repo.commit(
        one,
        writes={"doc.json": b'{"a": 2}\n'},
        deletes=["parts/one.md"],
        meta=None,
        message="fix: edit",
        author=ALICE,
    )
    changes = {c.path: c.status for c in repo.diff(one, base, head)}
    assert changes == {"things/one/doc.json": "modified", "things/one/parts/one.md": "removed"}
    assert repo.diff(one, head, head) == []
    # Another project's commits are not this project's changes.
    other = repo.head(two)
    assert other is not None
    assert repo.diff(two, base, head) == []
    assert [c.message for c in repo.history(one)][:2] == ["fix: edit", "feat: create"]


def test_publishing_brings_the_project_onto_the_default_branch(repo) -> None:
    key = Key("one")
    _seed(repo, key)
    published = repo.publish(key, message="feat: publish one", author=ALICE)
    main = repo.sc.list_commits(repo_id="abi/team", ref="main", limit=1)[0]
    assert published == main.sha
    assert main.message == "feat: publish one"
    assert repo.read_file_at("things/one/doc.json", "main") == b'{"a": 1}\n'

    repo.commit(
        key,
        writes={},
        deletes=["parts/one.md"],
        meta=None,
        message="refactor: drop a part",
        author=ALICE,
    )
    repo.publish(key, message="feat: publish one again", author=ALICE)
    assert repo.read_file_at("things/one/parts/one.md", "main") is None
    # Nothing new: no empty commit.
    again = repo.publish(key, message="feat: nothing", author=ALICE)
    assert again == repo.sc.list_commits(repo_id="abi/team", ref="main", limit=1)[0].sha
    assert repo.sc.list_commits(repo_id="abi/team", ref="main", limit=1)[0].message != (
        "feat: nothing"
    )


def test_what_was_published_is_read_from_the_default_branch_only(repo) -> None:
    one, two = Key("one"), Key("two")
    _seed(repo, one)
    _seed(repo, two)
    repo.publish(one, message="feat: publish one", author=ALICE)

    # Only the default branch, only the directories asked, by repository path.
    assert repo.read_published(["things"]) == {
        "things/one/doc.json": b'{"a": 1}\n',
        "things/one/parts/one.md": b"one\n",
        "things/one/project.json": repo.read_file_at("things/one/project.json", "main"),
    }
    assert repo.read_published(["things/one/parts", "missing"]) == {
        "things/one/parts/one.md": b"one\n"
    }
    assert repo.read_published([]) == {}


def test_a_commit_on_a_base_lands_only_while_the_branch_is_there(repo) -> None:
    key = Key("one")
    base = _seed(repo, key)

    def write(text: bytes, on: str) -> str:
        return repo.commit(
            key,
            writes={"doc.json": text},
            deletes=[],
            meta=None,
            message="feat: edit",
            author=ALICE,
            base=on,
        )

    first = write(b"first\n", base)
    with pytest.raises(ProjectConflictError) as refused:
        write(b"second\n", base)

    assert (refused.value.base, refused.value.current) == (base, first)
    assert repo.head(key) == first
    assert repo.read_file(key, "doc.json") == b"first\n"
    assert write(b"third\n", first) == repo.head(key)


def test_a_submodule_of_a_project_is_no_file_of_it(repo, tmp_path) -> None:
    key = Key("one")
    _seed(repo, key)

    def git(*args: str, folder) -> None:
        who = ("-c", "user.name=Ada", "-c", "user.email=ada@example.com")
        subprocess.run(["git", *who, *args], cwd=folder, check=True, capture_output=True)

    clone = tmp_path / "clone"
    git(
        "clone",
        "-q",
        "-b",
        key.branch,
        str(tmp_path / "git" / "abi" / "team"),
        str(clone),
        folder=tmp_path,
    )
    git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},{key.root}/lib", folder=clone)
    git("commit", "-qm", "chore: a submodule", folder=clone)
    git("push", "-q", "origin", f"HEAD:refs/heads/{key.branch}-lib", folder=clone)

    files = repo._read_tree(key.root, f"{key.branch}-lib", missing=None)
    assert files == repo.read_files(key)
    assert files["doc.json"] == b'{"a": 1}\n'
