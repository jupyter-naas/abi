"""The text the capacity measurement and the stress gallery fill slots with.

Invented sentences of ordinary length, so that a slot filled to its capacity looks
like a real slide. ``sample_value(kind, shape, k)`` is the value a slot of ``kind``
holds with ``k`` units of the stream (words, or characters for a figure); the
measurement grows ``k`` until the slot overflows, and the gallery fills each slot
with the largest ``k`` within its capacity. The same function serves both, so a
slot at 100 % of its capacity holds the text it was measured with.

Shapes of a text slot: ``prose`` (paragraphs of three sentences) and ``list`` (one
bullet per sentence). A list takes more room per character; a text slot's capacity
is the smaller of the two.
"""

from __future__ import annotations

from functools import lru_cache

from naas_abi.apps.nexus.slides.markdown import plain_text
from naas_abi.apps.nexus.slides.spec import SlotKind

SENTENCES = (
    "Teams now share one plan and review it every week.",
    "Renewals rose in every region, led by the largest accounts.",
    "The new process cuts the time from order to delivery by a third.",
    "Customers ask for clearer pricing and fewer steps at checkout.",
    "We keep the platform simple, so that each change stays easy to test.",
    "Two partners joined in the spring and opened new markets for us.",
    "Costs stayed flat while volume grew, because the work moved online.",
    "Most questions reach the right person within one working day.",
    "Each site reports the same measures, in the same format, every month.",
    "The pilot ran for six weeks with forty people from three departments.",
    "Training is shorter and people say they feel ready sooner.",
    "We will hire two engineers and open a small office in Berlin.",
    "Every decision has an owner, a date and a way to check it was made.",
    "The data now arrives each morning instead of at the end of the month.",
    "Suppliers sign a shorter contract that they can read in ten minutes.",
    "Quality improved, with half as many returns as last year.",
)
# What a key figure looks like, cut by character.
FIGURES = "+12.5% 4,280 €9.6bn 73% 1,250,000"
TEXT_SHAPES = ("prose", "list")
PARAGRAPH = 3


def _words() -> list[tuple[int, str]]:
    """Each word of the stream with its sentence's rank; the stream repeats."""
    out: list[tuple[int, str]] = []
    rank = 0
    for _ in range(6):
        for sentence in SENTENCES:
            out.extend((rank, word) for word in sentence.split())
            rank += 1
    return out


_WORDS = _words()
MAX_UNITS = len(_WORDS)


@lru_cache(maxsize=65536)
def sample_value(kind: SlotKind, shape: str | None, k: int) -> str:
    """A value of ``k`` units: words, or characters for a figure."""
    if kind is SlotKind.FIGURE:
        return (FIGURES * (k // len(FIGURES) + 1))[:k].strip() or "0"
    words = _WORDS[: max(1, k)]
    if kind is not SlotKind.TEXT:
        return " ".join(word for _, word in words)
    sentences: list[list[str]] = []
    for rank, word in words:
        if not sentences or rank != words[0][0] + len(sentences) - 1:
            sentences.append([])
        sentences[-1].append(word)
    lines = [" ".join(s) for s in sentences]
    if shape == "list":
        return "\n".join(f"- {line}" for line in lines)
    paragraphs = [
        " ".join(lines[i : i + PARAGRAPH]) for i in range(0, len(lines), PARAGRAPH)
    ]
    return "\n\n".join(paragraphs)


def characters(value: str) -> int:
    """What a capacity counts: the characters a reader sees."""
    return len(plain_text(value))


def units_within(kind: SlotKind, shape: str | None, capacity: int) -> int:
    """The most units whose value stays within ``capacity`` characters."""
    low, high = 1, MAX_UNITS if kind is not SlotKind.FIGURE else capacity
    while low < high:
        mid = (low + high + 1) // 2
        if characters(sample_value(kind, shape, mid)) <= capacity:
            low = mid
        else:
            high = mid - 1
    return low
