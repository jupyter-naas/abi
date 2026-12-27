"""Conditional saves of a one-file project (#1301), on local git and in memory."""

from __future__ import annotations

import json

import pytest
from naas_abi.apps.nexus.apps.api.app.services.git_projects.adapters.secondary.content_saves import (
    ContentFile,
    branch_head,
    read_content,
    read_content_at,
    save_content,
    update_meta,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import (
    ProjectConflictError,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.LocalGitAdapter import (
    LocalGitAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    BranchNotFoundError,
    FileWrite,
    HeadMovedError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

FILE = ContentFile("abi/monorepo", "items/one", "items/one/content.html", "items/one/project.json")
AUTHOR = {"author_name": "Ada", "author_email": "ada@example.com"}


@pytest.fixture(params=["local_git", "in_memory"])
def sc(request, tmp_path) -> SourceControlService:
    adapter = (
        InMemoryAdapter()
        if request.param == "in_memory"
        else LocalGitAdapter(repos_root=str(tmp_path / "git"))
    )
    service = SourceControlService(adapter)
    service.ensure_repo(owner="abi", name="monorepo")
    default = service.list_branches(repo_id=FILE.repo_id)[0].name
    service.create_branch(repo_id=FILE.repo_id, name=FILE.branch, from_ref=default)
    return service


def _save(sc, content: str, base: str | None, **options):
    return save_content(sc, FILE, content, base=base, message="save", author=AUTHOR, **options)


def _rename(sc, title: str):
    return update_meta(
        sc, FILE, lambda meta: {**(meta or {}), "title": title}, message="name", author=AUTHOR
    )


def _meta(sc) -> dict:
    return json.loads(sc.get_file(repo_id=FILE.repo_id, path=FILE.meta_path, ref=FILE.branch).text)


def test_the_first_save_has_no_base_and_only_one_lands(sc) -> None:
    first = _save(sc, "one", None)
    with pytest.raises(ProjectConflictError) as refused:
        _save(sc, "two", None)
    assert refused.value.current == first.sha
    assert read_content(sc, FILE).text == "one"
    assert read_content(sc, FILE).revision == first.sha


def test_a_stale_save_changes_nothing(sc) -> None:
    opened = _save(sc, "one", None).sha
    theirs = _save(sc, "theirs", opened).sha
    with pytest.raises(ProjectConflictError):
        _save(sc, "mine", opened, meta=lambda _: {"title": "mine"})
    assert branch_head(sc, FILE) == theirs
    assert read_content_at(sc, FILE, opened) == "one"


def test_a_rename_is_no_conflict_and_is_kept(sc) -> None:
    opened = _save(sc, "one", None).sha
    _rename(sc, "Renamed")
    _save(sc, "mine", opened, meta=lambda meta: {**(meta or {}), "edited": True})
    assert read_content(sc, FILE).text == "mine"
    assert _meta(sc) == {"title": "Renamed", "edited": True}


@pytest.mark.parametrize("base", ["items/one", "", "f" * 40])
def test_a_base_that_is_no_revision_of_the_content_is_a_conflict(sc, base) -> None:
    _save(sc, "one", None)
    with pytest.raises(ProjectConflictError):
        _save(sc, "mine", base)
    assert read_content(sc, FILE).text == "one"


def test_the_extra_files_go_in_the_same_commit(sc) -> None:
    commit = _save(sc, "one", None, extra=[FileWrite("items/one/logo.svg", "<svg/>")])
    logo = sc.get_file(repo_id=FILE.repo_id, path="items/one/logo.svg", ref=commit.sha)
    assert logo.text == "<svg/>"


def test_a_settings_write_that_loses_the_race_keeps_the_content(sc) -> None:
    opened = _save(sc, "one", None).sha
    seen: list[dict | None] = []

    def change(meta):
        if not seen:
            _save(sc, "theirs", opened, meta=lambda _: {"theirs": True})
        seen.append(meta)
        return {**(meta or {}), "title": "Renamed"}

    settings, head = update_meta(sc, FILE, change, message="name", author=AUTHOR)

    assert seen == [None, {"theirs": True}]
    assert settings == {"theirs": True, "title": "Renamed"} == _meta(sc)
    assert head == branch_head(sc, FILE)
    assert read_content(sc, FILE).text == "theirs"


def test_a_settings_change_that_returns_none_commits_nothing(sc) -> None:
    head = _save(sc, "one", None).sha
    assert update_meta(sc, FILE, lambda _: None, message="name", author=AUTHOR) == (None, head)
    assert branch_head(sc, FILE) == head


def test_a_race_lost_every_time_ends_in_a_conflict(sc, monkeypatch) -> None:
    head = _save(sc, "one", None).sha

    def always_lost(**_kwargs):
        raise HeadMovedError(FILE.branch, head=head)

    monkeypatch.setattr(sc, "upsert_files", always_lost)
    with pytest.raises(ProjectConflictError):
        _save(sc, "mine", head)
    with pytest.raises(ProjectConflictError):
        _rename(sc, "x")


def test_a_missing_branch_is_not_found(sc) -> None:
    missing = ContentFile(FILE.repo_id, "items/none", FILE.path, FILE.meta_path)
    with pytest.raises(BranchNotFoundError):
        read_content(sc, missing)
