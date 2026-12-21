"""The ``collect_github`` job: issues, pull requests and project items.

Per repository: the issues (REST, the least recently updated first, ``since``
the previous run's start) and the pull requests (GraphQL, the most recently
updated first, down to that mark); per project board: every item. Each item's
full content goes to object storage before its row is written, and a scope's
``sync_state_v1`` mark moves only after its rows are written: a run that
stops half-way collects again from the previous mark.

No mark (the first run), or ``{"backfill": true}`` in the run's input:
the whole history.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from naas_abi_apps.common.agents import read_secrets, secret_key
from naas_abi_apps.github.collection.config import GitHubCollectionConfiguration
from naas_abi_apps.github.collection.mapping import (
    PULLS,
    is_pull_request,
    issue_content,
    issue_row,
    object_key,
    parse_time,
    project_item_row,
    pull_request_content,
    pull_request_row,
    sync_state_row,
)
from naas_abi_apps.github.collection.store import CollectionStore
from naas_abi_apps.github.collection.tables import (
    ISSUES_V1,
    PROJECT_ITEMS_V1,
    PULL_REQUESTS_V1,
)
from naas_abi_apps.github.integrations.GitHubGraphqlIntegration import (
    GitHubGraphqlIntegration,
    GitHubGraphqlIntegrationConfiguration,
)
from naas_abi_apps.github.integrations.GitHubIntegration import (
    GitHubIntegration,
    GitHubIntegrationConfiguration,
    GitHubRateLimitError,
    GitHubRequestError,
    checked_endpoint,
)
from naas_abi_sdk.jobs import JobContext, NonRetryable

Clock = Callable[[], datetime]


def _now() -> datetime:
    return datetime.now(UTC)


def repository_scope(repository: str) -> str:
    return f"repo:{repository}"


def project_scope(project: str) -> str:
    return f"project:{project}"


def since_mark(state: dict[str, Any] | None, backfill: bool) -> datetime | None:
    """Where a scope's collection starts: None (the whole history) on a
    backfill or without a mark, else the previous run's start."""
    if backfill or not state:
        return None
    return parse_time(state.get("last_synced_at"))


async def collect_repository(
    rest: GitHubIntegration,
    graphql: GitHubGraphqlIntegration,
    store: CollectionStore,
    repository: str,
    state: dict[str, Any] | None,
    *,
    backfill: bool,
    clock: Clock = _now,
) -> dict[str, Any]:
    """Collect one repository's issues and pull requests, then move its mark."""
    started = clock()
    since = since_mark(state, backfill)
    counts = {"issues": 0, "pull_requests": 0}
    async for page in rest.iter_repository_issues(repository, since=since):
        for issue in page:
            row = issue_row(repository, issue, started)
            # A pull request's content is written below, from GraphQL.
            if not is_pull_request(issue):
                await store.put_content(
                    row["content_key"], issue_content(repository, issue, started)
                )
            await store.add(ISSUES_V1, row)
            counts["issues"] += 1
    owner, name = repository.split("/", 1)
    async for nodes in graphql.iter_repository_pull_requests(owner, name, since=since):
        for node in nodes:
            await store.put_content(
                object_key(repository, PULLS, node["number"]),
                pull_request_content(repository, node, started),
            )
            await store.add(
                PULL_REQUESTS_V1, pull_request_row(repository, node, started)
            )
            counts["pull_requests"] += 1
    await store.write_sync_state(
        sync_state_row(
            repository_scope(repository), started, state, backfilled=since is None
        )
    )
    return {**counts, "since": since.isoformat() if since else None}


async def collect_project(
    graphql: GitHubGraphqlIntegration,
    store: CollectionStore,
    owner: str,
    number: int,
    state: dict[str, Any] | None,
    *,
    clock: Clock = _now,
) -> dict[str, Any]:
    """Collect every item of one project board, then move its mark."""
    started = clock()
    project = f"{owner}#{number}"
    items = 0
    async for nodes in graphql.iter_project_items(owner, number):
        for node in nodes:
            await store.add(PROJECT_ITEMS_V1, project_item_row(project, node, started))
            items += 1
    await store.write_sync_state(
        sync_state_row(project_scope(project), started, state, backfilled=True)
    )
    return {"items": items}


async def collect(
    configuration: GitHubCollectionConfiguration,
    rest: GitHubIntegration,
    graphql: GitHubGraphqlIntegration,
    store: CollectionStore,
    *,
    backfill: bool = False,
    log: Callable[[str], None] = lambda message: None,
    clock: Clock = _now,
) -> dict[str, Any]:
    """Collect every configured repository and board; a summary per scope."""
    await store.ensure_tables()
    states = await store.sync_states()
    summary: dict[str, Any] = {"backfill": backfill, "repositories": {}, "projects": {}}
    for repository in configuration.repositories:
        result = await collect_repository(
            rest,
            graphql,
            store,
            repository,
            states.get(repository_scope(repository)),
            backfill=backfill,
            clock=clock,
        )
        log(
            f"{repository}: {result['issues']} issues, {result['pull_requests']} "
            f"pull requests (since {result['since'] or 'the beginning'})"
        )
        summary["repositories"][repository] = result
    for project in configuration.projects:
        result = await collect_project(
            graphql,
            store,
            project.owner,
            project.number,
            states.get(project_scope(project.scope)),
            clock=clock,
        )
        log(f"project {project.scope}: {result['items']} items")
        summary["projects"][project.scope] = result
    summary["objects"] = store.objects
    summary["rows"] = dict(store.written)
    return summary


async def run_collect_github(module: Any, ctx: JobContext) -> dict[str, Any]:
    """The job's body: skip when nothing is configured, fail (at once, no
    retry) without a token, else collect."""
    from naas_abi_apps.github import MODULE_ID

    configuration = module.configuration
    collection: GitHubCollectionConfiguration = configuration.collection
    if not collection.configured:
        ctx.skip("No GitHub repository or project configured (collection)")
        return {"skipped": True}
    name = configuration.access_token_secret
    token = (await read_secrets(module.engine, {"token": name}, module_id=MODULE_ID))[
        "token"
    ]
    if not token:
        raise NonRetryable(
            f"GitHub collection needs a token: set the engine secret "
            f"{secret_key(MODULE_ID, name)} (a token that reads the configured "
            "repositories and project boards)"
        )
    allowed = configuration.repository_list()
    for repository in collection.repositories:
        try:
            checked_endpoint(f"/repos/{repository}", allowed)
        except ValueError as exc:
            raise NonRetryable(f"collection.repositories: {exc}") from None
    transport = getattr(module, "http_transport", None)
    rest = GitHubIntegration(
        GitHubIntegrationConfiguration(
            access_token=token,
            repositories=allowed or list(collection.repositories),
            transport=transport,
        )
    )
    graphql = GitHubGraphqlIntegration(
        GitHubGraphqlIntegrationConfiguration(access_token=token, transport=transport)
    )
    store = CollectionStore(
        module.engine.services.dataset, module.engine.services.object_storage
    )
    backfill = bool((ctx.payload or {}).get("backfill"))
    try:
        return await collect(
            collection, rest, graphql, store, backfill=backfill, log=ctx.log
        )
    except GitHubRateLimitError:
        raise
    except GitHubRequestError as exc:
        # A bad token or a missing scope will not heal on the next attempt.
        if exc.status_code in (401, 403):
            raise NonRetryable(str(exc)) from None
        raise
