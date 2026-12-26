"""One verdict per Dependabot pull request, from facts only (no I/O).

A green CI is needed, never enough: a major bump whose migration nobody has looked
at is ``REVIEW``, because the checks of a repository do not see everything (a
padding that changes unit, a focus ring that loses its style).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from naas_abi_apps.dependabot.triage.bumps import (
    Bump,
    mentions_security,
    parse_bumps,
)
from naas_abi_apps.dependabot.triage.notes import Note

MERGE, WAIT, REBASE, FIX, REVIEW, HOLD, CLOSE = (
    "MERGE",
    "WAIT",
    "REBASE",
    "FIX",
    "REVIEW",
    "HOLD",
    "CLOSE",
)
_PASSED = {"success", "neutral", "skipped"}


@dataclass(frozen=True)
class Check:
    name: str
    # None while it runs.
    conclusion: str | None


@dataclass(frozen=True)
class PullRequest:
    number: int
    title: str
    body: str
    head_sha: str
    url: str
    # None while GitHub computes it.
    mergeable: bool | None
    files: tuple[str, ...]
    checks: tuple[Check, ...]


@dataclass(frozen=True)
class Review:
    number: int
    title: str
    url: str
    head_sha: str
    verdict: str
    reasons: tuple[str, ...]
    security: bool
    bumps: tuple[Bump, ...]
    # Open pull requests that change the same files: merging one makes Dependabot
    # rebase the others, so they are merged one at a time.
    shares_files_with: tuple[int, ...] = field(default=())

    def as_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "bumps": [{**asdict(b), "level": b.level} for b in self.bumps],
        }


def review(pull: PullRequest, notes: Sequence[Note] = ()) -> Review:
    bumps = tuple(parse_bumps(pull.title, pull.body))
    verdict, reasons = _verdict(pull, bumps, notes)
    return Review(
        number=pull.number,
        title=pull.title,
        url=pull.url,
        head_sha=pull.head_sha,
        verdict=verdict,
        reasons=tuple(reasons),
        security=mentions_security(pull.body),
        bumps=bumps,
    )


def _verdict(
    pull: PullRequest, bumps: Sequence[Bump], notes: Sequence[Note]
) -> tuple[str, list[str]]:
    known = [note for note in notes if any(note.covers(bump) for bump in bumps)]

    def said(decision: str) -> list[str]:
        return [f"{n.package}: {n.reason}" for n in known if n.decision == decision]

    # A note to close is about a whole pull request, not one line of a group.
    if len(bumps) == 1 and (closing := said("close")):
        return CLOSE, closing
    if holding := said("hold") + said("close"):
        return HOLD, holding
    if pull.mergeable is False:
        return REBASE, ["conflicts with the base branch"]
    failed = [
        c.name for c in pull.checks if c.conclusion and c.conclusion not in _PASSED
    ]
    if failed:
        return FIX, [f"failed check: {name}" for name in failed]
    if not pull.checks:
        return WAIT, ["no check has run"]
    running = [c.name for c in pull.checks if c.conclusion is None]
    if running or pull.mergeable is None:
        return WAIT, [f"running: {n}" for n in running] or ["mergeability unknown"]
    unread = [b for b in bumps if b.level in ("major", "unknown")]
    if unread or not bumps:
        return REVIEW, [
            f"{b.package} {b.from_version} -> {b.to_version}: {b.level} bump, "
            "no note: read its breaking changes against our code"
            for b in unread
        ] or ["could not read what it bumps"]
    if checking := said("check"):
        return REVIEW, checking
    return MERGE, ["minor and patch bumps, no conflict, every check passed"]


def review_all(
    pulls: Iterable[PullRequest], notes: Sequence[Note] = ()
) -> list[Review]:
    """Every review, in merge order: what can merge first, security fixes ahead."""
    pulls = list(pulls)
    order = {
        v: i for i, v in enumerate((MERGE, REVIEW, FIX, REBASE, WAIT, HOLD, CLOSE))
    }
    reviews = []
    for pull in pulls:
        shared = tuple(
            other.number
            for other in pulls
            if other.number != pull.number and set(other.files) & set(pull.files)
        )
        done = review(pull, notes)
        reviews.append(Review(**{**done.__dict__, "shares_files_with": shared}))
    return sorted(reviews, key=lambda r: (order[r.verdict], not r.security, r.number))
