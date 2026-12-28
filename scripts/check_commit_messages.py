#!/usr/bin/env python3
"""Refuse commits and pull requests that credit an AI coding tool.

Commits are written by people: an assistant (Claude Code, Cursor, Copilot,
Codex, Devin, ...) is never an author, a committer or a co-author, and a
message carries no "generated with" footer nor a link to an agent session.
Mentioning a product in prose ("add Claude Opus to the model registry") is fine.

Usage:
    check_commit_messages.py [BASE..HEAD]       every commit of the range
    check_commit_messages.py --pr BASE..HEAD    also PR_TITLE and PR_BODY (env)
    check_commit_messages.py --message-file F   one message (commit-msg hook)

Exits 1 and names each offending line when something is found. Standard
library only.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass

_TOOLS = (
    r"claude|anthropic|cursor|copilot|openai|chatgpt|codex|gemini|devin"
    r"|aider|windsurf|codeium|tabnine|amazon q"
)

# A tool's own sign-in addresses, and its bot or app login on GitHub.
_TOOL_DOMAINS = re.compile(
    r"@(?:[\w-]+\.)*(?:anthropic\.com|claude\.ai|claude\.com|cursor\.com|cursor\.sh"
    r"|openai\.com|chatgpt\.com|devin\.ai|cognition\.ai|aider\.chat|codeium\.com"
    r"|windsurf\.com|tabnine\.com)$",
    re.IGNORECASE,
)
_TOOL_LOGINS = re.compile(
    r"(?:^|\+)(?:claude|cursor|cursoragent|copilot|copilot-swe-agent|codex"
    r"|chatgpt-codex-connector|devin-ai-integration|gemini-code-assist"
    r"|google-labs-jules|coderabbitai)(?:\[bot\])?@users\.noreply\.github\.com$",
    re.IGNORECASE,
)
# A name that is a tool's, not a person's ("Devin" alone may be a person).
_TOOL_NAMES = re.compile(
    r"^(?:claude|anthropic|cursor|copilot|github copilot|openai|chatgpt|codex"
    r"|gemini|devin[ -]ai|aider|windsurf|codeium|tabnine|amazon q)\b",
    re.IGNORECASE,
)

_IDENTITY_TRAILERS = {
    "co-authored-by",
    "signed-off-by",
    "assisted-by",
    "authored-by",
    "generated-by",
    "helped-by",
    "made-with",
    "generated-with",
}
_TRAILER = re.compile(r"^\s*([A-Za-z][\w-]*)\s*:\s*(.*?)\s*$")
# "Claude-Session:", "Cursor-Agent:", ...
_TOOL_TRAILER_KEY = re.compile(rf"^(?:{_TOOLS})(?:-[\w-]+)?$", re.IGNORECASE)
_SESSION_URL = re.compile(
    r"https?://(?:claude\.ai/code|chatgpt\.com/codex|cursor\.com/agents"
    r"|app\.devin\.ai|jules\.google)",
    re.IGNORECASE,
)
# A footer line such as "🤖 Generated with [Claude Code](...)".
_FOOTER = re.compile(
    r"^\W*(?:generated|created|written|authored|co-authored|made|built|coded)"
    rf"\s+(?:with|by|using)\s+\W*(?:(?:github|google|openai)\s+)?(?:{_TOOLS})\b",
    re.IGNORECASE,
)
_IDENTITY = re.compile(r"^(.*?)\s*<([^>]*)>\s*$")


@dataclass(frozen=True)
class Finding:
    where: str
    line: str
    reason: str

    def __str__(self) -> str:
        return f"{self.where}: {self.line!r} ({self.reason})"


def is_tool_identity(name: str, email: str) -> bool:
    name, email = name.strip(), email.strip()
    return bool(
        (email and (_TOOL_DOMAINS.search(email) or _TOOL_LOGINS.search(email)))
        or (name and _TOOL_NAMES.match(name))
    )


def _line_reason(line: str) -> str | None:
    if _FOOTER.match(line):
        return "AI tool footer"
    if _SESSION_URL.search(line):
        return "link to an AI agent session"
    trailer = _TRAILER.match(line)
    if trailer:
        key, value = trailer.group(1), trailer.group(2)
        if _TOOL_TRAILER_KEY.match(key):
            return f"AI tool trailer {key}"
        if key.lower() in _IDENTITY_TRAILERS:
            identity = _IDENTITY.match(value)
            name, email = identity.groups() if identity else (value, "")
            if is_tool_identity(name, email):
                return f"AI tool in {key}"
    return None


def check_text(text: str, where: str, *, skip_code: bool = False) -> list[Finding]:
    """Every offending line of a message. With skip_code, fenced code blocks
    (```) are left out, so a pull request can quote what the check refuses."""
    findings: list[Finding] = []
    in_code = False
    for number, line in enumerate(text.splitlines(), start=1):
        if skip_code and line.lstrip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        reason = _line_reason(line)
        if reason:
            findings.append(Finding(f"{where} line {number}", line.strip(), reason))
    return findings


def check_commit(
    sha: str,
    author: tuple[str, str],
    committer: tuple[str, str],
    message: str,
) -> list[Finding]:
    subject = message.splitlines()[0] if message.strip() else ""
    where = f"commit {sha[:9]} {subject!r}"
    findings = [
        Finding(where, f"{name} <{email}>", f"AI tool as {role}")
        for role, (name, email) in (("author", author), ("committer", committer))
        if is_tool_identity(name, email)
    ]
    return findings + check_text(message, where)


def commits(
    revision_range: str,
) -> list[tuple[str, tuple[str, str], tuple[str, str], str]]:
    out = subprocess.run(
        [
            "git",
            "log",
            "--format=%H%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%B%x1e",
            revision_range,
        ],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    ).stdout
    result = []
    for record in out.split("\x1e"):
        record = record.lstrip("\n")
        if not record:
            continue
        sha, an, ae, cn, ce, body = record.split("\x1f", 5)
        result.append((sha, (an, ae), (cn, ce), body))
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("range", nargs="?", default="origin/main..HEAD")
    parser.add_argument(
        "--pr",
        action="store_true",
        help="also check the pull request's PR_TITLE and PR_BODY (environment)",
    )
    parser.add_argument("--message-file", help="check one commit message file")
    args = parser.parse_args(argv)

    findings: list[Finding] = []
    if args.message_file:
        with open(args.message_file, encoding="utf-8") as handle:
            # git's own comment lines (commit -v, the editor template) are not
            # part of the message.
            message = "".join(l for l in handle if not l.startswith("#"))
        findings += check_text(message, "commit message")
    else:
        checked = commits(args.range)
        for sha, author, committer, message in checked:
            findings += check_commit(sha, author, committer, message)
        print(f"{len(checked)} commit(s) checked in {args.range}", flush=True)
    if args.pr:
        findings += check_text(os.environ.get("PR_TITLE", ""), "pull request title")
        findings += check_text(
            os.environ.get("PR_BODY", ""), "pull request description", skip_code=True
        )

    if not findings:
        return 0
    print("AI tools are not credited in this repository's history:", file=sys.stderr)
    for finding in findings:
        print(f"  {finding}", file=sys.stderr)
    print(
        "Remove these lines: reword the commits (git rebase -i, then reword) or"
        " edit the pull request's title and description, then push again.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
