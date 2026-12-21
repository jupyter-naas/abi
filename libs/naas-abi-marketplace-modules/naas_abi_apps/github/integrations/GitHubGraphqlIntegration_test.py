"""Paged GraphQL reads of the collection: pull requests and project items."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import httpx
import pytest
from naas_abi_apps.github.collection.testing import FakeGitHub
from naas_abi_apps.github.integrations.GitHubGraphqlIntegration import (
    PULL_REQUESTS_QUERY,
    GitHubGraphqlIntegration,
    GitHubGraphqlIntegrationConfiguration,
)
from naas_abi_apps.github.integrations.GitHubIntegration import (
    GitHubRateLimitError,
    GitHubRequestError,
)
from naas_abi_sdk.integration import IntegrationConnectionError


def graphql(transport) -> GitHubGraphqlIntegration:
    return GitHubGraphqlIntegration(
        GitHubGraphqlIntegrationConfiguration(access_token="t", transport=transport)
    )


def pull(number: int, updated: str) -> dict:
    return {"number": number, "updatedAt": updated}


async def collect(iterator) -> list[list]:
    return [page async for page in iterator]


def test_every_pull_request_page_is_read_without_since():
    github = FakeGitHub()
    github.pulls["o/app"] = [pull(n, f"2026-12-{n:02d}T00:00:00Z") for n in range(1, 6)]
    pages = asyncio.run(
        collect(
            graphql(github.transport).iter_repository_pull_requests(
                "o", "app", per_page=2
            )
        )
    )
    assert [[p["number"] for p in page] for page in pages] == [[5, 4], [3, 2], [1]]


def test_pull_requests_stop_at_the_first_one_updated_before_since():
    github = FakeGitHub()
    github.pulls["o/app"] = [pull(n, f"2026-12-{n:02d}T00:00:00Z") for n in range(1, 6)]
    pages = asyncio.run(
        collect(
            graphql(github.transport).iter_repository_pull_requests(
                "o", "app", since=datetime(2026, 12, 4, tzinfo=UTC), per_page=2
            )
        )
    )
    assert [p["number"] for page in pages for p in page] == [5, 4]
    # the second page held the one before the mark: no third request
    assert len(github.requests) == 2


def test_project_items_are_read_page_by_page():
    github = FakeGitHub()
    github.items[("o", 10)] = [{"id": f"PVTI_{n}"} for n in range(5)]
    pages = asyncio.run(
        collect(graphql(github.transport).iter_project_items("o", 10, per_page=2))
    )
    assert [len(page) for page in pages] == [2, 2, 1]


def test_an_unknown_project_or_repository_fails_clearly():
    github = FakeGitHub()
    with pytest.raises(IntegrationConnectionError, match="project o#3 not found"):
        asyncio.run(collect(graphql(github.transport).iter_project_items("o", 3)))
    with pytest.raises(IntegrationConnectionError, match="repository o/none"):
        asyncio.run(
            collect(
                graphql(github.transport).iter_repository_pull_requests("o", "none")
            )
        )


def answering(body: dict, status: int = 200, headers=None) -> httpx.MockTransport:
    return httpx.MockTransport(
        lambda request: httpx.Response(status, headers=headers or {}, json=body)
    )


def test_a_rate_limited_graphql_error_is_a_rate_limit():
    transport = answering({"errors": [{"type": "RATE_LIMITED", "message": "slow"}]})
    with pytest.raises(GitHubRateLimitError):
        asyncio.run(graphql(transport).query_data("query { viewer { login } }"))


def test_a_rate_limited_status_is_a_rate_limit():
    transport = answering({}, 403, {"x-ratelimit-remaining": "0"})
    with pytest.raises(GitHubRateLimitError, match="GraphQL API rate limit"):
        asyncio.run(graphql(transport).query_data("query { viewer { login } }"))


def test_the_pull_request_listing_does_not_ask_for_diff_stats():
    # GitHub answers 502 when a page of pull requests asks for additions,
    # deletions or changedFiles.
    assert "additions" not in PULL_REQUESTS_QUERY
    assert "deletions" not in PULL_REQUESTS_QUERY
    assert "changedFiles" not in PULL_REQUESTS_QUERY


def test_an_unauthorized_graphql_status_carries_its_code():
    transport = answering({}, 401)
    with pytest.raises(GitHubRequestError, match="401") as error:
        asyncio.run(graphql(transport).query_data("query { viewer { login } }"))
    assert error.value.status_code == 401


def test_other_graphql_errors_raise_with_their_messages():
    transport = answering({"errors": [{"message": "Field 'x' doesn't exist"}]})
    with pytest.raises(IntegrationConnectionError, match="Field 'x'"):
        asyncio.run(graphql(transport).query_data("query { x }"))


def test_execute_query_still_returns_graphql_errors_as_before():
    transport = answering({"errors": [{"message": "nope"}]})
    result = asyncio.run(graphql(transport).execute_query("query { x }"))
    assert result == {"error": [{"message": "nope"}]}
