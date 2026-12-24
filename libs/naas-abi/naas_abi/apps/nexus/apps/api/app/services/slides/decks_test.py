"""A workspace's decks on the project layer: deck.json as an opaque document,
publishing, and legacy decks read-only."""

from __future__ import annotations

import json

import pytest
from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import ProjectAuthor
from naas_abi.apps.nexus.apps.api.app.services.slides.decks import (
    DECK_JSON,
    DeckDocumentError,
    DeckExistsError,
    DeckKey,
    DeckNotFoundError,
    DeckReadOnlyError,
    LegacyDeckKey,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.factory import slides_decks
from naas_abi_core.services.source_control.adapters.secondary.LocalGitAdapter import (
    LocalGitAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import FileWrite
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

ALICE = ProjectAuthor(user_id="u-1", name="Alice", email="alice@example.com")


@pytest.fixture
def sc(tmp_path) -> SourceControlService:
    service = SourceControlService(LocalGitAdapter(repos_root=str(tmp_path / "git")))
    service.ensure_repo(owner="abi", name="team")
    service.ensure_repo(owner="abi", name="monorepo")
    return service


def _decks(sc: SourceControlService):
    return slides_decks(sc, "ws-1", "abi/team", platform_repo_id="abi/monorepo")


def test_the_keys_lay_a_deck_out_like_a_module() -> None:
    key = DeckKey("q3")
    assert (key.branch, key.root, key.meta_path) == (
        "slides/q3",
        "slides/q3",
        "slides/q3/project.json",
    )
    scoped = LegacyDeckKey("q3", "ws-1")
    assert (scoped.branch, scoped.meta_path) == ("slides/ws-1/q3", "slides/ws-1/q3/project.json")
    assert LegacyDeckKey("q3").root == "slides/q3"


def test_deck_json_is_an_opaque_json_document(sc) -> None:
    decks = _decks(sc)
    deck = decks.create(
        "q3",
        files={},
        meta={"title": "Q3", "workspace_id": "ws-1"},
        message="feat(slides): create q3",
        author=ALICE,
    )
    assert decks.read_document(deck) is None  # made without deck.json
    document = {"version": 1, "anything": ["the", "contract", "decides"]}
    sha = decks.write_document(deck, document, message="feat(slides): write q3", author=ALICE)
    assert decks.get("q3").head == sha
    assert decks.read_document(decks.get("q3")) == document
    assert json.loads(
        sc.get_file(repo_id="abi/team", path="slides/q3/deck.json", ref="slides/q3").text
    )
    with pytest.raises(DeckDocumentError):
        decks.write_document(deck, ["not", "an", "object"], message="x", author=ALICE)  # type: ignore[arg-type]
    decks.commit(deck, writes={DECK_JSON: b"[1, 2]"}, message="fix: break", author=ALICE)
    with pytest.raises(DeckDocumentError):
        decks.read_document(deck)
    with pytest.raises(DeckExistsError):
        decks.create("q3", files={}, meta={}, message="feat: again", author=ALICE)
    with pytest.raises(DeckNotFoundError):
        decks.get("nope")


def test_publishing_merges_the_deck_into_the_default_branch(sc) -> None:
    decks = _decks(sc)
    deck = decks.create(
        "q3",
        files={DECK_JSON: b"{}\n"},
        meta={"title": "Q3"},
        message="feat(slides): create q3",
        author=ALICE,
    )
    decks.publish(deck, author=ALICE)
    main = sc.list_commits(repo_id="abi/team", ref="main", limit=1)[0]
    assert main.message == "feat(slides): publish q3"
    assert sc.get_file(repo_id="abi/team", path="slides/q3/deck.json", ref="main").text == "{}\n"
    # Nothing of the deck is ever under ontologies/.
    assert not [
        e for e in sc.list_contents(repo_id="abi/team", ref="main") if e.name == "ontologies"
    ]


def test_legacy_decks_are_read_only(sc) -> None:
    sc.create_branch(repo_id="abi/monorepo", name="slides/ws-1/old", from_ref="main")
    sc.upsert_files(
        repo_id="abi/monorepo",
        files=[
            FileWrite(path="slides/ws-1/old/deck.html", content="<main></main>"),
            FileWrite(path="slides/ws-1/old/project.json", content="{}"),
        ],
        message="feat(slides): create",
        branch="slides/ws-1/old",
    )
    decks = _decks(sc)
    deck = decks.get("old")
    assert (deck.legacy, deck.read_only, deck.repo_id) == (True, True, "abi/monorepo")
    assert decks.read_text(deck, "deck.html") == "<main></main>"
    with pytest.raises(DeckReadOnlyError):
        decks.commit(deck, writes={"deck.html": b"x"}, message="fix: x", author=ALICE)
    with pytest.raises(DeckReadOnlyError):
        decks.publish(deck, author=ALICE)


def test_without_a_platform_repository_there_are_no_legacy_decks(tmp_path) -> None:
    service = SourceControlService(LocalGitAdapter(repos_root=str(tmp_path / "git")))
    decks = slides_decks(service, "ws-1", None, platform_repo_id="abi/missing")
    assert decks.list() == []
    assert decks.find("old") is None
