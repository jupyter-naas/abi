from __future__ import annotations

import pytest
from naas_abi_apps.dependabot.integrations.DependabotIntegration import (
    Check,
    PullRequest,
)
from naas_abi_apps.dependabot.workflows.utils.bumps import (
    Bump,
    mentions_security,
    parse_bumps,
)
from naas_abi_apps.dependabot.workflows.utils.notes import Note, load_notes, parse_notes
from naas_abi_apps.dependabot.workflows.utils.review import (
    review,
    review_all,
)

TABLE = """Bumps the npm group with 2 updates:

| Package | From | To |
| --- | --- | --- |
| [turbo](https://github.com/vercel/turborepo) | `2.11.14` | `2.11.17` |
| naas-abi-proto | `0.14.0` | `0.15.0` |

Bumps the same group in another directory:

| Package | From | To |
| --- | --- | --- |
| [turbo](https://github.com/vercel/turborepo) | `2.11.14` | `2.11.17` |
"""


# As #1554 of this repository: the directory with few updates has no table.
SHORT_LIST = """Bumps the python group with 2 updates in the / directory: [coverage](https://github.com/coveragepy/coveragepy) and [naas-abi-core](https://github.com/jupyter-naas/abi).
Bumps the python group with 1 update in the /api directory:

| Package | From | To |
| --- | --- | --- |
| [mypy](https://github.com/python/mypy) | `2.1.0` | `2.4.1` |

Updates `coverage` from 7.17.2 to 7.17.3
Updates `naas-abi-core` from 3.6.2 to 5.0.0
Updates `mypy` from 2.1.0 to 2.4.1
"""
SHORT_LIST_TITLE = "bump the python group across 2 directories with 3 updates"


def pull(title: str = "bump turbo from 2.11.14 to 2.11.17", **changes) -> PullRequest:
    values = {
        "number": 1,
        "body": "",
        "head_sha": "abc",
        "url": "https://github.com/o/app/pull/1",
        "mergeable": True,
        "files": ("pnpm-lock.yaml",),
        "checks": (Check("tests", "success"), Check("docs", "skipped")),
    }
    return PullRequest(**{**values, "title": title, **changes})


def test_a_grouped_pull_request_lists_each_bump_once() -> None:
    assert parse_bumps("bump the npm group with 2 updates", TABLE) == [
        Bump("turbo", "2.11.14", "2.11.17"),
        Bump("naas-abi-proto", "0.14.0", "0.15.0"),
    ]


def test_a_major_bump_listed_without_a_table_is_read() -> None:
    done = review(pull(SHORT_LIST_TITLE, body=SHORT_LIST))

    assert [b.package for b in done.bumps] == ["mypy", "coverage", "naas-abi-core"]
    assert done.verdict == "REVIEW"
    assert "naas-abi-core 3.6.2 -> 5.0.0" in done.reasons[0]


def test_updates_lost_with_the_end_of_the_body_are_not_mergeable() -> None:
    cut = SHORT_LIST[: SHORT_LIST.index("Updates `naas-abi-core`")]
    done = review(pull(SHORT_LIST_TITLE, body=cut))

    assert done.verdict == "REVIEW"
    assert done.reasons == ("1 of its updates could not be read: open it",)


@pytest.mark.parametrize(
    ("old", "new", "level"),
    [
        ("9.39.5", "10.17.0", "major"),
        ("2.2", "2.3", "minor"),
        ("26.14.0-alpine", "26.15.1-alpine", "minor"),
        ("v4.1.0", "v4.1.1", "patch"),
        ("2.9.0.20260508", "2.9.0.20261218", "patch"),
        ("e07451d2e059ed86c2870430ea286b3a9e0bf241", "a0e5e8d8f5936915", "unknown"),
        ("0123abcdef0123abcdef0123abcdef0123abcdef", "1123abcdef", "unknown"),
    ],
)
def test_the_level_of_a_bump(old: str, new: str, level: str) -> None:
    assert Bump("p", old, new).level == level


def test_security_is_read_from_the_release_notes() -> None:
    assert mentions_security("Fixes CVE-2026-143941")
    assert mentions_security("(GHSA-pfj4-xpx6-c23w)")
    assert not mentions_security("Improves security of nothing in particular")


@pytest.mark.parametrize(
    ("changes", "verdict"),
    [
        ({}, "MERGE"),
        ({"mergeable": False}, "REBASE"),
        ({"mergeable": None}, "WAIT"),
        ({"checks": ()}, "WAIT"),
        ({"checks": (Check("tests", None),)}, "WAIT"),
        ({"checks": (Check("tests", "failure"), Check("lint", None))}, "FIX"),
        ({"checks": (Check("tests", "timed_out"),)}, "FIX"),
    ],
)
def test_the_state_of_the_pull_request_decides_first(changes, verdict) -> None:
    assert review(pull(**changes)).verdict == verdict


def test_a_green_major_bump_nobody_read_is_not_mergeable() -> None:
    done = review(pull("bump @xyflow/react from 12.4.4 to 13.1.0 in /web"))

    assert done.verdict == "REVIEW"
    assert "major" in done.reasons[0]


def test_an_action_pinned_by_commit_is_read_first() -> None:
    title = f"bump a/setup from {'e' * 40} to {'a' * 40}"
    assert review(pull(title)).verdict == "REVIEW"


def test_a_pull_request_it_cannot_read_is_not_mergeable() -> None:
    assert review(pull("update things")).verdict == "REVIEW"


def test_a_note_covers_its_major_version_only() -> None:
    notes = [Note("tailwind-merge", "close", "needs Tailwind 4", major=3)]

    major = review(pull("bump tailwind-merge from 2.6.1 to 3.7.3"), notes)
    later = review(pull("bump tailwind-merge from 3.7.3 to 3.8.0"), notes)

    assert (major.verdict, later.verdict) == ("CLOSE", "MERGE")


def test_a_note_to_close_holds_a_group_instead() -> None:
    notes = [Note("turbo", "close", "unused")]
    assert review(pull("bump a group", body=TABLE), notes).verdict == "HOLD"


def test_a_check_note_does_not_hide_a_failure() -> None:
    notes = [Note("turbo", "check", "build the image")]

    assert review(pull(), notes).verdict == "REVIEW"
    failed = pull(checks=(Check("tests", "failure"),))
    assert review(failed, notes).verdict == "FIX"


def test_merge_order_and_shared_files() -> None:
    reviews = review_all(
        [
            pull(number=1, mergeable=False, files=("uv.lock",)),
            pull(number=2),
            pull(number=3, body="CVE-2026-1", files=("Dockerfile",)),
            pull(number=4),
        ]
    )

    assert [r.number for r in reviews] == [3, 2, 4, 1]
    assert {r.number: r.shares_files_with for r in reviews} == {
        1: (),
        2: (4,),
        3: (),
        4: (2,),
    }


def test_the_notes_of_the_module_load() -> None:
    notes = load_notes()
    assert notes and all(note.reason for note in notes)


def test_a_note_with_an_unknown_decision_is_refused() -> None:
    with pytest.raises(ValueError, match="maybe"):
        parse_notes(
            {"packages": [{"package": "p", "decision": "maybe", "reason": "r"}]}
        )
