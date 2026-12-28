"""The write path across API replicas: two processes, each with its own source
control service on one local git repository and no lock in common, save the same
deck on the same base. Exactly one commit lands; the other is refused with the
409 ``{message, base, conflict}``, whatever the timing."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import ProjectAuthor
from naas_abi.apps.nexus.apps.api.app.services.slides.decks import DeckConflictError
from naas_abi.apps.nexus.apps.api.app.services.slides.workspace import RENDER_STAMP
from naas_abi.apps.nexus.slides.render_check import DEFAULT_CACHE
from naas_abi.apps.nexus.slides.testing import _SLIDE, CleanBrowser
from naas_abi.apps.nexus.slides.themes import as_theme
from naas_abi.tools.slides_testing import LocalSlides

# One API replica: its own LocalSlides (source control service, decks, write path)
# on the shared repository. It reads the deck, then waits, inside the commit
# (``upsert_files``), until both replicas are there, so the two compare-and-commit
# windows overlap; then saves on ``base``.
_REPLICA = textwrap.dedent(
    """
    import json, sys, time
    from pathlib import Path

    from naas_abi.tools.slides_testing import LocalSlides
    from naas_abi.apps.nexus.apps.api.app.services.slides.decks import DeckConflictError
    from naas_abi_core.services.source_control.SourceControlService import (
        SourceControlService,
    )

    root, slug, base, title, ready, go = sys.argv[1:7]
    commit = SourceControlService.upsert_files

    def upsert_files(self, **kwargs):
        Path(ready).touch()
        deadline = time.monotonic() + 60
        while not Path(go).exists() and time.monotonic() < deadline:
            time.sleep(0.001)
        return commit(self, **kwargs)

    SourceControlService.upsert_files = upsert_files
    session = LocalSlides(Path(root))
    session.made = True  # the workspace's repository exists
    workspace = session.workspace()
    deck = workspace.get(slug)
    document = workspace.document(deck)
    document["slides"][0]["slots"]["title"] = title
    try:
        saved = workspace.save(deck, document, message=f"edit {title}", base=base)
    except DeckConflictError as exc:
        from naas_abi.apps.nexus.apps.api.app.services.slides.adapters.primary.slides__primary_adapter__FastAPI import (
            _deck_http_error,
        )

        answer = _deck_http_error(exc)
        print(json.dumps({"status": answer.status_code, "detail": answer.detail}))
    else:
        print(json.dumps({"status": 200, "commit_sha": saved.commit_sha}))
    """
)


def test_two_replicas_saving_on_one_base_land_once(tmp_path: Path) -> None:
    session = LocalSlides(tmp_path)
    created = session.workspace().create("Quarterly review")
    slug, base = created.deck.slug, created.commit_sha
    script = tmp_path / "replica.py"
    script.write_text(_REPLICA, encoding="utf-8")
    go = tmp_path / "go"
    replicas = []
    for name in ("Plan A", "Plan B"):
        ready = tmp_path / f"ready-{name[-1]}"
        process = subprocess.Popen(
            [sys.executable, str(script), str(tmp_path), slug, base, name, str(ready), str(go)],
            cwd=tmp_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        replicas.append((process, ready))
    try:
        deadline = time.monotonic() + 120
        while not all(ready.exists() for _, ready in replicas):
            assert all(p.poll() is None for p, _ in replicas), [
                p.communicate()[1][-2000:] for p, _ in replicas if p.poll() is not None
            ]
            assert time.monotonic() < deadline, "the replicas did not reach the commit"
            time.sleep(0.01)
        go.touch()  # both are inside the commit, on the same base
        outputs = []
        for process, _ in replicas:
            out, err = process.communicate(timeout=120)
            assert process.returncode == 0, err[-2000:]
            outputs.append(json.loads(out.strip().splitlines()[-1]))
    finally:
        for process, _ in replicas:
            if process.poll() is None:
                process.kill()

    landed = [o for o in outputs if o["status"] == 200]
    refused = [o for o in outputs if o["status"] == 409]
    assert len(landed) == 1 and len(refused) == 1, outputs
    head = landed[0]["commit_sha"]
    detail = refused[0]["detail"]
    assert detail["conflict"] is True and detail["base"] == head and detail["message"]

    decks = session.workspace().decks()
    deck = decks.get(slug)
    assert deck.head == head
    assert [c.sha for c in decks.history(deck, limit=2)] == [head, base]
    title = decks.read_document(deck)["slides"][0]["slots"]["title"]
    assert title in ("Plan A", "Plan B")


# --- the render check of a save measures what its base was not measured on (#2201) ----

_SLIDES = (
    {"layout": "one-column", "slots": {"title": "Plan", "body": "Ship it."}},
    {"layout": "closing", "slots": {"title": "Thanks"}},
)


def _measured(browser: CleanBrowser) -> list[str]:
    """The slides the render check showed Chromium, in order."""
    return [slide for html in browser.documents for slide, _ in _SLIDE.findall(html)]


def _edit_and_save(session: LocalSlides, slug: str, title: str) -> None:
    DEFAULT_CACHE.clear()  # what the process measured before is not the question here
    session.browser.documents.clear()
    workspace = session.workspace()
    deck = workspace.get(slug)
    document = workspace.document(deck)
    document["slides"][0]["slots"]["title"] = title
    workspace.save(deck, document, message=f"edit {title}")


def test_a_save_on_a_base_checked_here_measures_only_what_changed(tmp_path: Path) -> None:
    session = LocalSlides(tmp_path)
    slug = session.workspace().create("Review", slides=_SLIDES).deck.slug
    _edit_and_save(session, slug, "Review, again")
    assert _measured(session.browser) == ["s1"]
    stamp = session.workspace().get(slug).meta[RENDER_STAMP]
    assert set(stamp) == {"deck", "measurement", "layouts"}
    _edit_and_save(session, slug, "Review, once more")
    assert _measured(session.browser) == ["s1"]


def test_after_a_change_of_the_theme_s_fonts_or_sizes_the_whole_deck_is_measured(
    tmp_path: Path,
) -> None:
    """The base was measured on the theme of then: its unchanged slides were never
    measured on today's fonts and sizes (a branding change, or a template on another
    theme)."""
    session = LocalSlides(tmp_path)
    slug = session.workspace().create("Review", slides=_SLIDES).deck.slug
    session.workspace().theme = as_theme("contrast")
    _edit_and_save(session, slug, "Review, again")
    assert _measured(session.browser) == ["s1", "s2", "s3"]
    # Saved through the write path on that theme: the next save trusts it again.
    _edit_and_save(session, slug, "Review, once more")
    assert _measured(session.browser) == ["s1"]


def test_a_deck_committed_outside_the_write_path_is_measured_whole(tmp_path: Path) -> None:
    """A ``deck.json`` committed from the Code section, a script or git was never checked."""
    session = LocalSlides(tmp_path)
    slug = session.workspace().create("Review", slides=_SLIDES).deck.slug
    decks = session.workspace().decks()
    deck = decks.get(slug)
    document = decks.read_document(deck)
    document["slides"][2]["slots"]["title"] = "A closing edited in the Code section"
    decks.write_document(
        deck,
        document,
        message="edit deck.json by hand",
        author=ProjectAuthor(user_id="user-1", name="Ada", email="ada@example.com"),
    )
    _edit_and_save(session, slug, "Review, again")
    assert _measured(session.browser) == ["s1", "s2", "s3"]


def test_the_stamp_follows_the_deck_the_theme_s_measurements_and_the_layouts(
    tmp_path: Path,
) -> None:
    import shutil

    from naas_abi.apps.nexus.slides.render_check import _layouts_digest, measurement_stamp
    from naas_abi.apps.nexus.slides.spec import LAYOUTS_DIR

    deck = {"version": 1, "slides": [{"id": "s1", "layout": "cover", "slots": {"title": "T"}}]}
    stamp = measurement_stamp(deck, "default", (LAYOUTS_DIR,))
    assert measurement_stamp(json.loads(json.dumps(deck)), "default", (LAYOUTS_DIR,)) == stamp
    other = {**deck, "slides": [{**deck["slides"][0], "slots": {"title": "U"}}]}
    assert measurement_stamp(other, "default", (LAYOUTS_DIR,))["deck"] != stamp["deck"]
    assert (
        measurement_stamp(deck, "contrast", (LAYOUTS_DIR,))["measurement"] != (stamp["measurement"])
    )
    layouts = tmp_path / "layouts"
    shutil.copytree(LAYOUTS_DIR, layouts)
    assert measurement_stamp(deck, "default", (layouts,)) == stamp
    (layouts / "cover" / "capacities" / "default.json").write_text("{}", encoding="utf-8")
    assert measurement_stamp(deck, "default", (layouts,)) == stamp  # level 1's, not this
    spec = layouts / "cover" / "slide.html"
    spec.write_text(spec.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    _layouts_digest.cache_clear()  # layouts are read once per process
    assert measurement_stamp(deck, "default", (layouts,))["layouts"] != stamp["layouts"]


def test_a_rename_on_a_deck_that_moved_is_refused_and_keeps_the_other_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The agent's ``rename_deck`` writes ``project.json`` on the head it read: a
    metadata write that landed in between is never overwritten."""
    session = LocalSlides(tmp_path)
    workspace = session.workspace()
    slug = workspace.create("Review").deck.slug
    stale = workspace.get(slug)
    other = workspace.decks().get(slug)
    workspace.decks().commit(
        other,
        writes={},
        meta={**other.meta, "theme": "contrast"},
        message="chore(slides): another write",
        author=ProjectAuthor(user_id="user-1", name="Ada", email="ada@example.com"),
    )
    monkeypatch.setattr(workspace, "get", lambda slug, action="GetProject": stale)
    with pytest.raises(DeckConflictError):
        workspace.rename(slug, "Renamed")
    monkeypatch.undo()
    assert workspace.get(slug).meta["theme"] == "contrast"
    assert workspace.get(slug).meta["title"] == "Review"
    assert workspace.rename(slug, "Renamed").meta["title"] == "Renamed"
    assert workspace.get(slug).meta["theme"] == "contrast"
