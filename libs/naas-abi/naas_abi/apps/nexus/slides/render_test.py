"""The deck render: sealed HTML from deck.json and a theme, placed by the specs."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest
from naas_abi.apps.nexus.slides.chrome import LOGO, box_style
from naas_abi.apps.nexus.slides.render import (
    RenderOptions,
    agenda_entries,
    render_deck_html,
    render_slides,
    stylesheet,
    sync_agenda,
)
from naas_abi.apps.nexus.slides.spec import load_catalog
from naas_abi.apps.nexus.slides.theme import Logos, css_variables, default_theme
from naas_abi.apps.nexus.slides.themes import BUILTIN_THEMES, as_theme

VALID = json.loads(
    (Path(__file__).parent / "tests" / "fixtures" / "valid_deck.json").read_text()
)
CATALOG = load_catalog()


def _sections(html: str) -> list[str]:
    return re.findall(r"<section\b.*?</section>", html, flags=re.DOTALL)


@pytest.mark.parametrize("theme", BUILTIN_THEMES)
def test_a_deck_renders_one_section_per_slide(theme: str) -> None:
    html = render_deck_html(VALID, theme)
    assert html.startswith("<!DOCTYPE html>")
    assert '<main class="deck">' in html
    sections = _sections(html)
    assert [re.search(r'data-slide-id="([^"]+)"', s).group(1) for s in sections] == [
        s["id"] for s in VALID["slides"]
    ]
    assert 'data-layout="cover"' in sections[0]


def test_the_document_is_sealed() -> None:
    """No script, nothing to fetch: images only as data: URIs."""
    html = render_deck_html(VALID, "default")
    assert "<script" not in html.lower()
    assert "<link" not in html.lower()
    assert "@import" not in html and "url(" not in html
    assert (
        re.findall(r'src="([^"]+)"', html) == []
    )  # the cover's picture is not resolved
    assert "The team at the offsite" in html  # its alt text stands in


def test_a_resolved_picture_is_shown() -> None:
    def resolve(src: str) -> str | None:
        assert src == "operations/slides/quarterly-review/assets/team.jpg"
        return "data:image/png;base64,AAAA"

    html = render_deck_html(VALID, "default", assets=resolve)
    assert (
        '<img src="data:image/png;base64,AAAA" alt="The team at the offsite">' in html
    )


def test_each_filled_slot_sits_in_its_spec_box() -> None:
    section = _sections(render_deck_html(VALID, "default"))[3]  # one-column
    for name in ("title", "lead", "body"):
        box = CATALOG["one-column"].slots[name].box
        assert f'data-slot="{name}"' in section
        assert box_style(box) in section
    assert 'data-slot="source"' not in section  # an empty optional slot is not drawn


def test_markdown_becomes_html_and_text_is_escaped() -> None:
    deck = copy.deepcopy(VALID)
    deck["slides"][3]["slots"]["title"] = "Fish & <chips>"
    html = render_deck_html(deck, "default")
    assert "Fish &amp; &lt;chips&gt;" in html
    assert "<strong>strong</strong>" in html
    assert '<a href="https://example.org/q3">dashboard</a>' in html
    assert "<li>renewals up <em>12 %</em></li>" in html


def test_sections_are_numbered_by_their_order() -> None:
    sections = _sections(render_deck_html(VALID, "default"))
    assert 'data-chrome="section-number"' in sections[2]
    assert ">01</p>" in sections[2]
    assert ">02</p>" in sections[4]


def test_the_agenda_lists_the_section_dividers() -> None:
    deck = copy.deepcopy(VALID)
    deck["slides"][1]["slots"]["items"] = ["stale", "entries", "here"]
    assert [e["text"] for e in agenda_entries(deck["slides"], CATALOG)] == [
        "Results",
        "Customers",
        "Next steps",
    ]
    agenda = _sections(render_deck_html(deck, "default"))[1]
    assert "stale" not in agenda
    assert agenda.count('class="el-entries__row"') == 3
    assert sync_agenda(deck)["slides"][1]["slots"]["items"] == [
        "Results",
        "Customers",
        "Next steps",
    ]


def test_without_sections_the_agenda_lists_its_own_entries() -> None:
    deck = {"version": 1, "theme": "default", "slides": [VALID["slides"][1]]}
    assert [e["number"] for e in agenda_entries(deck["slides"], CATALOG)] == [
        "01",
        "02",
        "03",
    ]


def test_the_chrome_follows_the_role() -> None:
    theme = default_theme().model_copy(
        update={"logos": Logos(light="data:image/svg+xml;base64,PHN2Zy8+")}
    )
    sections = _sections(
        render_deck_html(
            VALID, theme, options=RenderOptions(confidentiality="Confidential")
        )
    )
    cover, agenda = sections[0], sections[1]
    assert f'data-chrome="logo" style="{box_style(LOGO)}"' in cover
    assert 'data-chrome="slide-number"' not in cover
    assert 'data-chrome="confidentiality">Confidential<' in cover
    assert 'data-chrome="slide-number">2<' in agenda
    assert 'data-chrome="footer-logo"' in agenda


def test_an_unknown_layout_renders_an_empty_slide() -> None:
    deck = {
        "version": 1,
        "theme": "default",
        "slides": [{"id": "x", "layout": "timeline"}],
    }
    (section,) = render_slides(deck, "default")
    assert "data-unknown-layout" in section


def test_the_theme_reaches_the_page_as_its_custom_properties_only() -> None:
    html = render_deck_html(VALID, "contrast")
    for name, value in css_variables(as_theme("contrast")).items():
        assert f"{name}: {value};" in html


def test_elements_read_only_theme_roles() -> None:
    """No colour, font family or type size of an element's own: only --slide-* roles
    (and the steps derived from them)."""
    css = stylesheet()
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", css)
    for family in re.findall(r"font-family:\s*([^;]+);", css):
        assert family.strip().startswith("var(--slide-font-"), family
    for size in re.findall(r"font-size:\s*([^;]+);", css):
        assert size.strip().startswith(("var(--slide-size-", "var(--el-size-")), size
    for colour in re.findall(r"(?<![-\w])(?:color|background):\s*([^;]+);", css):
        # --el-on-scrim is one of two theme roles, ink or background, picked by the
        # render for the dark scrim of a full-bleed picture.
        assert colour.strip().startswith(
            ("var(--slide-", "var(--el-on-scrim)", "none")
        ), colour


def test_every_shape_is_square() -> None:
    """No border radius in the element bank, nor in a rendered deck: the PPTX shapes
    are rectangles."""
    css = re.sub(r"/\*.*?\*/", "", stylesheet(), flags=re.DOTALL)
    assert "radius" not in css
    html = render_deck_html(VALID, "default")
    assert not re.search(r"radius\s*:", html)
    assert " rx=" not in html


def test_a_picture_cover_sets_its_text_on_the_scrim() -> None:
    deck = {
        "version": 1,
        "theme": "default",
        "slides": [
            {
                "id": "s1",
                "layout": "cover-image",
                "slots": {
                    "title": "Platform review",
                    "subtitle": "What we build next",
                    "picture": {"src": "data:image/png;base64,AAAA", "alt": "Hills"},
                },
            }
        ],
    }
    html = render_deck_html(
        deck, "default", options=RenderOptions(confidentiality="Confidential")
    )
    (section,) = _sections(html)
    assert 'data-chrome="scrim"' in section
    assert "--el-scrim:0.61;" in section
    assert section.index('data-slot="picture"') < section.index('data-chrome="scrim"')
    assert section.index('data-chrome="scrim"') < section.index('data-slot="title"')
    assert section.count("slot--inverse") == 2
    assert "chrome-footer--inverse" in section


def test_the_scrim_is_dark_on_a_dark_theme_too() -> None:
    """On the contrast theme (light ink on a dark background) the scrim takes the
    background, the text the ink, and the logo is the dark one."""
    deck = {
        "version": 1,
        "theme": "contrast",
        "slides": [
            {
                "id": "s1",
                "layout": "cover-image",
                "slots": {
                    "title": "Platform review",
                    "picture": {"src": "data:image/png;base64,AAAA", "alt": "Hills"},
                },
            }
        ],
    }
    theme = as_theme("contrast").model_copy(
        update={
            "logos": Logos(
                light="data:image/png;base64,TElHSFQ=",
                dark="data:image/png;base64,REFSSw==",
            )
        }
    )
    (section,) = _sections(render_deck_html(deck, theme))
    assert (
        "--el-scrim-tone:var(--slide-background);--el-on-scrim:var(--slide-ink)"
        in section
    )
    assert "REFSSw==" in section and "TElHSFQ=" not in section
    (default,) = _sections(render_deck_html({**deck, "theme": "default"}, "default"))
    assert (
        "--el-scrim-tone:var(--slide-ink);--el-on-scrim:var(--slide-background)"
        in default
    )


def test_the_editor_draws_empty_slots_and_fields_where_they_sit() -> None:
    """``editing`` (the editor's preview, #2207): an empty optional slot is an empty box
    marked ``data-empty`` at its spec's position, an item's empty field too; without it
    nothing empty is drawn."""
    deck = {
        "version": 1,
        "theme": "default",
        "slides": [
            {"id": "s1", "layout": "cover", "slots": {"title": "Q3 review"}},
            {
                "id": "s2",
                "layout": "workflow",
                "slots": {
                    "title": "How we ship",
                    "steps": [
                        {"label": "Propose"},
                        {"label": "Review"},
                        {"label": "Ship"},
                    ],
                },
            },
        ],
    }
    plain = render_deck_html(deck, "default")
    assert "data-empty" not in plain
    assert 'data-slot="subtitle"' not in plain

    editing = render_deck_html(deck, "default", options=RenderOptions(editing=True))
    cover, workflow = _sections(editing)
    subtitle = re.search(r'<div[^>]*data-slot="subtitle"[^>]*>', cover).group(0)
    assert "data-empty" in subtitle
    spec = CATALOG["cover"].slots["subtitle"]
    assert box_style(spec.box) in subtitle
    assert re.search(r'data-slot="picture"[^>]*data-empty', cover)
    assert 'data-slot="title"' in cover and not re.search(
        r'data-slot="title"[^>]*data-empty', cover
    )
    # Each step's empty text is a field of its own, ready to be filled.
    assert len(re.findall(r'data-field="text"[^>]*data-empty', workflow)) == 3
    assert len(re.findall(r'data-field="label" data-fit>', workflow)) == 3
    assert re.search(r'data-slot="lead"[^>]*data-empty', workflow)


def test_the_layout_samples_show_every_layout_within_its_capacities() -> None:
    """The editor's layout gallery (#2207): one sample slide per layout, short text in
    every slot, each slide passing the schema check of the theme."""
    from naas_abi.apps.nexus.slides import contract_for_theme
    from naas_abi.apps.nexus.slides.gallery import gallery_assets, layout_samples

    contract = contract_for_theme("default")
    deck = {**layout_samples(CATALOG, contract.capacities), "theme": "default"}
    assert [s["id"] for s in deck["slides"]] == list(CATALOG)
    for slide in deck["slides"]:
        report = contract.check_schema({**deck, "slides": [slide]})
        assert report.ok, report.text()
    html = render_deck_html(deck, "default", assets=gallery_assets)
    assert len(_sections(html)) == len(CATALOG)
