"""What read aloud says: the text made speakable, and the language it is in."""

from __future__ import annotations

import re

MAX_INPUT_CHARS = 3500

_FR_WORDS = frozenset(
    {
        "je",
        "tu",
        "nous",
        "vous",
        "bonjour",
        "merci",
        "oui",
        "non",
        "avec",
        "pour",
        "une",
        "des",
        "les",
        "que",
        "pas",
        "très",
        "bien",
        "est",
        "suis",
        "vais",
        "entends",
        "parfaitement",
        "aussi",
        "mais",
        "donc",
        "comme",
        "cette",
        "tout",
        "tous",
        "salut",
    }
)
_ES_WORDS = frozenset(
    {"hola", "gracias", "porque", "también", "está", "están", "qué", "más", "pero", "como"}
)
_PT_WORDS = frozenset(
    {"olá", "obrigado", "obrigada", "você", "não", "também", "está", "são", "como", "muito"}
)
_IT_WORDS = frozenset(
    {"ciao", "grazie", "perché", "anche", "sono", "come", "questo", "questa", "molto", "bene"}
)
_EN_WORDS = frozenset(
    {"the", "and", "you", "are", "is", "hello", "thanks", "with", "that", "this", "have", "what"}
)


def prepare_speech_text(raw: str) -> str:
    """Strip markdown and shape punctuation so TTS can breathe between clauses."""
    text = raw.strip()
    if not text:
        return ""

    text = re.sub(r"```[\s\S]*?```", " ", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*_~|>]+", " ", text)
    # Turn markdown list markers into short spoken beats.
    text = re.sub(r"(?m)^\s*[-•]\s+", "", text)
    # Give the synthesizer pause cues (stories sound less rushed).
    text = text.replace("…", ". ")
    text = re.sub(r"\.\.\.+", ". ", text)
    text = re.sub(r"\s*;\s*", ". ", text)
    text = re.sub(r"\s*:\s*", ", ", text)
    text = re.sub(r"\s+", " ", text).strip()
    # Ensure terminal punctuation so the last sentence is not clipped flat.
    if text and text[-1] not in ".!?":
        text += "."

    if len(text) > MAX_INPUT_CHARS:
        text = text[: MAX_INPUT_CHARS - 3].rstrip() + "..."
    return text


def normalize_speech_language(lang: str | None, text: str) -> str:
    raw = (lang or "").strip().lower() or detect_speech_language(text)
    if raw.startswith("fr"):
        return "fr"
    if raw.startswith("es"):
        return "es"
    if raw.startswith("pt"):
        return "pt"
    if raw.startswith("it"):
        return "it"
    if raw.startswith("ja"):
        return "ja"
    if raw.startswith("zh") or raw.startswith("cn"):
        return "zh"
    if raw.startswith("hi"):
        return "hi"
    if raw.startswith("de"):
        return "de"
    if raw.startswith("en"):
        return "en"
    return raw or "en"


def detect_speech_language(text: str) -> str:
    """Lightweight language guess for TTS voice routing (no extra dependency)."""
    sample = text.strip()
    if not sample:
        return "en"

    if re.search(r"[\u3040-\u30ff]", sample):
        return "ja"
    if re.search(r"[\u4e00-\u9fff]", sample):
        return "zh"
    if re.search(r"[\u0900-\u097f]", sample):
        return "hi"

    lower = sample.lower()
    tokens = re.findall(r"[a-zàâäáãåæçéèêëíìîïñóòôöõœúùûüýÿß']+", lower, flags=re.IGNORECASE)
    scores: dict[str, float] = {"en": 0.0, "fr": 0.0, "es": 0.0, "pt": 0.0, "it": 0.0}

    if re.search(r"[àâäéèêëïîôùûüçœæ]", lower):
        scores["fr"] += 3.0
    if re.search(r"[ñ¿¡]", lower):
        scores["es"] += 3.0
    if re.search(r"[ãõ]", lower):
        scores["pt"] += 2.5
    if "'" in lower or "’" in sample:
        # Common in French contractions: t'entends, j'ai, c'est
        scores["fr"] += 1.0

    for token in tokens:
        if token in _FR_WORDS:
            scores["fr"] += 1.0
        if token in _ES_WORDS:
            scores["es"] += 1.0
        if token in _PT_WORDS:
            scores["pt"] += 1.0
        if token in _IT_WORDS:
            scores["it"] += 1.0
        if token in _EN_WORDS:
            scores["en"] += 0.6

    lang, score = max(scores.items(), key=lambda item: item[1])
    if score < 1.5:
        return "en"
    return lang
