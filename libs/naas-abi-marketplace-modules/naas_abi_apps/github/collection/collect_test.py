"""The collect_github job against a fake GitHub API, dataset and object storage."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

import pytest
from naas_abi_apps.common.testing import (
    FakeDataset,
    fake_engine,
    module_secrets,
)
from naas_abi_apps.github import ABIModule, GitHubConfiguration
from naas_abi_apps.github.collection import COLLECT_JOB
from naas_abi_apps.github.collection.collect import collect
from naas_abi_apps.github.collection.config import GitHubCollectionConfiguration
from naas_abi_apps.github.collection.mapping_test import (
    graphql_pull_request,
    project_item,
    rest_issue,
)
from naas_abi_apps.github.collection.store import CollectionStore
from naas_abi_apps.github.collection.testing import FakeGitHub
from naas_abi_apps.github.integrations.GitHubGraphqlIntegration import (
    GitHubGraphqlIntegration,
    GitHubGraphqlIntegrationConfiguration,
)
from naas_abi_apps.github.integrations.GitHubIntegration import (
    GitHubIntegration,
    GitHubIntegrationConfiguration,
)
from naas_abi_sdk.integration import IntegrationConnectionError
from naas_abi_sdk.jobs import JobContext, NonRetryable

TOKEN = module_secrets("applications.github", {"GITHUB_ACCESS_TOKEN": "t"})


def fake_api() -> FakeGitHub:
    github = FakeGitHub()
    github.issues["o/app"] = [
        rest_issue(1, updated_at="2026-11-01T00:00:00Z"),
        rest_issue(2, updated_at="2026-11-02T00:00:00Z"),
        rest_issue(9, pull_request={"url": "u"}, updated_at="2026-11-03T00:00:00Z"),
    ]
    github.pulls["o/app"] = [graphql_pull_request(9)]
    github.items[("o", 10)] = [project_item()]
    return github


def module_for(github: FakeGitHub, secrets=TOKEN, **collection) -> ABIModule:
    engine = fake_engine(secrets)
    engine.services.dataset = FakeDataset()
    configuration = GitHubConfiguration(
        collection=GitHubCollectionConfiguration(**collection)
    )
    module = ABIModule(engine, configuration)
    module.http_transport = github.transport
    module.on_load()
    return module


def context(payload=None) -> JobContext:
    return JobContext(
        run_id=f"{COLLECT_JOB}:1",
        job=COLLECT_JOB,
        attempt=1,
        trigger={},
        payload=payload or {},
    )


def run(module: ABIModule, payload=None) -> tuple[JobContext, dict]:
    ctx = context(payload)
    result = asyncio.run(module._job_handlers[COLLECT_JOB](ctx))
    return ctx, result


def dataset(module) -> FakeDataset:
    return module.engine.services.dataset


def objects(module) -> dict[str, dict]:
    return {
        f"{prefix}/{key}": json.loads(content)
        for (
            prefix,
            key,
        ), content in module.engine.services.object_storage.objects.items()
    }


EVERYTHING = {"repositories": ["o/app"], "projects": [{"owner": "o", "number": 10}]}


def test_the_first_run_collects_the_whole_history_into_the_tables():
    github = fake_api()
    module = module_for(github, **EVERYTHING)

    ctx, result = run(module)

    assert ctx.skipped is None
    store = dataset(module)
    assert sorted(r["number"] for r in store.rows("issues_v1")) == [1, 2, 9]
    assert [r["number"] for r in store.rows("pull_requests_v1")] == [9]
    assert [r["item_id"] for r in store.rows("project_items_v1")] == ["PVTI_1"]
    # no mark yet: the whole history
    assert "since" not in github.rest_requests()[0].url.params
    states = {r["scope"]: r for r in store.rows("sync_state_v1")}
    assert set(states) == {"repo:o/app", "project:o#10"}
    assert (
        states["repo:o/app"]["backfilled_at"] == states["repo:o/app"]["last_synced_at"]
    )
    assert result["repositories"]["o/app"]["issues"] == 3
    assert any("o/app: 3 issues, 1 pull requests" in line for line in ctx.logs)


def test_the_full_content_goes_to_object_storage_under_the_module_prefix():
    github = fake_api()
    module = module_for(github, **EVERYTHING)

    run(module)

    stored = objects(module)
    assert set(stored) == {
        "applications.github/o/app/issues/1.json",
        "applications.github/o/app/issues/2.json",
        "applications.github/o/app/pulls/9.json",
    }
    assert stored["applications.github/o/app/issues/1.json"]["body"] == "The body"
    assert stored["applications.github/o/app/pulls/9.json"]["raw"]["number"] == 9
    # every row points to an object that exists
    for table in ("issues_v1", "pull_requests_v1"):
        for row in dataset(module).rows(table):
            assert row["content_key"] in stored


def test_the_next_run_asks_only_what_changed_since_the_previous_one():
    github = fake_api()
    module = module_for(github, **EVERYTHING)
    run(module)
    mark = dataset(module).rows("sync_state_v1")[0]["last_synced_at"]
    github.requests.clear()

    run(module)

    assert github.rest_requests()[0].url.params["since"] == mark
    assert len(dataset(module).rows("issues_v1")) == 3


def test_a_second_run_over_the_same_items_updates_rows_instead_of_adding_them():
    github = fake_api()
    module = module_for(github, **EVERYTHING)
    run(module)
    counts = {
        t: len(dataset(module).rows(t))
        for t in ("issues_v1", "pull_requests_v1", "project_items_v1", "sync_state_v1")
    }
    github.issues["o/app"][0]["title"] = "Renamed"

    run(module, {"backfill": True})

    assert {t: len(dataset(module).rows(t)) for t in counts} == counts
    titles = {r["number"]: r["title"] for r in dataset(module).rows("issues_v1")}
    assert titles[1] == "Renamed"
    assert "since" not in github.rest_requests()[-1].url.params


def test_a_run_that_fails_half_way_leaves_the_mark_where_it_was():
    github = fake_api()
    github.fail_graphql = True
    module = module_for(github, repositories=["o/app"])

    with pytest.raises(IntegrationConnectionError):
        run(module)

    assert dataset(module).rows("sync_state_v1") == []
    github.fail_graphql = False
    github.requests.clear()
    run(module)
    # still the first collection: from the beginning
    assert "since" not in github.rest_requests()[0].url.params


def test_rows_are_written_in_batches():
    github = FakeGitHub()
    github.issues["o/app"] = [
        rest_issue(n, updated_at=f"2026-11-01T00:00:{n:02d}Z") for n in range(1, 6)
    ]
    github.pulls["o/app"] = []
    fake = FakeDataset()
    store = CollectionStore(fake, fake_engine().services.object_storage, batch_size=2)
    rest = GitHubIntegration(
        GitHubIntegrationConfiguration(access_token="t", transport=github.transport)
    )
    graphql = GitHubGraphqlIntegration(
        GitHubGraphqlIntegrationConfiguration(
            access_token="t", transport=github.transport
        )
    )

    asyncio.run(
        collect(
            GitHubCollectionConfiguration(repositories=["o/app"]),
            rest,
            graphql,
            store,
            clock=lambda: datetime(2026, 12, 21, tzinfo=UTC),
        )
    )

    assert [(name, n) for name, n, _ in fake.writes if name == "issues_v1"] == [
        ("issues_v1", 2),
        ("issues_v1", 2),
        ("issues_v1", 1),
    ]
    assert all(mode == "upsert" for _, _, mode in fake.writes)
    # the mark is the last write
    assert fake.writes[-1][0] == "sync_state_v1"


def test_without_a_repository_the_run_is_skipped():
    module = module_for(FakeGitHub())

    ctx, result = run(module)

    assert ctx.skipped and "No GitHub repository" in ctx.skipped
    assert result == {"skipped": True}


@pytest.mark.parametrize("status", [401, 403])
def test_an_unauthorized_or_forbidden_github_answer_is_not_retried(status):
    github = fake_api()
    github.fail = (status, {"x-ratelimit-remaining": "4999"})
    module = module_for(github, repositories=["o/app"])

    with pytest.raises(NonRetryable, match=str(status)):
        run(module)


def test_a_rate_limit_is_retried():
    github = fake_api()
    github.fail = (403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1798261200"})
    module = module_for(github, repositories=["o/app"])

    with pytest.raises(IntegrationConnectionError, match="rate limit"):
        run(module)


def test_without_the_token_only_the_job_fails():
    github = fake_api()
    module = module_for(github, secrets={}, repositories=["o/app"])

    asyncio.run(module.on_initialized())  # the module and its agent start

    with pytest.raises(NonRetryable, match="applications.github/GITHUB_ACCESS_TOKEN"):
        run(module)
    assert github.requests == []


def test_a_repository_outside_the_agent_repositories_is_refused():
    github = fake_api()
    engine = fake_engine(TOKEN)
    engine.services.dataset = FakeDataset()
    module = ABIModule(
        engine,
        GitHubConfiguration(
            repositories="o/app",
            collection=GitHubCollectionConfiguration(repositories=["o/other"]),
        ),
    )
    module.http_transport = github.transport
    module.on_load()

    with pytest.raises(NonRetryable, match="limited to the repositories"):
        run(module)
    assert github.requests == []


def test_the_tables_are_created_once():
    github = fake_api()
    module = module_for(github, **EVERYTHING)
    run(module)
    run(module)
    assert {name for (_, name) in dataset(module).specs} == {
        "issues_v1",
        "pull_requests_v1",
        "project_items_v1",
        "sync_state_v1",
    }
