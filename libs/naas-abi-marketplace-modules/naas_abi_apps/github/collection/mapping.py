"""Rows and object contents of the collected items: pure functions.

The dataset rows carry the fields people filter and count on; the full item
(body and raw API payload) is one JSON object in object storage, under the
module's own prefix, whose key is the row's ``content_key``::

    applications.github/<owner>/<repo>/issues/<number>.json
    applications.github/<owner>/<repo>/pulls/<number>.json
    applications.github/<owner>/<repo>/commits/<sha>.json     (not collected yet)
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

# The module may write only under its own id (naas_abi_sdk.permissions).
OBJECT_ROOT = "applications.github"

ISSUES = "issues"
PULLS = "pulls"
COMMITS = "commits"


def iso(value: datetime) -> str:
    """``value`` as ISO-8601 UTC with a ``Z`` (``2026-12-21T05:00:00Z``)."""
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(value: Any) -> datetime | None:
    """An ISO-8601 time read back from the dataset or an API (``Z``, an offset,
    or a space instead of ``T``), as an aware datetime; None for nothing."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        moment = value
    else:
        text = str(value).strip().replace(" ", "T")
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        elif len(text) > 3 and text[-3] in "+-" and text[-3:].lstrip("+-").isdigit():
            text += ":00"  # "+00": Postgres-style hours-only offset
        moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def object_key(repository: str, collection: str, identifier: str | int) -> str:
    """``applications.github/<owner>/<repo>/<collection>/<identifier>.json``."""
    return f"{OBJECT_ROOT}/{repository}/{collection}/{identifier}.json"


def split_key(key: str) -> tuple[str, str]:
    """``(prefix, file name)`` of an object key, as ``put_object`` takes them."""
    prefix, _, name = key.rpartition("/")
    return prefix, name


def _login(user: Any) -> str | None:
    return user.get("login") if isinstance(user, dict) else None


def _json_list(values: list[Any]) -> str:
    return json.dumps([value for value in values if value], ensure_ascii=False)


def is_pull_request(issue: dict[str, Any]) -> bool:
    """Whether a REST issue is a pull request (it has a ``pull_request`` key)."""
    return bool(issue.get("pull_request"))


def issue_content_key(repository: str, issue: dict[str, Any]) -> str:
    """A pull request's full content is the one the pull requests collection
    writes (``pulls/<number>.json``); an issue's, ``issues/<number>.json``."""
    collection = PULLS if is_pull_request(issue) else ISSUES
    return object_key(repository, collection, issue["number"])


def issue_row(
    repository: str, issue: dict[str, Any], collected_at: datetime
) -> dict[str, Any]:
    """The ``issues_v1`` row of a REST issue (or pull request)."""
    milestone = issue.get("milestone")
    return {
        "repository": repository,
        "number": int(issue["number"]),
        "node_id": issue.get("node_id"),
        "kind": "pull_request" if is_pull_request(issue) else "issue",
        "title": issue.get("title"),
        "state": issue.get("state"),
        "state_reason": issue.get("state_reason"),
        "author": _login(issue.get("user")),
        "assignees": _json_list([_login(a) for a in issue.get("assignees") or []]),
        "labels": _json_list(
            [
                label.get("name") if isinstance(label, dict) else label
                for label in issue.get("labels") or []
            ]
        ),
        "milestone": milestone.get("title") if isinstance(milestone, dict) else None,
        "comments": int(issue.get("comments") or 0),
        "created_at": issue.get("created_at"),
        "updated_at": issue.get("updated_at"),
        "closed_at": issue.get("closed_at"),
        "url": issue.get("html_url"),
        "content_key": issue_content_key(repository, issue),
        "collected_at": iso(collected_at),
    }


def issue_content(
    repository: str, issue: dict[str, Any], collected_at: datetime
) -> dict[str, Any]:
    """The object of an issue: its body, and the REST payload as it came."""
    return {
        "repository": repository,
        "number": issue["number"],
        "kind": "issue",
        "title": issue.get("title"),
        "body": issue.get("body"),
        "collected_at": iso(collected_at),
        "raw": issue,
    }


def _nodes(connection: Any) -> list[Any]:
    return [n for n in (connection or {}).get("nodes") or [] if n]


