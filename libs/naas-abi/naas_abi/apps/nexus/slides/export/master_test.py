"""The PPTX master: generated, current, small; one slide layout per spec with its
placeholders; theme fonts and scheme colours only."""

from __future__ import annotations

import io
import re

from naas_abi.apps.nexus.slides.chrome import PPTX_FOOTER_PLACEHOLDERS
from naas_abi.apps.nexus.slides.export.master import (
    BASE_PPTX,
    EMU_PER_PX,
    OFFICE_DEFAULTS,
    base_is_current,
    master_parts,
    read_parts,
    themed_package,
)
from naas_abi.apps.nexus.slides.spec import LayoutRole, load_catalog
from naas_abi.apps.nexus.slides.themes import as_theme
from pptx import Presentation
from pptx.util import Emu

# Keep the master far under the package-size budget (10 MiB per file).
MAX_BASE_BYTES = 100_000


def test_base_pptx_is_generated_and_current() -> None:
    assert base_is_current(), (
        "export/base.pptx is stale: run `python -m naas_abi.apps.nexus.slides.generate`"
    )
    assert BASE_PPTX.stat().st_size < MAX_BASE_BYTES
    # Reproducible: the same bytes from the same specs.
    assert master_parts() == master_parts()


def test_one_slide_layout_per_spec_with_the_office_defaults() -> None:
    catalog = load_catalog()
    prs = Presentation(str(BASE_PPTX))
    assert (Emu(prs.slide_width), Emu(prs.slide_height)) == (
        1280 * EMU_PER_PX,
        720 * EMU_PER_PX,
    )
    names = [layout.name for layout in prs.slide_layouts]
    assert names[0] == "Title Slide"
    assert sorted(names) == sorted(
        [spec.pptx_layout for spec in catalog.values()] + list(OFFICE_DEFAULTS)
    )
    assert len(names) == len(catalog) + len(OFFICE_DEFAULTS)


def test_each_slot_is_a_placeholder_of_its_type_and_idx_at_its_box() -> None:
    catalog = load_catalog()
    layouts = {
        layout.name: layout for layout in Presentation(str(BASE_PPTX)).slide_layouts
    }
    for spec in catalog.values():
        layout = layouts[spec.pptx_layout]
        placeholders = {ph.placeholder_format.idx: ph for ph in layout.placeholders}
        for name, slot in spec.slots.items():
            if slot.pptx is None:
                continue
            ph = placeholders[slot.pptx.idx]
            assert ph._element.ph_type is not None, (spec.id, name)
            assert ph.left // EMU_PER_PX in range(slot.box.x - 12, slot.box.x + 1), (
                spec.id,
                name,
            )
            assert ph.top == slot.box.y * EMU_PER_PX, (spec.id, name)
            assert ph.height == slot.box.h * EMU_PER_PX, (spec.id, name)
            assert (
                slot.box.w * EMU_PER_PX <= ph.width <= slot.box.w * EMU_PER_PX * 1.021
            )
        # The footer, date and slide number, on every layout.
        assert set(PPTX_FOOTER_PLACEHOLDERS.values()) <= set(placeholders), spec.id
        hides = layout._element.get("showMasterSp") == "0"
        assert hides == (spec.role in (LayoutRole.COVER, LayoutRole.CLOSING)), spec.id


def test_the_master_has_the_footer_placeholders() -> None:
    master = Presentation(str(BASE_PPTX)).slide_master
    idx = {ph.placeholder_format.idx for ph in master.placeholders}
    assert set(PPTX_FOOTER_PLACEHOLDERS.values()) <= idx


def test_autofit_is_off_and_text_has_no_inset() -> None:
    for name, xml in read_parts(BASE_PPTX.read_bytes()).items():
        if (
            not name.endswith(".xml")
            or "slideLayout" not in name
            and "slideMaster" not in name
        ):
            continue
        text = xml.decode()
        for body in re.findall(r"<a:bodyPr[^>]*>.*?</a:bodyPr>", text):
            assert "<a:noAutofit/>" in body, name
            assert 'lIns="0" tIns="0" rIns="0" bIns="0"' in body, name


def test_a_theme_rewrites_theme1_the_colour_map_and_nothing_hard_coded() -> None:
    contrast = as_theme("contrast")
    parts = read_parts(themed_package(contrast))
    assert b"Times New Roman" in parts["ppt/theme/theme1.xml"]
    assert b'bg1="dk1"' in parts["ppt/slideMasters/slideMaster1.xml"]
    for name, xml in parts.items():
        if "slideLayout" in name or "slideMaster" in name:
            text = xml.decode()
            assert "srgbClr" not in text and "sysClr" not in text, name
            assert set(re.findall(r'typeface="([^"]*)"', text)) <= {
                "+mj-lt",
                "+mj-ea",
                "+mj-cs",
                "+mn-lt",
                "+mn-ea",
                "+mn-cs",
            }, name
    Presentation(io.BytesIO(themed_package(contrast)))
