from __future__ import annotations

from naas_abi.apps.nexus.slides.theme import (
    capacities_stale,
    measurement_fingerprint,
    theme_fingerprint,
)
from naas_abi.apps.nexus.slides.theme.model import Theme


def _changed(theme: Theme, **parts) -> Theme:
    data = theme.to_json()
    for key, value in parts.items():
        data[key].update(value)
    return Theme.model_validate(data)


def test_a_colour_change_keeps_the_capacities(light_theme) -> None:
    recolored = _changed(light_theme, palette={"background": "#fafafa"})
    assert theme_fingerprint(recolored) != theme_fingerprint(light_theme)
    assert measurement_fingerprint(recolored) == measurement_fingerprint(light_theme)
    measured = {
        "theme": "acme",
        "fingerprint": measurement_fingerprint(light_theme),
        "slots": {},
    }
    assert not capacities_stale(recolored, measured)


def test_a_font_or_size_change_makes_them_stale(light_theme) -> None:
    measured = {
        "theme": "acme",
        "fingerprint": measurement_fingerprint(light_theme),
        "slots": {},
    }
    assert capacities_stale(_changed(light_theme, fonts={"body": "Calibri"}), measured)
    assert capacities_stale(_changed(light_theme, type_scale={"body_pt": 15}), measured)
    assert capacities_stale(light_theme, {"theme": "acme", "slots": {}})
    assert capacities_stale(light_theme, None)
