"""The API judges a text as the web app does (#2193): the shared cases, and every message of
the catalogs that ship with the code."""

from __future__ import annotations

import json

import pytest
from naas_abi.apps.nexus.apps.api.app.core.languages import ENGLISH_CATALOG_FILE
from naas_abi.apps.nexus.apps.api.app.services.languages.icu import Problem, compare_messages
from naas_abi.apps.nexus.apps.api.app.services.languages.service import english_texts

CASES = json.loads(
    (ENGLISH_CATALOG_FILE.parents[1] / "src/i18n/compare-cases.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["why"])
def test_the_cases_shared_with_the_web_app(case: dict) -> None:
    problems = compare_messages(case["source"], case["translation"], case["language"])
    found = [p.code if p.code == "syntax" else f"{p.code}:{p.name}" for p in problems]
    assert found == case["problems"]


# The other languages may lag behind the English: the web app leaves aside what no longer fits.
@pytest.mark.parametrize("code", ["en", "fr"])
def test_every_message_of_a_catalog_fits_the_english(code: str) -> None:
    def flat(tree: dict, prefix: str = "") -> dict[str, str]:
        out: dict[str, str] = {}
        for name, value in tree.items():
            path = f"{prefix}{name}"
            out |= flat(value, f"{path}.") if isinstance(value, dict) else {path: value}
        return out

    catalog = flat(json.loads((ENGLISH_CATALOG_FILE.parent / f"{code}.json").read_text("utf-8")))
    english = english_texts()
    problems = {
        key: [str(p) for p in found]
        for key, text in catalog.items()
        if (found := compare_messages(english[key], text, code))
    }
    assert problems == {}


@pytest.mark.parametrize(
    ("problem", "words"),
    [
        (Problem("variable-missing", "name"), "must keep the variable {name}"),
        (Problem("variable-type", "n", ("number",)), "must keep {n} as a number"),
        (Problem("tag-extra", "b"), "has a tag the English does not: <b>"),
        (Problem("options", "n", ("one", "other")), "must have, for {n}, the forms one, other"),
    ],
)
def test_a_problem_says_what_to_do(problem: Problem, words: str) -> None:
    assert str(problem) == words
