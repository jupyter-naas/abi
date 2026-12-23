"""The native PPTX: each slide on its layout, each slot in its placeholder, runs on
theme fonts and scheme colours only, square shapes, alt text, reading order."""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from typing import Any

import pytest
from naas_abi.apps.nexus.slides.export.runs import block_paragraphs
from naas_abi.apps.nexus.slides.export.testing import png_assets
from naas_abi.apps.nexus.slides.export.writer import deck_to_pptx, slide_contexts
from naas_abi.apps.nexus.slides.gallery import stress_deck
from naas_abi.apps.nexus.slides.markdown import plain_text
from naas_abi.apps.nexus.slides.render import RenderOptions, agenda_entries, sync_agenda
from naas_abi.apps.nexus.slides.spec import STRUCTURED_KINDS, SlotKind, load_catalog
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

THEMES = ("default", "contrast")


def _deck(theme: str) -> dict[str, Any]:
    return stress_deck(theme, shape="mixed")


@pytest.fixture(scope="module", params=THEMES)
def exported(
    request: pytest.FixtureRequest,
) -> tuple[dict[str, Any], Presentation, bytes]:
    deck = _deck(request.param)
    data = deck_to_pptx(
        deck,
        request.param,
        assets=png_assets,
        options=RenderOptions(confidentiality="Confidential"),
    )
    return deck, Presentation(io.BytesIO(data)), data


def _text(shape: Any) -> str:
    return " ".join(shape.text_frame.text.replace("\x0b", " ").split())


def _expected(kind: SlotKind, value: Any) -> str:
    if kind is SlotKind.TEXT:
        return " ".join(
            "".join(run.text for run in paragraph.runs)
            for paragraph in block_paragraphs(value)
        )
    if kind is SlotKind.BULLETS:
        return " ".join(plain_text(str(item)) for item in value)
    return plain_text(str(value))


def test_each_slide_is_on_its_layout_with_every_slot_in_its_placeholder(
    exported: Any,
) -> None:
    deck, prs, _ = exported
    catalog = load_catalog()
    slides = deck["slides"]
    assert len(prs.slides) == len(slides)
    agenda = agenda_entries(slides, catalog)
    for slide, page in zip(slides, prs.slides, strict=True):
        spec = catalog[slide["layout"]]
        assert page.slide_layout.name == spec.pptx_layout, slide["id"]
        placeholders = {ph.placeholder_format.idx: ph for ph in page.placeholders}
        for name, slot in spec.slots.items():
            value = slide["slots"].get(name)
            if slot.pptx is None or not value:
                continue
            assert slot.pptx.idx in placeholders, (slide["id"], name)
            ph = placeholders[slot.pptx.idx]
            if slot.kind is SlotKind.IMAGE:
                assert ph.shape_type == MSO_SHAPE_TYPE.PLACEHOLDER and hasattr(
                    ph, "image"
                ), (slide["id"], name)
                assert ph._element.nvPicPr.cNvPr.get("descr") == value["alt"]
            elif spec.entries_slot == name:
                assert _text(ph) == " ".join(
                    f"{e['number']} {e['text']}" for e in agenda
                )
            else:
                assert _text(ph) == " ".join(_expected(slot.kind, value).split()), (
                    slide["id"],
                    name,
                )


def test_structured_slots_are_native_shapes_and_links(exported: Any) -> None:
    deck, prs, _ = exported
    catalog = load_catalog()
    for slide, page in zip(deck["slides"], prs.slides, strict=True):
        spec = catalog[slide["layout"]]
        for name, slot in spec.slots.items():
            if slot.kind not in STRUCTURED_KINDS:
                continue
            label = name.replace("_", " ").capitalize()
            boxes = [
                s
                for s in page.shapes
                if re.fullmatch(rf"{label} [\d.]+|{label} root", s.name)
            ]
            assert boxes, (slide["id"], name)
            links = [s for s in page.shapes if s.name.startswith(f"{label} link")]
            if spec.id == "workflow":
                assert links and all("tailEnd" in s._element.xml for s in links)
            else:
                assert all("tailEnd" not in s._element.xml for s in links)


def test_text_and_shapes_use_theme_fonts_and_scheme_colours_only(exported: Any) -> None:
    """So that a new font or colour in PowerPoint's theme restyles the whole deck."""
    _, _, data = exported
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in archive.namelist():
            if not re.match(
                r"ppt/(slides|slideLayouts|slideMasters)/[^/]+\.xml$", name
            ):
                continue
            xml = archive.read(name).decode()
            for hard in ("srgbClr", "sysClr", "scrgbClr", "prstClr", "hslClr"):
                assert hard not in xml, (name, hard)
            assert set(re.findall(r'typeface="([^"]*)"', xml)) <= {
                "+mj-lt",
                "+mj-ea",
                "+mj-cs",
                "+mn-lt",
                "+mn-ea",
                "+mn-cs",
            }, name
            # Every shape is square: no rounded rectangle, no preset but these.
            assert set(re.findall(r'prst="([^"]+)"', xml)) <= {
                "rect",
                "straightConnector1",
                "solid",
            }, name


