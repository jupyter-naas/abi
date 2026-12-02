"""What fits in one answer: sizes as an answer encodes them (JSON, non-ASCII escaped), since one answer holds about 1 MB.
A character git couldn't decode becomes U+FFFD, which JSON writes in 6 bytes: counting characters isn't enough."""

import json
from typing import Any


def encoded_size(value: Any) -> int:
    """The bytes `value` takes in an answer's JSON."""
    return len(json.dumps(value, default=str))


def fit_text(text: str, budget: int) -> tuple[str, bool]:
    """The longest start of `text` whose JSON takes at most `budget` bytes, and whether it was cut."""
    if encoded_size(text) <= budget:
        return text, False
    low, high = 0, min(len(text), budget)
    while low < high:  # the longest prefix that fits
        middle = (low + high + 1) // 2
        if encoded_size(text[:middle]) <= budget:
            low = middle
        else:
            high = middle - 1
    return text[:low], True
