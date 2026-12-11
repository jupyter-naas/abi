"""One branch by its exact name (``get_branch``), and the names a new branch
may not take (``new_branch_name_ok``)."""

from __future__ import annotations

import subprocess

import pytest
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.LocalGitAdapter import (
    LocalGitAdapter,
)
from naas_abi_core.services.source_control.names import new_branch_name_ok
from naas_abi_core.services.source_control.SourceControlPorts import (
    BranchNotFoundError,
    ValidationError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)


@pytest.mark.parametrize(
    "name",
    [
        "pull/1/head",
        "notes/commits",
        "for/main",
        "keep-around/x",
        "stash",
        "HEAD",
        "ORIG_HEAD",
        "FETCH_HEAD",
        "MERGE_HEAD",
        "AUTO_MERGE",
        # In any case: a case-insensitive file system (local git on macOS) reads
        # ``.git/orig_head`` as ``.git/ORIG_HEAD``.
        "head",
        "orig_head",
        "Fetch_Head",
        "auto_merge",
        "refs/heads/x",
        "heads/x",
        "tags/v1",
        "remotes/origin/x",
    ],
)
def test_a_new_branch_may_not_take_a_name_git_resolves_elsewhere(name: str) -> None:
    """git reads a short name in ``.git/<name>`` and ``refs/<name>`` before
    ``refs/heads/<name>``: such a branch would name a pull request's ref."""
    assert not new_branch_name_ok(name)
    service = SourceControlService(InMemoryAdapter())
    service.ensure_repo(owner="abi", name="demo")
    with pytest.raises(ValidationError):
        service.create_branch(repo_id="abi/demo", name=name, from_ref="main")


@pytest.mark.parametrize(
    "name",
    [
        "main",
        "feature/x",
        "changes/new-api",
        "documents/ws-1/x",
        "pulls",
        "ahead",
        "overhead",
        "head-count",
    ],
)
def test_a_new_branch_takes_any_other_name(name: str) -> None:
    assert new_branch_name_ok(name)


@pytest.fixture(params=["memory", "git"])
def service(request, tmp_path) -> SourceControlService:
    adapter = (
        InMemoryAdapter()
        if request.param == "memory"
        else LocalGitAdapter(repos_root=str(tmp_path / "git"))
    )
    sc = SourceControlService(adapter)
    sc.ensure_repo(owner="abi", name="demo")
    sc.create_branch(repo_id="abi/demo", name="feature/x", from_ref="main")
    return sc


def test_get_branch_reads_one_branch_by_its_exact_name(service) -> None:
    branch = service.get_branch(repo_id="abi/demo", name="feature/x")
    assert branch.name == "feature/x"
    assert branch.commit_sha
    for missing in ("feature", "Feature/x", "nope"):
        with pytest.raises(BranchNotFoundError):
            service.get_branch(repo_id="abi/demo", name=missing)


def test_the_local_adapter_lists_a_branch_by_its_name_when_a_tag_has_it(
    tmp_path,
) -> None:
    """``%(refname:short)`` gives ``heads/<x>`` when a tag is also ``<x>``."""
    adapter = LocalGitAdapter(repos_root=str(tmp_path / "git"))
    adapter.ensure_repo(owner="abi", name="demo")
    adapter.create_branch(repo_id="abi/demo", name="documents/ws-2/x", from_ref="main")
    path = adapter._repo_path("abi/demo")
    subprocess.run(["git", "tag", "documents/ws-2/x", "main"], cwd=path, check=True)
    names = {b.name for b in adapter.list_branches(repo_id="abi/demo")}
    assert "documents/ws-2/x" in names
    assert not any(n.startswith("heads/") for n in names)
    assert adapter.get_branch(repo_id="abi/demo", name="documents/ws-2/x").commit_sha


def test_the_local_adapter_creates_a_branch_from_the_branch_not_a_ref_of_its_name(
    tmp_path,
) -> None:
    adapter = LocalGitAdapter(repos_root=str(tmp_path / "git"))
    adapter.ensure_repo(owner="abi", name="demo")
    adapter.create_branch(repo_id="abi/demo", name="feature", from_ref="main")
    adapter.upsert_file(
        repo_id="abi/demo", path="f.txt", content="x", message="m", branch="feature"
    )
    path = adapter._repo_path("abi/demo")
    main = subprocess.run(
        ["git", "rev-parse", "refs/heads/main"],
        cwd=path,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    # A ref that git reads before refs/heads/feature: refs/feature.
    subprocess.run(["git", "update-ref", "refs/feature", main], cwd=path, check=True)
    created = adapter.create_branch(repo_id="abi/demo", name="copy", from_ref="feature")
    assert (
        created.commit_sha
        == adapter.get_branch(repo_id="abi/demo", name="feature").commit_sha
    )


# -- review round 10 -------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "0123456789abcdef0123456789abcdef01234567",
        "0123456789ABCDEF0123456789ABCDEF01234567",
        "feature/0123456789abcdef0123456789abcdef01234567",
        "a" * 64,
    ],
)
def test_a_new_branch_may_not_take_the_name_of_a_full_commit_id(name: str) -> None:
    """A branch comes before a commit of the same name (git, Forgejo's
    contents API and ``old_ref_name``): it would hide that commit."""
    assert not new_branch_name_ok(name)


@pytest.mark.parametrize("name", ["release/20261209", "cafe123", "a" * 39, "a" * 41])
def test_a_new_branch_may_take_a_short_hex_segment(name: str) -> None:
    """Short ids are not served on the shared repository; a date is a
    common segment."""
    assert new_branch_name_ok(name)


def test_the_local_adapter_reads_no_tag_as_a_branch(tmp_path) -> None:
    """``rev-parse refs/heads/<x>`` falls back to ``refs/tags/refs/heads/<x>``."""
    adapter = LocalGitAdapter(repos_root=str(tmp_path / "git"))
    adapter.ensure_repo(owner="abi", name="demo")
    path = adapter._repo_path("abi/demo")
    subprocess.run(["git", "tag", "refs/heads/ghost", "main"], cwd=path, check=True)
    with pytest.raises(BranchNotFoundError):
        adapter.get_branch(repo_id="abi/demo", name="ghost")


def test_the_in_memory_adapter_lists_commits_from_a_commit_id() -> None:
    adapter = InMemoryAdapter()
    adapter.ensure_repo(owner="abi", name="demo")
    adapter.create_branch(repo_id="abi/demo", name="feature", from_ref="main")
    commit = adapter.upsert_file(
        repo_id="abi/demo", path="f.txt", content="x", message="m", branch="feature"
    )
    listed = adapter.list_commits(repo_id="abi/demo", ref=commit.sha)
    assert [c.sha for c in listed] == [commit.sha]
