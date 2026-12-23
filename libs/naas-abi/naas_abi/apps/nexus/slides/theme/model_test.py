from __future__ import annotations

import json

import pytest
from naas_abi.apps.nexus.slides.theme import (
    THEME_FORMAT_VERSION,
    default_theme,
    load_theme,
)
from naas_abi.apps.nexus.slides.theme.model import DEFAULT_THEME_PATH
from pydantic import ValidationError


def _data() -> dict:
    return json.loads(DEFAULT_THEME_PATH.read_text())


def test_the_default_theme_is_theme_json_version_1() -> None:
    theme = default_theme()
    assert theme.version == THEME_FORMAT_VERSION == 1
    assert theme.id == "default"
    assert theme.to_json() == _data()
    assert set(theme.to_json()) == {
        "version",
        "id",
        "name",
        "palette",
        "fonts",
        "logos",
        "type_scale",
    }


def test_a_theme_loads_from_a_path_text_or_dict() -> None:
    assert (
        load_theme(DEFAULT_THEME_PATH)
        == load_theme(json.dumps(_data()))
        == load_theme(_data())
    )


def test_colours_are_normalized() -> None:
    data = _data()
    data["palette"]["ink"] = "#ABC"
    assert load_theme(data).palette.ink == "#aabbcc"


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d["palette"].update(ink="navy"),
        lambda d: d["palette"].update(accents=d["palette"]["accents"][:5]),
        lambda d: d.update(version=2),
        lambda d: d.update(id="has space"),
        lambda d: d.update(extra=True),
        lambda d: d["fonts"].update(heading="Arial; } body { color: red"),
        lambda d: d["type_scale"].update(body_min_pt=18),
        lambda d: d["type_scale"].update(floor_pt=12, caption_pt=11),
        lambda d: d["type_scale"].update(footer_pt=12),
        lambda d: d["type_scale"]["line_height_pct"].update(body=40),
    ],
)
def test_an_invalid_theme_is_refused(change) -> None:
    data = _data()
    change(data)
    with pytest.raises(ValidationError):
        load_theme(data)


def test_the_type_scale_is_adjustable_per_theme() -> None:
    data = _data()
    data["type_scale"].update(
        body_pt=18, lead_pt=20, title_pt=32, floor_pt=9, caption_pt=10
    )
    theme = load_theme(data)
    assert (theme.type_scale.body_pt, theme.type_scale.floor_pt) == (18, 9)
