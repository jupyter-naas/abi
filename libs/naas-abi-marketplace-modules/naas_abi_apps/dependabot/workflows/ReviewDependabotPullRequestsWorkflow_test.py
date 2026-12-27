"""The review against a fake GitHub (httpx.MockTransport): what it reads, what it
may write, and that it never merges."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from naas_abi_apps.common.testing import MemoryStorage
from naas_abi_apps.dependabot.integrations import DependabotIntegration as client
from naas_abi_apps.dependabot.integrations.DependabotIntegration import (
    DependabotIntegration,
)
from naas_abi_apps.dependabot.workflows.ReviewDependabotPullRequestsWorkflow import (
    ReviewDependabotPullRequestsWorkflow,
    ReviewDependabotPullRequestsWorkflowConfiguration,
    ReviewDependabotPullRequestsWorkflowParameters,
)
from naas_abi_apps.dependabot.workflows.utils.notes import Note
from naas_abi_apps.github.integrations.GitHubIntegration import (
    GitHubIntegrationConfiguration,
)

REPOSITORY = "o/app"


class FakeGitHub:
    def __init__(self) -> None:
        self.pulls: dict[int, dict[str, Any]] = {}
        self.comments: dict[int, list[str]] = {}
        self.comment_age = timedelta()
        # Reads of a pull request answered before its mergeability is known.
        self.unknown_reads = 0
        self.writes: list[tuple[str, str]] = []

    def add(
        self,
        number: int,
        title: str,
        *,
        mergeable: bool | None = True,
        conclusion: str | None = "success",
        author: str = "dependabot[bot]",
    ) -> None:
        self.pulls[number] = {
            "number": number,
            "title": title,
            "body": "",
            "user": {"login": author},
            "head": {"sha": f"sha{number}"},
            "html_url": f"https://github.com/{REPOSITORY}/pull/{number}",
            "mergeable": mergeable,
            "state": "open",
            "conclusion": conclusion,
        }
        self.comments[number] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix(f"/repos/{REPOSITORY}")
        parts = path.strip("/").split("/")
        if request.method != "GET":
            self.writes.append((request.method, path))
            body = json.loads(request.content)
            if parts[0] == "issues":
                self.comments[int(parts[1])].append(body["body"])
            else:
                self.pulls[int(parts[1])].update(body)
            return httpx.Response(200, json={})
        if parts == ["pulls"]:
            page = int(request.url.params["page"])
            size = int(request.url.params["per_page"])
            opened = [p for p in self.pulls.values() if p["state"] == "open"]
            return httpx.Response(200, json=opened[(page - 1) * size : page * size])
        if parts[-1] == "files":
            return httpx.Response(200, json=[{"filename": f"lock{parts[1]}"}])
        if parts[-1] == "check-runs":
            pull = self.pulls[int(parts[1].removeprefix("sha"))]
            run = {"name": "tests", "conclusion": pull["conclusion"]}
            return httpx.Response(200, json={"total_count": 1, "check_runs": [run]})
        if parts[-1] == "comments":
            bodies = self.comments[int(parts[1])]
            written = (datetime.now(UTC) - self.comment_age).isoformat()
            return httpx.Response(
                200, json=[{"body": body, "created_at": written} for body in bodies]
            )
        if self.unknown_reads:
            self.unknown_reads -= 1
            pull = {**self.pulls[int(parts[1])], "mergeable": None}
            return httpx.Response(200, json=pull)
        return httpx.Response(200, json=self.pulls[int(parts[1])])


def workflow(
    github: FakeGitHub, *actions: str, ignored: frozenset[int] = frozenset()
) -> ReviewDependabotPullRequestsWorkflow:
    return ReviewDependabotPullRequestsWorkflow(
        ReviewDependabotPullRequestsWorkflowConfiguration(
            integration=DependabotIntegration(
                GitHubIntegrationConfiguration(
                    access_token="t",
                    repositories=[REPOSITORY],
                    transport=httpx.MockTransport(github),
                )
            ),
            repositories=(REPOSITORY,),
            ignored={REPOSITORY: ignored},
            actions=frozenset(actions),
            notes=(Note("unused", "close", "nothing imports it"),),
            storage=MemoryStorage(),
        )
    )


def run(flow: ReviewDependabotPullRequestsWorkflow, *, dry_run: bool = False) -> dict:
    output = asyncio.run(
        flow.run(ReviewDependabotPullRequestsWorkflowParameters(dry_run=dry_run))
    )
    return {
        pull["number"]: (pull["verdict"], pull["action"])
        for pull in output["repositories"][0]["pull_requests"]
    }


def three_pulls() -> FakeGitHub:
    github = FakeGitHub()
    github.add(1, "bump a from 1.0.0 to 1.0.1")
    github.add(2, "bump b from 1.0.0 to 1.0.1", mergeable=False)
    github.add(3, "bump unused from 1.0.0 to 1.0.1")
    return github


def test_only_dependabot_pull_requests_that_are_not_ignored() -> None:
    github = three_pulls()
    github.add(4, "bump c from 1.0.0 to 1.0.1", author="someone")

    assert set(run(workflow(github, ignored=frozenset({2})))) == {1, 3}


def test_every_page_of_pull_requests_is_read() -> None:
    github = FakeGitHub()
    for number in range(1, 104):
        github.add(number, "bump a from 1.0.0 to 1.0.1")

    assert len(run(workflow(github))) == 103


def test_nothing_is_written_by_default_or_on_a_dry_run() -> None:
    github = three_pulls()
    expected = {1: ("MERGE", None), 2: ("REBASE", None), 3: ("CLOSE", None)}

    assert run(workflow(github)) == expected
    everything = workflow(github, "comment", "rebase", "close")
    assert run(everything, dry_run=True) == expected
    assert github.writes == []


def test_each_verdict_gets_its_allowed_action_once() -> None:
    github = three_pulls()
    flow = workflow(github, "comment", "rebase", "close")

    assert run(flow) == {
        1: ("MERGE", "comment"),
        2: ("REBASE", "rebase"),
        3: ("CLOSE", "close"),
    }
    assert github.comments[2][0].startswith("@dependabot rebase\n")
    assert "nothing imports it" in github.comments[3][0]
    assert github.pulls[3]["state"] == "closed"

    assert run(flow) == {1: ("MERGE", None), 2: ("REBASE", None)}
    assert [len(github.comments[number]) for number in (1, 2, 3)] == [1, 1, 1]
    assert not any("merge" in path for _, path in github.writes)


def test_a_retry_closes_what_was_only_commented() -> None:
    github = three_pulls()
    github.comments[3].append("<!-- abi-dependabot sha3 CLOSE -->")

    assert run(workflow(github, "close"))[3] == ("CLOSE", "close")
    assert github.pulls[3]["state"] == "closed"
    assert len(github.comments[3]) == 1


def test_without_the_close_action_a_close_verdict_is_a_comment() -> None:
    github = three_pulls()

    assert run(workflow(github, "comment"))[3] == ("CLOSE", "comment")
    assert github.pulls[3]["state"] == "open"


def test_running_checks_are_not_commented() -> None:
    github = FakeGitHub()
    github.add(1, "bump a from 1.0.0 to 1.0.1", conclusion=None)

    assert run(workflow(github, "comment")) == {1: ("WAIT", None)}
    assert github.writes == []


@pytest.mark.parametrize(
    ("unknown_reads", "verdict"),
    [(client.MERGEABLE_READS - 1, "MERGE"), (client.MERGEABLE_READS, "WAIT")],
)
def test_the_mergeability_github_has_not_worked_out_is_read_again(
    monkeypatch, unknown_reads: int, verdict: str
) -> None:
    monkeypatch.setattr(client, "MERGEABLE_WAIT_SECONDS", 0)
    github = FakeGitHub()
    github.add(1, "bump a from 1.0.0 to 1.0.1")
    github.unknown_reads = unknown_reads

    assert run(workflow(github)) == {1: (verdict, None)}


def test_a_rebase_dependabot_failed_is_asked_again_the_next_day() -> None:
    github = FakeGitHub()
    github.add(1, "bump a from 1.0.0 to 1.0.1", mergeable=False)
    flow = workflow(github, "rebase")

    assert run(flow) == {1: ("REBASE", "rebase")}
    assert run(flow) == {1: ("REBASE", None)}
    github.comment_age = timedelta(days=1)
    actions = [run(flow)[1][1] for _ in range(4)]

    assert actions == ["rebase", "rebase", None, None]


def test_a_comment_is_not_written_again_the_next_day() -> None:
    github = three_pulls()
    flow = workflow(github, "comment")
    run(flow)
    github.comment_age = timedelta(days=1)

    assert {action for _, action in run(flow).values()} == {None}


def test_a_new_commit_is_reviewed_again() -> None:
    github = FakeGitHub()
    github.add(1, "bump a from 1.0.0 to 1.0.1")
    flow = workflow(github, "comment")
    run(flow)
    github.pulls[1]["head"]["sha"] = "sha01"

    assert run(flow) == {1: ("MERGE", "comment")}


def test_the_report_is_archived() -> None:
    flow = workflow(three_pulls())
    run(flow)

    ((prefix, _), content), *others = flow.configuration.storage.objects.items()
    assert prefix == "dependabot/o/app" and not others
    assert len(json.loads(content)["pull_requests"]) == 3
