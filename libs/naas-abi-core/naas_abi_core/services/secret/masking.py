"""The strings that count as a secret's value, for the scan (``Secret.scan``).

The same rule as the work service's guards on what is written
(``work/board/domain/leaks.py``, ``masking_strings``): a copy, since the secret
service imports no other service. Change both together; ``masking_test.py``
holds the same cases as ``leaks_test.py``.
"""

from __future__ import annotations

import re

MIN_VALUE = 8  # shorter lines would match ordinary text; surrounding spaces don't count
PEM_ARMOR = re.compile(r"-----(BEGIN|END) [^-\n]*-----")


def masking_strings(value: str) -> tuple[str, ...]:
    """The strings that count as this value: the value itself, and each of its
    lines of ``MIN_VALUE`` characters or more without surrounding spaces (a PEM
    key's lines), but for PEM armor (``-----BEGIN …-----``, ``-----END …-----``),
    which every key of its kind shares. Longest first; each once."""
    lines = (line.strip() for line in value.split("\n"))
    kept = (
        line
        for line in lines
        if len(line) >= MIN_VALUE and not PEM_ARMOR.fullmatch(line)
    )
    found = dict.fromkeys([value, *kept])
    return tuple(sorted(found, key=len, reverse=True))
