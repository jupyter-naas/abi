"""Text preparation and language detection for read aloud."""

import pytest
from naas_abi.apps.nexus.apps.api.app.services.voice.text import (
    MAX_INPUT_CHARS,
    detect_speech_language,
    normalize_speech_language,
    prepare_speech_text,
)


def test_markdown_is_stripped() -> None:
    raw = "# Title\n\n**Hello** [Naas](https://naas.ai) and `code`\n\n```python\nprint(1)\n```"
    assert prepare_speech_text(raw) == "Title Hello Naas and code."


def test_a_long_text_is_cut() -> None:
    out = prepare_speech_text("a" * (MAX_INPUT_CHARS + 50))
    assert len(out) == MAX_INPUT_CHARS
    assert out.endswith("...")


@pytest.mark.parametrize("raw", ["   ", "```\nonly code\n```"])
def test_nothing_to_say(raw: str) -> None:
    assert prepare_speech_text(raw) == ""


def test_the_language_is_detected() -> None:
    french = "Bonjour Jeremy. Je t'entends parfaitement. Je vais très bien, merci."
    english = "Hello Jeremy. I hear you perfectly. I am doing very well, thank you."
    assert detect_speech_language(french) == "fr"
    assert detect_speech_language(english) == "en"


def test_the_language_the_client_names_wins() -> None:
    assert normalize_speech_language("fr-CA", "Hello, how are you?") == "fr"
    assert normalize_speech_language(None, "Hello, how are you?") == "en"
