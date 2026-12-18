import pytest
from naas_abi.apps.nexus.apps.api.app.core.accent_contrast import (
    MIN_ACCENT_CONTRAST,
    AccentTooLightError,
    accent_problem,
    check_new_accent,
    contrast_on_white,
    readable_accent,
)


def test_contrast_on_white_follows_wcag() -> None:
    assert contrast_on_white("#000000") == pytest.approx(21.0)
    assert contrast_on_white("#FFFFFF") == pytest.approx(1.0)
    assert contrast_on_white("#fff") == pytest.approx(1.0)
    assert contrast_on_white("red") is None


@pytest.mark.parametrize("color", ["#FCE500", "#73B3F2", "#22c55e", "#eab308", "#1FA574"])
def test_a_pale_accent_gets_a_darker_one_of_the_same_hue(color: str) -> None:
    darker = readable_accent(color)
    assert darker is not None and darker.lower() != color.lower()
    assert contrast_on_white(darker) >= MIN_ACCENT_CONTRAST
    assert accent_problem(darker) is None


def test_a_readable_accent_is_kept() -> None:
    assert readable_accent("#0055AA") == "#0055AA"
    assert accent_problem("#0055AA") is None


def test_the_problem_names_the_ratio_and_a_fix() -> None:
    problem = accent_problem("#FCE500")
    assert problem is not None
    assert "1.28:1" in problem and "4.5:1" in problem and readable_accent("#FCE500") in problem


@pytest.mark.parametrize("color", [None, "", "red", "rgb(0, 0, 0)"])
def test_what_is_not_a_hex_color_is_not_judged(color: str | None) -> None:
    assert accent_problem(color) is None
    check_new_accent(color)


def test_a_new_pale_accent_is_refused() -> None:
    with pytest.raises(AccentTooLightError, match="too light"):
        check_new_accent("#FCE500", current="#0055AA")


def test_the_stored_accent_passes_unchanged() -> None:
    check_new_accent("#fce500", current="#FCE500")
