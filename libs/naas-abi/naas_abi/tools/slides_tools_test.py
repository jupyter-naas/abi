"""The Slides agent's tools: operations on deck.json through the one write path.

The tools run on a real workspace of decks (git on disk, the deck contract, a sealed
browser that measures every slide clean unless told otherwise); only the chat
boundary is replaced by ``LocalSlides``.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from langchain_core.utils.function_calling import convert_to_openai_tool
from naas_abi_core.services.agent.context import (
    agent_user_id,
    slides_active_slug,
    slides_brief,
    slides_list_calls,
    slides_research_queries,
    slides_research_required,
    slides_section_read_indexes,
    slides_writes_completed,
)

from naas_abi.apps.nexus.apps.api.app.services.slides.decks import DECK_HTML, DECK_JSON
from naas_abi.apps.nexus.slides.export_port import (
    DeckExportPort,
    DeckRef,
    set_deck_exporter,
)
from naas_abi.apps.nexus.slides.render_check import DEFAULT_CACHE
from naas_abi.apps.nexus.slides.testing import CleanBrowser
from naas_abi.tools import slides_tools as tools_module
from naas_abi.tools.slides_testing import REPO, LocalSlides
from naas_abi.tools.slides_tools import (
    _forget_active_slugs,
    bind_slides_session,
    maybe_auto_title_open_deck,
    slides_tools,
    with_article,
)


class Overflowing(CleanBrowser):
    """The body of every slide overflows its box by 30 px."""

    def evaluate(self, html: str, script: str, arg: Any = None) -> Any:
        return [
            {**s, "boxes": [{"slot": "body", "vertical": 30, "horizontal": 0}]}
            for s in super().evaluate(html, script, arg)
        ]


@pytest.fixture
def session(tmp_path):
    _forget_active_slugs()
    DEFAULT_CACHE.clear()
    local = LocalSlides(tmp_path)
    tokens = [
        (bind_slides_session, bind_slides_session(local)),
        (agent_user_id, agent_user_id.set("user-1")),
        (slides_active_slug, slides_active_slug.set(None)),
        (slides_research_required, slides_research_required.set(False)),
        (slides_research_queries, slides_research_queries.set(None)),
        (slides_writes_completed, slides_writes_completed.set([])),
        (slides_list_calls, slides_list_calls.set(0)),
        (slides_section_read_indexes, slides_section_read_indexes.set([])),
    ]
    yield local
    for var, token in reversed(tokens):
        if var is bind_slides_session:
            tools_module.slides_session.reset(token)
        else:
            var.reset(token)
    _forget_active_slugs()
    DEFAULT_CACHE.clear()


def _call(name: str, **args: Any) -> dict[str, Any]:
    tool = next(t for t in slides_tools() if t.name == name)
    return tool.invoke(args)


def _slots(**values: Any) -> str:
    return json.dumps(values)


# --- the toolset -------------------------------------------------------------------------

OPERATIONS = {
    "create_deck",
    "list_decks",
    "open_deck",
    "rename_deck",
    "list_layouts",
    "read_deck",
    "read_slide",
    "add_slide",
    "set_slots",
    "change_layout",
    "move_slide",
    "duplicate_slide",
    "delete_slide",
    "validate_deck",
    "export_deck",
    "publish_deck",
    "find_images",
    "save_image",
    "resolve_person_portrait",
}


def test_the_toolset_has_operations_and_no_html_write_tool() -> None:
    names = {tool.name for tool in slides_tools()}
    assert names == OPERATIONS
    gone = {
        "write_slides_deck",
        "write_slides_section",
        "write_slides_sections",
        "replace_in_slides_deck",
        "replace_slide_image",
        "adapt_deck_images",
        "insert_slide",
        "create_slides_project",
    }
    assert names & gone == set()
    # No argument of any tool takes HTML.
    for tool in slides_tools():
        assert not {"html", "section_html", "new", "old"} & set(tool.args), tool.name


def _closed(schema: Any, where: str) -> None:
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            assert schema.get("additionalProperties") is False, where
            assert set(schema.get("required", [])) == set(
                schema.get("properties", {})
            ), where
        assert "default" not in schema, where
        for key, value in schema.items():
            _closed(value, f"{where}.{key}")
    elif isinstance(schema, list):
        for index, value in enumerate(schema):
            _closed(value, f"{where}[{index}]")


def test_every_tool_schema_is_strict() -> None:
    """The configured Slides models (Claude, GPT through OpenAI-compatible APIs) take
    strict tool schemas: closed objects, every property required (optional ones
    nullable), no defaults, no free-form object. Slot values travel as one JSON
    string for that reason."""
    for tool in slides_tools():
        converted = convert_to_openai_tool(tool, strict=True)
        assert converted["function"]["strict"] is True
        _closed(converted["function"]["parameters"], tool.name)


# --- create, and the open deck -------------------------------------------------------------


def test_create_deck_makes_the_repo_and_one_commit_with_deck_json_only(session) -> None:
    result = _call("create_deck", title="Latest News About AI", theme=None)
    assert result["ok"] is True, result
    assert (result["slug"], result["title"]) == (
        "latest-news-about-ai",
        "Latest News About AI",
    )
    assert result["workspace_id"] == "ws-1"
    assert session.made is True
    assert session.files("latest-news-about-ai") == {DECK_JSON, "project.json"}
    decks = session.workspace().decks()
    deck = decks.get("latest-news-about-ai")
    assert decks.history(deck)[0].message == (
        "feat(slides): create latest-news-about-ai from abi/default"
    )
    assert (
        len([c for c in decks.history(deck) if "latest-news-about-ai" in c.message])
        == 1
    )
    assert session.document("latest-news-about-ai")["slides"] == [
        {"id": "s1", "layout": "cover", "slots": {"title": "Latest News About AI"}}
    ]
    assert ("CreateProject", "-") in session.asked
    # It is the open deck for the rest of the conversation (tools run in their own
    # context: the memo carries it).
    outline = _call("read_deck")
    assert outline["slug"] == "latest-news-about-ai"
    assert outline["slides"][0]["id"] == "s1"


def test_create_deck_names_the_deck_after_a_french_brief(session) -> None:
    brief = slides_brief.set("fais des slides sur les matériaux de construction")
    try:
        result = _call(
            "create_deck",
            title="fais des slides sur les matériaux de construction",
            theme=None,
        )
    finally:
        slides_brief.reset(brief)
    assert (result["title"], result["slug"]) == (
        "Matériaux de construction",
        "materiaux-de-construction",
    )
    again = _call("create_deck", title="Matériaux de construction", theme=None)
    assert again["slug"] == "materiaux-de-construction-2"


def test_a_cover_title_too_long_is_refused_with_the_report(session) -> None:
    result = _call(
        "create_deck",
        title="The complete history of European energy markets",
        theme=None,
    )
    assert result["ok"] is False
    (line,) = result["violations"]
    assert line.startswith("slide s1, slot title: ") and line.endswith(
        "characters, capacity 41"
    )
    assert "Never shrink" in result["fix"]
    assert session.made is False  # nothing was made


def test_without_an_open_deck_the_tools_say_what_to_do(session) -> None:
    result = _call("add_slide", layout="one-column", after=None, slots="{}", notes=None)
    assert result["ok"] is False
    assert "create_deck" in result["error"] and "open_deck" in result["error"]


# --- writes and their reports ------------------------------------------------------------


@pytest.fixture
def deck(session):
    created = _call("create_deck", title="Quarterly review", theme=None)
    assert created["ok"], created
    return created["slug"]


def test_a_value_over_capacity_is_refused_with_an_actionable_report(
    session, deck
) -> None:
    body = "x" * 612
    result = _call(
        "add_slide",
        layout="one-column",
        after=None,
        slots=_slots(title="Revenue", body=body),
        notes=None,
    )
    assert result["ok"] is False
    assert result["violations"] == ["slide s2, slot body: 612 characters, capacity 543"]
    assert len(session.document(deck)["slides"]) == 1  # nothing saved


def test_every_kind_of_refusal_names_the_slide_and_slot(session, deck) -> None:
    unknown = _call("add_slide", layout="mosaic", after=None, slots="{}", notes=None)
    assert "list_layouts" in unknown["error"]
    missing = _call(
        "add_slide",
        layout="one-column",
        after=None,
        slots=_slots(title="Only"),
        notes=None,
    )
    assert missing["violations"] == [
        "slide s2, slot body: required by layout one-column"
    ]
    bad_json = _call("set_slots", slide_id="s1", slots="{title: x}", notes=None)
    assert "not valid JSON" in bad_json["error"]
    html = _call(
        "set_slots", slide_id="s1", slots=_slots(title="<h1>Q3</h1>"), notes=None
    )
    assert html["ok"] is False and html["violations"][0].startswith(
        "slide s1, slot title:"
    )
    no_slide = _call("set_slots", slide_id="s9", slots=_slots(title="x"), notes=None)
    assert "its slides are s1" in no_slide["error"]


def test_a_render_that_overflows_is_refused_with_its_report(tmp_path) -> None:
    local = LocalSlides(tmp_path, Overflowing())
    token = bind_slides_session(local)
    user = agent_user_id.set("user-1")
    try:
        _forget_active_slugs()
        DEFAULT_CACHE.clear()
        local.browser = CleanBrowser()
        _call("create_deck", title="Quarterly review", theme=None)
        local.workspace().browser = Overflowing()
        result = _call(
            "add_slide",
            layout="one-column",
            after=None,
            slots=_slots(title="Revenue", body="Up in every region."),
            notes=None,
        )
    finally:
        tools_module.slides_session.reset(token)
        agent_user_id.reset(user)
        _forget_active_slugs()
        DEFAULT_CACHE.clear()
    assert result["ok"] is False
    assert result["violations"] == [
        "slide s2, slot body: text overflows its box by 30 px; shorten it or pick a roomier layout"
    ]


def test_change_layout_maps_the_values_and_reports_what_it_dropped(
    session, deck
) -> None:
    added = _call(
        "add_slide",
        layout="two-columns",
        after=None,
        slots=_slots(title="Two sides", left="Costs went up.", right="Prices held."),
        notes=None,
    )
    assert added["ok"], added
    changed = _call("change_layout", slide_id="s2", layout="one-column", slots=None)
    assert changed["ok"], changed
    assert changed["moved"] == {"left": "body"}
    assert changed["dropped"] == ["right"]
    assert "set_slots" in changed["note"]
    slide = session.document(deck)["slides"][1]
    assert (slide["id"], slide["layout"]) == ("s2", "one-column")
    assert slide["slots"] == {"title": "Two sides", "body": "Costs went up."}


def test_a_picture_and_a_cover_image_in_one_change(session, deck, monkeypatch) -> None:
    png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (1600).to_bytes(4, "big")
    png += (900).to_bytes(4, "big")
    monkeypatch.setattr(
        tools_module.slides_images,
        "_download_remote_image",
        lambda url: {
            "bytes": png,
            "filename": "ai-hills.png",
            "width": 1600,
            "height": 900,
        },
    )
    saved = _call("save_image", url="https://images.example/hills.png")
    assert saved["src"] == f"operations/slides/{deck}/assets/ai-hills.png"
    picture = {"src": saved["src"], "alt": "Green hills at dawn"}
    # cover-image needs its picture: in the same save as the layout change.
    alone = _call("change_layout", slide_id="s1", layout="cover-image", slots=None)
    assert alone["violations"] == [
        "slide s1, slot picture: required by layout cover-image"
    ]
    changed = _call(
        "change_layout",
        slide_id="s1",
        layout="cover-image",
        slots=json.dumps({"picture": picture}),
    )
    assert changed["ok"], changed
    assert session.document(deck)["slides"][0]["slots"]["picture"] == picture


def test_structure_operations_keep_ids_and_refuse_the_last_slide(session, deck) -> None:
    for title in ("Results", "Customers"):
        _call(
            "add_slide",
            layout="one-column",
            after=None,
            slots=_slots(title=title, body=f"{title} in short."),
            notes=None,
        )
    moved = _call("move_slide", slide_id="s3", after="s1")
    assert moved["ok"], moved
    assert [s["id"] for s in session.document(deck)["slides"]] == ["s1", "s3", "s2"]
    copy = _call("duplicate_slide", slide_id="s3", slots=None)
    assert copy["violations"] == [
        'slide s4, slot title: "Customers" is already the title of slide s3'
    ]
    copy = _call(
        "duplicate_slide", slide_id="s3", slots=_slots(title="Customers, again")
    )
    assert copy["ok"] and copy["slide_id"] == "s4"
    assert _call("delete_slide", slide_id="s4")["ok"]
    for slide_id in ("s2", "s3"):
        assert _call("delete_slide", slide_id=slide_id)["ok"]
    last = _call("delete_slide", slide_id="s1")
    assert last["ok"] is False and "last one" in last["error"]


def test_reads_list_layouts_and_respect_the_turn_budget(session, deck) -> None:
    layouts = _call("list_layouts")["layouts"]
    assert set(layouts) >= {"cover", "cover-image", "workflow", "org-chart", "graph"}
    assert layouts["cover"]["slots"]["title"] == "title! 41"
    assert layouts["section"]["slots"]["tab_label"] == "caption 14 (its tab label)"
    assert "4: label 18, text 63" in layouts["workflow"]["slots"]["steps"]
    assert layouts["graph"]["slots"]["arrangement"].startswith(
        "choice one of hub|chain|grid"
    )
    # It fits in one tool result the agent keeps whole (8,000 characters).
    assert len(json.dumps(layouts)) < 7_000
    assert _call("read_deck")["ok"]
    assert "already ran" in _call("read_deck")["error"]
    slide = _call("read_slide", slide_id="s1")
    assert slide["slide"]["slots"]["title"] == "Quarterly review"
    assert slide["layout_slots"]["title"]["capacity"] == 41
    assert "already read" in _call("read_slide", slide_id="s1")["error"]


def test_validate_publish_and_export(session, deck) -> None:
    assert _call("validate_deck") == {"ok": True, "slug": deck, "violations": []}
    published = _call("publish_deck")
    assert published["ok"], published
    on_main = session.sc.get_file(
        repo_id=REPO, path=f"slides/{deck}/deck.json", ref="main"
    )
    assert (
        json.loads(on_main.text or "")["slides"][0]["slots"]["title"]
        == "Quarterly review"
    )
    assert ("PublishProject", deck) in session.asked
    unavailable = _call("export_deck", format="pptx")
    assert unavailable["ok"] is False and "#2208" in unavailable["error"]

    class Stored(DeckExportPort):
        def export(self, ref: DeckRef, format: str) -> str:  # type: ignore[override]
            assert ref.actor is session.actor and ref.commit
            return f"operations/slides/{ref.slug}/{ref.slug}.{format}"

    set_deck_exporter(Stored())
    try:
        exported = _call("export_deck", format="pdf")
    finally:
        set_deck_exporter(None)
    assert exported == {
        "ok": True,
        "slug": deck,
        "format": "pdf",
        "path": f"operations/slides/{deck}/{deck}.pdf",
    }


def test_research_gate_holds_content_writes_until_a_search(
    session, deck, monkeypatch
) -> None:
    monkeypatch.setattr(
        "naas_abi.agents.slides.policy.slides_search_tool_bound", lambda: True
    )
    slides_research_required.set(True)
    blocked = _call(
        "add_slide",
        layout="one-column",
        after=None,
        slots=_slots(title="News", body="Fresh."),
        notes=None,
    )
    assert blocked["ok"] is False and "web_search" in blocked["error"]
    slides_research_queries.set(["energy news 2026"])
    assert _call(
        "add_slide",
        layout="one-column",
        after=None,
        slots=_slots(title="News", body="Fresh."),
        notes=None,
    )["ok"]


def test_an_untitled_deck_is_named_after_the_first_prompt(session) -> None:
    workspace = session.workspace()
    made = workspace.create("Untitled presentation", slug="untitled-local")
    assert made.deck.meta["title"] == "Untitled presentation"
    named = maybe_auto_title_open_deck(
        "Make a deck about the latest news in AI", "untitled-local"
    )
    assert named == "Latest news in AI"
    assert workspace.decks().get("untitled-local").meta["title"] == "Latest news in AI"
    assert (
        maybe_auto_title_open_deck("Make a deck about cats", "untitled-local") is None
    )


def test_a_write_from_a_stale_read_is_refused_not_merged(session, deck) -> None:
    """The editor saved between the agent's read and its write: the write is refused
    with the deck's current version, never merged over it."""
    from naas_abi.apps.nexus.slides.operations import set_slots

    workspace = session.workspace()
    stale = workspace.decks().get(deck)
    base = stale.head
    document = session.document(deck)
    workspace.save(
        stale,
        set_slots(document, "s1", {"title": "Editor's title"}),
        message="fix: editor",
        base=base,
    )
    result = tools_module._run(
        lambda: workspace.save(
            workspace.decks().get(deck),
            set_slots(document, "s1", {"title": "Agent's title"}),
            message="fix: agent",
            base=base,
        )
    )
    assert result["ok"] is False and result["conflict"] is True
    assert result["current"] != base
    assert session.document(deck)["slides"][0]["slots"]["title"] == "Editor's title"
    assert DECK_HTML not in session.files(deck)


@pytest.mark.parametrize(
    ("layout", "phrase"),
    [
        ("agenda", "an agenda"),
        ("org-chart", "an org-chart"),
        ("one-column", "a one-column"),
        ("cover", "a cover"),
        ("key-figures", "a key-figures"),
        ("Image", "an Image"),
        ("user-story", "a user-story"),
    ],
)
def test_with_article_follows_the_first_sound(layout: str, phrase: str) -> None:
    assert with_article(layout) == phrase


def test_the_commit_of_an_added_slide_reads_as_english(session, deck) -> None:
    added = _call(
        "add_slide",
        layout="section",
        after=None,
        slots=_slots(title="Results"),
        notes=None,
    )
    assert added["ok"], added
    added = _call(
        "add_slide",
        layout="agenda",
        after="s1",
        slots=_slots(title="Agenda"),
        notes=None,
    )
    assert added["ok"], added
    decks = session.workspace().decks()
    messages = [c.message for c in decks.history(decks.get(deck))]
    assert "feat(slides): add an agenda slide" in messages
    assert "feat(slides): add a section slide" in messages
