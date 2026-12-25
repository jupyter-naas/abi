"""Paged reads of the REST issues listing, and rate limits."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import httpx
import pytest
from naas_abi_apps.github.collection.testing import FakeGitHub
from naas_abi_apps.github.integrations.GitHubIntegration import (
    GitHubIntegration,
    GitHubIntegrationConfiguration,
    GitHubRateLimitError,
    GitHubRequestError,
    rate_limit_error,
)
from naas_abi_sdk.jobs import NonRetryable


def issue(number: int, updated: str) -> dict:
    return {"number": number, "updated_at": updated, "title": f"#{number}"}


def integration(github: FakeGitHub, repositories=None) -> GitHubIntegration:
    return GitHubIntegration(
        GitHubIntegrationConfiguration(
            access_token="t", repositories=repositories, transport=github.transport
        )
    )


async def pages(integration: GitHubIntegration, repo: str, **kwargs) -> list[list]:
    return [page async for page in integration.iter_repository_issues(repo, **kwargs)]


def test_every_page_is_read_through_the_link_header_on_the_same_endpoint():
    github = FakeGitHub()
    github.issues["o/app"] = [
        issue(n, f"2026-12-{n:02d}T00:00:00Z") for n in range(1, 6)
    ]

    found = asyncio.run(pages(integration(github, ["o/app"]), "o/app", per_page=2))

    assert [[i["number"] for i in page] for page in found] == [[1, 2], [3, 4], [5]]
    # the next link names /repositories/123: the page number is taken, the
    # endpoint stays the confined one
    assert {r.url.path for r in github.requests} == {"/repos/o/app/issues"}
    params = github.requests[0].url.params
    assert (params["state"], params["sort"], params["direction"]) == (
        "all",
        "updated",
        "asc",
    )
    assert "since" not in params


def test_since_is_sent_in_utc():
    github = FakeGitHub()
    github.issues["o/app"] = [
        issue(1, "2026-12-01T00:00:00Z"),
        issue(2, "2026-12-10T00:00:00Z"),
    ]

    found = asyncio.run(
        pages(
            integration(github),
            "o/app",
            since=datetime(2026, 12, 5, tzinfo=UTC),
        )
    )

    assert [i["number"] for page in found for i in page] == [2]
    assert github.requests[0].url.params["since"] == "2026-12-05T00:00:00Z"


def test_a_repository_outside_the_confinement_is_refused_before_any_request():
    github = FakeGitHub()
    with pytest.raises(ValueError, match="limited to the repositories"):
        asyncio.run(pages(integration(github, ["o/app"]), "o/other"))
    assert github.requests == []


@pytest.mark.parametrize(
    ("status", "headers"),
    [
        (403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1798261200"}),
        (429, {"retry-after": "60"}),
        (403, {"retry-after": "60"}),
    ],
)
def test_a_rate_limit_fails_with_when_to_try_again(status, headers):
    github = FakeGitHub()
    github.fail = (status, headers)

    with pytest.raises(GitHubRateLimitError, match="rate limit reached") as error:
        asyncio.run(pages(integration(github), "o/app"))

    assert error.value.reset_at is not None
    assert "try again after" in str(error.value)


def test_a_plain_forbidden_is_not_a_rate_limit():
    response = httpx.Response(403, headers={"x-ratelimit-remaining": "4999"})
    assert rate_limit_error(response) is None


def test_another_error_status_fails_without_the_query_string():
    github = FakeGitHub()
    github.fail = (500, {})
    with pytest.raises(GitHubRequestError, match="500") as error:
        asyncio.run(pages(integration(github), "o/app"))
    assert error.value.status_code == 500
    assert "per_page" not in str(error.value)


def test_an_unauthorized_listing_carries_its_status():
    github = FakeGitHub()
    github.fail = (401, {})
    with pytest.raises(GitHubRequestError, match="401") as error:
        asyncio.run(pages(integration(github), "o/app"))
    assert error.value.status_code == 401
    assert not isinstance(error.value, NonRetryable)