def test_pictures_have_alt_text_and_shapes_follow_the_slot_order(exported: Any) -> None:
    deck, prs, _ = exported
    catalog = load_catalog()
    for slide, page in zip(deck["slides"], prs.slides, strict=True):
        for shape in page.shapes:
            if (
                shape.shape_type == MSO_SHAPE_TYPE.PICTURE
                or getattr(shape, "image", None) is not None
            ):
                assert shape._element.xpath("./p:nvPicPr/p:cNvPr/@descr")[0], (
                    slide["id"],
                    shape.name,
                )
        spec = catalog[slide["layout"]]
        order = [
            s.placeholder_format.idx
            for s in page.shapes
            if s.is_placeholder and not 10 <= s.placeholder_format.idx <= 12
        ]
        expected = [
            slot.pptx.idx
            for name, slot in spec.slots.items()
            if slot.pptx is not None and slot.pptx.idx in order
        ]
        assert order == expected, slide["id"]


def test_the_footer_and_the_slide_number_fill_the_footer_placeholders(
    exported: Any,
) -> None:
    deck, prs, _ = exported
    catalog = load_catalog()
    for number, (slide, page) in enumerate(
        zip(deck["slides"], prs.slides, strict=True), start=1
    ):
        found = {ph.placeholder_format.idx: ph for ph in page.placeholders}
        assert _text(found[11]) == "Confidential"
        role = catalog[slide["layout"]].role.value
        if role in ("cover", "closing"):
            assert 12 not in found
        else:
            assert 'type="slidenum"' in found[12]._element.xml
            assert _text(found[12]) == str(number)


def test_links_are_hyperlinks_and_bullets_are_levels() -> None:
    deck = {
        "version": 1,
        "theme": "default",
        "slides": [
            {
                "id": "s1",
                "layout": "one-column",
                "slots": {
                    "title": "A **bold** title",
                    "body": "See [the notes](https://example.org/notes).\n\n- first\n- *second*",
                },
                "notes": "Say it slowly.",
            }
        ],
    }
    prs = Presentation(io.BytesIO(deck_to_pptx(deck, "default")))
    page = prs.slides[0]
    body = page.placeholders[1]
    paragraphs = body.text_frame.paragraphs
    assert [p.level for p in paragraphs] == [0, 1, 1]
    link = paragraphs[0].runs[1]
    assert (
        link.text == "the notes"
        and link.hyperlink.address == "https://example.org/notes"
    )
    assert paragraphs[2].runs[0].font.italic is True
    assert page.placeholders[0].text_frame.paragraphs[0].runs[1].font.bold is True
    assert page.notes_slide.notes_text_frame.text == "Say it slowly."


def test_contexts_follow_the_render() -> None:
    catalog = load_catalog()
    deck = sync_agenda(
        {
            "version": 1,
            "theme": "default",
            "slides": [
                {"id": "c", "layout": "cover", "slots": {"title": "T"}},
                {"id": "s1", "layout": "section", "slots": {"title": "One"}},
                {"id": "x", "layout": "frame", "slots": {"title": "X"}},
                {
                    "id": "s2",
                    "layout": "section",
                    "slots": {"title": "Two", "tab_label": "2"},
                },
                {"id": "y", "layout": "frame", "slots": {"title": "Y"}},
            ],
        },
        catalog,
    )
    contexts = slide_contexts(deck["slides"], catalog)
    assert [c.number for c in contexts] == [1, 2, 3, 4, 5]
    assert [c.section_number for c in contexts] == [None, "01", None, "02", None]
    assert [c.active for c in contexts if c.tabs] == [0, 1]
    assert [t["label"] for t in contexts[2].tabs] == ["One", "2"]


def test_the_package_round_trips() -> None:
    data = deck_to_pptx(_deck("default"), "default", assets=png_assets)
    prs = Presentation(io.BytesIO(data))
    out = io.BytesIO()
    prs.save(out)
    again = Presentation(io.BytesIO(out.getvalue()))
    assert len(again.slides) == len(prs.slides)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.testzip() is None
        names = set(archive.namelist())
        types = archive.read("[Content_Types].xml").decode()
        for name in names:
            if (
                name.endswith(".xml")
                and not name.startswith("[")
                and "_rels" not in name
            ):
                assert f'PartName="/{name}"' in types, name
        # Every part parses, every internal relationship lands on a part, and each
        # slide's shape ids are unique: what PowerPoint repairs otherwise.
        from lxml import etree

        for name in names:
            if not name.endswith((".xml", ".rels")):
                continue
            root = etree.fromstring(archive.read(name))
            if name.endswith(".rels"):
                base = posixpath.dirname(posixpath.dirname(name))
                for rel in root:
                    if rel.get("TargetMode") == "External":
                        continue
                    target = rel.get("Target")
                    part = (
                        target.lstrip("/")
                        if target.startswith("/")
                        else posixpath.normpath(posixpath.join(base, target))
                    )
                    assert part in names, (name, target)
            elif re.fullmatch(r"ppt/slides/slide\d+\.xml", name):
                ids = [
                    e.get("id")
                    for e in root.iter(
                        "{http://schemas.openxmlformats.org/presentationml/2006/main}cNvPr"
                    )
                ]
                assert len(ids) == len(set(ids)), name
