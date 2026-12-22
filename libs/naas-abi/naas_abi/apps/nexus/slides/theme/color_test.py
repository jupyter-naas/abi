from __future__ import annotations

import pytest
from naas_abi.apps.nexus.slides.theme.color import (
    contrast_ratio,
    is_light,
    mix,
    normalize_hex,
    readable_variant,
    rotate_hue,
)


def test_contrast_is_the_wcag_ratio() -> None:
    assert contrast_ratio("#000000", "#ffffff") == pytest.approx(21)
    assert contrast_ratio("#ffffff", "#ffffff") == pytest.approx(1)
    # The platform's green cannot be text on white, even large.
    assert contrast_ratio("#22c55e", "#ffffff") == pytest.approx(2.28, abs=0.01)
    assert contrast_ratio("#22c55e", "#1d1d1f") >= 4.5


def test_hex_is_normalized_and_anything_else_refused() -> None:
    assert normalize_hex("#ABC") == "#aabbcc"
    assert normalize_hex(" 171C8F ") == "#171c8f"
    assert normalize_hex("rgb(0,0,0)") is None
    assert normalize_hex("#12345") is None


def test_a_readable_variant_keeps_the_hue_and_reaches_the_ratio() -> None:
    darker = readable_variant("#22c55e", "#ffffff")
    assert contrast_ratio(darker, "#ffffff") >= 4.5
    assert abs(int(darker[3:5], 16) - int(darker[1:3], 16)) > 40  # still green
    lighter = readable_variant("#171c8f", "#0b1020")
    assert contrast_ratio(lighter, "#0b1020") >= 4.5
    assert readable_variant("#0066cc", "#ffffff") == "#0066cc"


def test_mix_rotate_and_lightness() -> None:
    assert mix("#000000", "#ffffff", 0.5) == "#808080"
    assert rotate_hue("#ff0000", 120) == "#00ff00"
    assert is_light("#f0f4f8") and not is_light("#0b1020")
