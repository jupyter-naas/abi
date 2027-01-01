"""Rows, object keys and contents of the collected items."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from naas_abi_apps.github.collection.mapping import (
    issue_content,
    issue_row,
    object_key,
    parse_time,
    project_item_row,
    pull_request_row,
    split_key,
    sync_state_row,
)
from naas_abi_apps.github.collection.tables import TABLE_SPECS

NOW = datetime(2026, 12, 21, 5, 0, tzinfo=UTC)


def rest_issue(number=7, **extra):
    return {
        "number": number,
        "node_id": f"I_{number}",
        "title": "Collect GitHub",
        "body": "The body",
        "state": "closed",
        "state_reason": "completed",
        "user": {"login": "ana"},
        "assignees": [{"login": "bob"}, {"login": "eve"}],
        "labels": [{"name": "feature"}, {"name": "github"}],
        "milestone": {"title": "Q1"},
        "comments": 3,
        "created_at": "2026-12-01T10:00:00Z",
        "updated_at": "2026-12-20T10:00:00Z",
        "closed_at": "2026-12-20T10:00:00Z",
        "html_url": f"https://github.com/o/app/issues/{number}",
        **extra,
    }


def columns(table):
    return {c.name for s in TABLE_SPECS if s.name == table for c in s.columns}


def test_an_issue_row_has_every_column_of_its_table():
    row = issue_row("o/app", rest_issue(), NOW)
    assert set(row) == columns("issues_v1")
    assert row["kind"] == "issue" and row["author"] == "ana"
    assert json.loads(row["assignees"]) == ["bob", "eve"]
    assert json.loads(row["labels"]) == ["feature", "github"]
    assert row["milestone"] == "Q1" and row["comments"] == 3
    assert row["content_key"] == "applications.github/o/app/issues/7.json"
    assert row["collected_at"] == "2026-12-21T05:00:00Z"


def test_a_pull_request_in_the_issues_listing_points_to_its_pulls_object():
    row = issue_row("o/app", rest_issue(8, pull_request={"url": "u"}), NOW)
    assert row["kind"] == "pull_request"
    assert row["content_key"] == "applications.github/o/app/pulls/8.json"


def test_an_issue_without_people_or_milestone():
    row = issue_row(
        "o/app", rest_issue(assignees=None, labels=[], milestone=None, user=None), NOW
    )
    assert row["assignees"] == "[]" and row["labels"] == "[]"
    assert row["milestone"] is None and row["author"] is None


def test_the_content_keeps_the_body_and_the_raw_payload():
    issue = rest_issue()
    content = issue_content("o/app", issue, NOW)
    assert content["body"] == "The body" and content["raw"] == issue


def test_object_keys_stay_under_the_module_prefix_and_leave_room_for_commits():
    key = object_key("o/app", "commits", "abc123")
    assert key == "applications.github/o/app/commits/abc123.json"
    assert split_key(key) == ("applications.github/o/app/commits", "abc123.json")


def graphql_pull_request(number=9, **extra):
    return {
        "id": f"PR_{number}",
        "number": number,
        "title": "Add the job",
        "body": "Closes #7",
        "state": "MERGED",
        "isDraft": False,
        "mergedAt": "2026-12-20T11:00:00Z",
        "headRefName": "2146-collect",
        "baseRefName": "main",
        "author": {"login": "ana"},
        "additions": 10,
        "deletions": 2,
        "changedFiles": 3,
        "createdAt": "2026-12-19T10:00:00Z",
        "updatedAt": "2026-12-20T11:00:00Z",
        "closedAt": "2026-12-20T11:00:00Z",
        "url": f"https://github.com/o/app/pull/{number}",
        "closingIssuesReferences": {
            "nodes": [
                {"number": 7, "repository": {"nameWithOwner": "o/app"}},
                {"number": 3, "repository": {"nameWithOwner": "o/other"}},
            ]
        },
        **extra,
    }


def test_a_pull_request_row_names_the_issues_it_closes():
    row = pull_request_row("o/app", graphql_pull_request(), NOW)
    assert set(row) == columns("pull_requests_v1")
    assert row["state"] == "merged" and row["is_draft"] is False
    assert json.loads(row["closing_issues"]) == ["o/app#7", "o/other#3"]
    assert row["content_key"] == "applications.github/o/app/pulls/9.json"


def project_item(**content):
    return {
        "id": "PVTI_1",
        "type": "ISSUE",
        "createdAt": "2026-12-01T10:00:00Z",
        "updatedAt": "2026-12-20T10:00:00Z",
        "content": content
        or {
            "__typename": "Issue",
            "number": 7,
            "title": "Collect GitHub",
            "repository": {"nameWithOwner": "o/app"},
        },
        "fieldValues": {
            "nodes": [
                {
                    "__typename": "ProjectV2ItemFieldSingleSelectValue",
                    "name": "In progress",
                    "field": {"name": "Status"},
                },
                {
                    "__typename": "ProjectV2ItemFieldIterationValue",
                    "title": "Sprint 12",
                    "startDate": "2026-12-15",
                    "field": {"name": "Sprint"},
                },
                {
                    "__typename": "ProjectV2ItemFieldNumberValue",
                    "number": 3.0,
                    "field": {"name": "Estimate"},
                },
                {
                    "__typename": "ProjectV2ItemFieldDateValue",
                    "date": "2026-12-31",
                    "field": {"name": "Due"},
                },
                {
                    "__typename": "ProjectV2ItemFieldTextValue",
                    "text": "Collect GitHub",
                    "field": {"name": "Title"},
                },
                {},  # a field type the query does not ask for
            ]
        },
    }


def test_a_project_item_row_carries_status_iteration_and_every_field():
    row = project_item_row("o#10", project_item(), NOW)
    assert set(row) == columns("project_items_v1")
    assert (row["project"], row["item_id"]) == ("o#10", "PVTI_1")
    assert row["content_type"] == "Issue"
    assert (row["repository"], row["number"]) == ("o/app", 7)
    assert (row["status"], row["iteration"]) == ("In progress", "Sprint 12")
    assert json.loads(row["field_values"]) == {
        "Status": "In progress",
        "Sprint": "Sprint 12",
        "Estimate": 3.0,
        "Due": "2026-12-31",
        "Title": "Collect GitHub",
    }


def test_a_draft_issue_has_no_repository_nor_number():
    row = project_item_row(
        "o#10", project_item(__typename="DraftIssue", title="Idea"), NOW
    )
    assert row["content_type"] == "DraftIssue" and row["title"] == "Idea"
    assert row["repository"] is None and row["number"] is None


def test_the_sync_mark_keeps_the_previous_backfill_unless_this_run_was_one():
    previous = {"backfilled_at": "2026-12-01T05:00:00Z"}
    assert sync_state_row("repo:o/app", NOW, previous, backfilled=False) == {
        "scope": "repo:o/app",
        "last_synced_at": "2026-12-21T05:00:00Z",
        "backfilled_at": "2026-12-01T05:00:00Z",
    }
    row = sync_state_row("repo:o/app", NOW, previous, backfilled=True)
    assert row["backfilled_at"] == "2026-12-21T05:00:00Z"


def test_times_read_back_in_any_iso_form():
    for text in (
        "2026-12-21T05:00:00Z",
        "2026-12-21 05:00:00+00",
        "2026-12-21T05:00:00+00:00",
        "2026-12-21T05:00:00",
    ):
        assert parse_time(text) == NOW
    assert parse_time(None) is None and parse_time("") is None
