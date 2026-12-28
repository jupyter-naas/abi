from __future__ import annotations

import xml.etree.ElementTree as ET

from naas_abi.apps.nexus.slides.theme import color_map, resolve_roles, to_theme1_xml
from naas_abi.apps.nexus.slides.theme.ooxml import DRAWINGML

A = {"a": DRAWINGML}


def _parse(xml: bytes) -> ET.Element:
    # The XML is this module's own output, not untrusted input.
    return ET.fromstring(xml)  # nosec B314


SLOTS = (
    ["dk1", "lt1", "dk2", "lt2"]
    + [f"accent{i}" for i in range(1, 7)]
    + ["hlink", "folHlink"]
)


def _scheme(xml: bytes) -> dict[str, str]:
    root = _parse(xml)
    scheme = root.find("a:themeElements/a:clrScheme", A)
    assert scheme is not None
    return {child.tag.split("}")[1]: child[0].get("val") for child in scheme}


def _fonts(xml: bytes) -> tuple[str, str]:
    root = _parse(xml)
    major = root.find("a:themeElements/a:fontScheme/a:majorFont/a:latin", A)
    minor = root.find("a:themeElements/a:fontScheme/a:minorFont/a:latin", A)
    return major.get("typeface"), minor.get("typeface")


def test_the_light_brand_theme1(light_theme) -> None:
    xml = to_theme1_xml(light_theme)
    assert xml.startswith(b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>')
    scheme = _scheme(xml)
    assert list(scheme) == SLOTS
    roles = resolve_roles(light_theme)
    assert scheme["dk1"] == "1D1D1F"
    assert scheme["lt1"] == "FFFFFF"
    assert scheme["dk2"] == "171C8F"
    assert scheme["lt2"] == roles.surface[1:].upper()
    assert scheme["accent1"] == "171C8F" and scheme["accent2"] == "0072CE"
    assert scheme["hlink"] == light_theme.palette.hyperlink[1:].upper()
    assert _fonts(xml) == ("Arial", "Arial")
    assert color_map(light_theme)["bg1"] == "lt1"


def test_the_dark_brand_theme1_swaps_the_pairs(dark_theme) -> None:
    xml = to_theme1_xml(dark_theme)
    scheme = _scheme(xml)
    assert list(scheme) == SLOTS
    assert scheme["dk1"] == "0B1020"
    assert scheme["lt1"] == "F5F5F7"
    assert scheme["accent1"] == "22C55E"
    assert _fonts(xml) == ("Georgia", "Calibri")
    mapping = color_map(dark_theme)
    assert (mapping["bg1"], mapping["tx1"], mapping["bg2"], mapping["tx2"]) == (
        "dk1",
        "lt1",
        "dk2",
        "lt2",
    )


def test_theme1_has_the_parts_powerpoint_requires(light_theme) -> None:
    root = _parse(to_theme1_xml(light_theme))
    assert root.tag == f"{{{DRAWINGML}}}theme" and root.get("name") == "Acme"
    elements = root.find("a:themeElements", A)
    assert [c.tag.split("}")[1] for c in elements] == [
        "clrScheme",
        "fontScheme",
        "fmtScheme",
    ]
    fmt = elements.find("a:fmtScheme", A)
    for name in ("fillStyleLst", "lnStyleLst", "effectStyleLst", "bgFillStyleLst"):
        assert len(fmt.find(f"a:{name}", A)) == 3, name
    # Flat: no gradient, no shadow.
    assert root.find(".//a:gradFill", A) is None
    assert root.find(".//a:outerShdw", A) is None