def closing_issues(node: dict[str, Any]) -> list[str]:
    """``owner/repo#n`` of each issue a pull request closes when merged."""
    return [
        f"{(issue.get('repository') or {}).get('nameWithOwner')}#{issue['number']}"
        for issue in _nodes(node.get("closingIssuesReferences"))
        if issue.get("number") is not None
    ]


def pull_request_row(
    repository: str, node: dict[str, Any], collected_at: datetime
) -> dict[str, Any]:
    """The ``pull_requests_v1`` row of a GraphQL pull request node."""
    return {
        "repository": repository,
        "number": int(node["number"]),
        "node_id": node.get("id"),
        "title": node.get("title"),
        "state": str(node.get("state") or "").lower() or None,
        "is_draft": bool(node.get("isDraft")),
        "merged_at": node.get("mergedAt"),
        "head_ref": node.get("headRefName"),
        "base_ref": node.get("baseRefName"),
        "author": _login(node.get("author")),
        "closing_issues": _json_list(closing_issues(node)),
        "additions": node.get("additions"),
        "deletions": node.get("deletions"),
        "changed_files": node.get("changedFiles"),
        "created_at": node.get("createdAt"),
        "updated_at": node.get("updatedAt"),
        "closed_at": node.get("closedAt"),
        "url": node.get("url"),
        "content_key": object_key(repository, PULLS, node["number"]),
        "collected_at": iso(collected_at),
    }


def pull_request_content(
    repository: str, node: dict[str, Any], collected_at: datetime
) -> dict[str, Any]:
    """The object of a pull request: its body, and the GraphQL node as it came."""
    return {
        "repository": repository,
        "number": node["number"],
        "kind": "pull_request",
        "title": node.get("title"),
        "body": node.get("body"),
        "collected_at": iso(collected_at),
        "raw": node,
    }


def field_value(value: dict[str, Any]) -> Any:
    """The value of one ProjectV2 field value node (single select: the option
    name, iteration: its title, text, date, number)."""
    for name in ("name", "title", "text", "date", "number"):
        if name in value:
            return value[name]
    return None


def field_values(item: dict[str, Any]) -> dict[str, Any]:
    """Field name -> value of a project item (fields without a name dropped)."""
    values: dict[str, Any] = {}
    for value in _nodes(item.get("fieldValues")):
        field_name = (value.get("field") or {}).get("name")
        if field_name:
            values[field_name] = field_value(value)
    return values


def iteration_of(item: dict[str, Any]) -> str | None:
    """The title of the item's first iteration field value."""
    for value in _nodes(item.get("fieldValues")):
        if value.get("__typename") == "ProjectV2ItemFieldIterationValue":
            return value.get("title")
    return None


def project_item_row(
    project: str, item: dict[str, Any], collected_at: datetime
) -> dict[str, Any]:
    """The ``project_items_v1`` row of a GraphQL ProjectV2 item node."""
    content = item.get("content") or {}
    values = field_values(item)
    status = values.get("Status")
    number = content.get("number")
    return {
        "project": project,
        "item_id": item["id"],
        "content_type": content.get("__typename") or item.get("type"),
        "repository": (content.get("repository") or {}).get("nameWithOwner"),
        "number": int(number) if number is not None else None,
        "title": content.get("title"),
        "status": str(status) if status is not None else None,
        "iteration": iteration_of(item),
        "field_values": json.dumps(values, ensure_ascii=False, sort_keys=True),
        "created_at": item.get("createdAt"),
        "updated_at": item.get("updatedAt"),
        "collected_at": iso(collected_at),
    }


def sync_state_row(
    scope: str,
    last_synced_at: datetime,
    previous: dict[str, Any] | None,
    backfilled: bool,
) -> dict[str, Any]:
    """The ``sync_state_v1`` row of a scope once its rows are written:
    ``backfilled_at`` is this run's start when it collected the whole history,
    else the previous one."""
    return {
        "scope": scope,
        "last_synced_at": iso(last_synced_at),
        "backfilled_at": (
            iso(last_synced_at) if backfilled else (previous or {}).get("backfilled_at")
        ),
    }
