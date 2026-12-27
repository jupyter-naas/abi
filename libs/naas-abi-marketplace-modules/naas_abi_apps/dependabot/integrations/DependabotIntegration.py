"""The GitHub calls a Dependabot review needs, on the GitHub module's client."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from naas_abi_apps.github.integrations.GitHubIntegration import GitHubIntegration

AUTHOR = "dependabot[bot]"
PAGE = 100
# Pull requests read at once: GitHub limits concurrent requests per token.
CONCURRENCY = 4
# GitHub works out whether a pull request conflicts when it is first asked, and
# answers null until then: every pull request, each time the base branch moves.
MERGEABLE_READS = 5
MERGEABLE_WAIT_SECONDS = 3.0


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
    # None when GitHub had not worked it out after MERGEABLE_READS reads.
    mergeable: bool | None
    files: tuple[str, ...]
    checks: tuple[Check, ...]


class DependabotIntegration(GitHubIntegration):
    """Read the open Dependabot pull requests of a repository; comment on one, or
    close it. It has no method that merges."""

    async def _pages(
        self, endpoint: str, *, key: str | None = None, **params: Any
    ) -> list[dict]:
        items: list[dict] = []
        page = 1
        while True:
            data = await self._make_request(
                "GET", endpoint, params={**params, "per_page": PAGE, "page": page}
            )
            batch = data[key] if key else data
            items += batch
            if len(batch) < PAGE:
                return items
            page += 1

    async def open_pull_requests(
        self, repo_name: str, ignored: frozenset[int] = frozenset()
    ) -> list[PullRequest]:
        listed = await self._pages(f"/repos/{repo_name}/pulls", state="open")
        numbers = [
            pull["number"]
            for pull in listed
            if (pull.get("user") or {}).get("login") == AUTHOR
            and pull["number"] not in ignored
        ]
        gate = asyncio.Semaphore(CONCURRENCY)

        async def read(number: int) -> PullRequest:
            async with gate:
                return await self.pull_request(repo_name, number)

        return list(await asyncio.gather(*(read(number) for number in numbers)))

    async def pull_request(self, repo_name: str, number: int) -> PullRequest:
        root = f"/repos/{repo_name}"
        for read in range(MERGEABLE_READS):
            if read:
                await asyncio.sleep(MERGEABLE_WAIT_SECONDS)
            pull = await self._make_request("GET", f"{root}/pulls/{number}")
            if pull.get("mergeable") is not None:
                break
        sha = pull["head"]["sha"]
        files = await self._pages(f"{root}/pulls/{number}/files")
        runs = await self._pages(
            f"{root}/commits/{sha}/check-runs", key="check_runs", filter="latest"
        )
        return PullRequest(
            number=number,
            title=pull["title"],
            body=pull.get("body") or "",
            head_sha=sha,
            url=pull["html_url"],
            mergeable=pull.get("mergeable"),
            files=tuple(file["filename"] for file in files),
            checks=tuple(Check(run["name"], run.get("conclusion")) for run in runs),
        )

    async def comments_with(
        self, repo_name: str, number: int, text: str
    ) -> list[datetime]:
        """When each comment that holds ``text`` was written."""
        comments = await self._pages(f"/repos/{repo_name}/issues/{number}/comments")
        return [
            datetime.fromisoformat(comment["created_at"])
            for comment in comments
            if text in (comment.get("body") or "")
        ]

    async def close(self, repo_name: str, number: int) -> None:
        await self._make_request(
            "PATCH", f"/repos/{repo_name}/pulls/{number}", {"state": "closed"}
        )
