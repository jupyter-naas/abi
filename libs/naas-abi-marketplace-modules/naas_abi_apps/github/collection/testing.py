"""A fake GitHub API for the collection's offline tests (``httpx.MockTransport``).

REST ``GET /repos/<owner>/<repo>/issues`` (``since``, ``page``, ``per_page``,
a ``Link`` next header naming the repository by id, as GitHub does) and the
GraphQL pull request and project item queries, with cursors.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

API = "https://api.github.com"


def _time(value: str) -> str:
    return value.replace("Z", "+00:00")


class FakeGitHub:
    def __init__(self) -> None:
        self.issues: dict[str, list[dict[str, Any]]] = {}
        self.pulls: dict[str, list[dict[str, Any]]] = {}
        self.items: dict[tuple[str, int], list[dict[str, Any]]] = {}
        self.requests: list[httpx.Request] = []
        # Answer every request with this status and these headers.
        self.fail: tuple[int, dict[str, str]] | None = None
        # Fail the GraphQL requests only (a crash after the issues).
        self.fail_graphql = False

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def rest_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path != "/graphql"]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail is not None:
            status, headers = self.fail
            return httpx.Response(status, headers=headers, json={"message": "no"})
        if request.url.path == "/graphql":
            if self.fail_graphql:
                return httpx.Response(502, json={"message": "bad gateway"})
            return self.graphql(json.loads(request.content))
        parts = request.url.path.strip("/").split("/")
        if len(parts) == 4 and parts[0] == "repos" and parts[3] == "issues":
            return self.list_issues(f"{parts[1]}/{parts[2]}", request.url.params)
        return httpx.Response(404, json={"message": "Not Found"})

    def list_issues(self, repository: str, params: Any) -> httpx.Response:
        since = params.get("since")
        issues = sorted(
            (
                issue
                for issue in self.issues.get(repository, [])
                if not since or _time(issue["updated_at"]) >= _time(since)
            ),
            key=lambda issue: issue["updated_at"],
        )
        page, per_page = int(params.get("page", 1)), int(params.get("per_page", 30))
        chunk = issues[(page - 1) * per_page : page * per_page]
        headers = {}
        if page * per_page < len(issues):
            headers["Link"] = (
                f"<{API}/repositories/123/issues?page={page + 1}&per_page={per_page}>; "
                'rel="next"'
            )
        return httpx.Response(200, headers=headers, json=chunk)

    def graphql(self, body: dict[str, Any]) -> httpx.Response:
        variables = body.get("variables") or {}
        first = int(variables.get("first") or 100)
        start = int(variables.get("after") or 0)
        if "pullRequests" in body["query"]:
            repository = f"{variables['owner']}/{variables['name']}"
            if repository not in self.pulls and repository not in self.issues:
                return httpx.Response(200, json={"data": {"repository": None}})
            nodes = sorted(
                self.pulls.get(repository, []),
                key=lambda pr: pr["updatedAt"],
                reverse=True,
            )
            return httpx.Response(
                200,
                json={
                    "data": {"repository": {"pullRequests": _page(nodes, start, first)}}
                },
            )
        key = (variables["org"], int(variables["number"]))
        if key not in self.items:
            return httpx.Response(
                200, json={"data": {"organization": {"projectV2": None}}}
            )
        project = {"title": "Board", "items": _page(self.items[key], start, first)}
        return httpx.Response(
            200, json={"data": {"organization": {"projectV2": project}}}
        )


def _page(nodes: list[dict[str, Any]], start: int, first: int) -> dict[str, Any]:
    end = start + first
    return {
        "pageInfo": {"hasNextPage": end < len(nodes), "endCursor": str(end)},
        "nodes": nodes[start:end],
    }
