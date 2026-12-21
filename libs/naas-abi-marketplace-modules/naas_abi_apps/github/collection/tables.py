"""The collection's dataset tables, in the module's own namespace.

Over NATS a module account's ``default`` namespace is its own
(``m_<id>_<digest>``): only the module writes it, and a workspace reads it
once its offer gives it the module's dataset namespace. The tables are created
when missing; a schema change is a new table (``*_v2``), never a migration.

Lists and objects are JSON strings; timestamps are ISO-8601 UTC.
"""

from __future__ import annotations

from naas_abi_sdk.services.models import ColumnSpec, DatasetSpec

GITHUB_DATASET_NAMESPACE = "default"

ISSUES_V1 = "issues_v1"
PULL_REQUESTS_V1 = "pull_requests_v1"
PROJECT_ITEMS_V1 = "project_items_v1"
SYNC_STATE_V1 = "sync_state_v1"


def _spec(name: str, columns: list[tuple[str, str]], key: list[str]) -> DatasetSpec:
    return DatasetSpec(
        name=name,
        namespace=GITHUB_DATASET_NAMESPACE,
        columns=[ColumnSpec(name=column, type=kind) for column, kind in columns],
        primary_key=key,
    )


TABLE_SPECS: tuple[DatasetSpec, ...] = (
    # Issues and pull requests as the REST issues listing returns them.
    _spec(
        ISSUES_V1,
        [
            ("repository", "string"),  # owner/repo
            ("number", "integer"),
            ("node_id", "string"),
            ("kind", "string"),  # issue | pull_request
            ("title", "string"),
            ("state", "string"),  # open | closed
            ("state_reason", "string"),  # completed | not_planned | reopened
            ("author", "string"),
            ("assignees", "string"),  # JSON list of logins
            ("labels", "string"),  # JSON list of label names
            ("milestone", "string"),
            ("comments", "integer"),
            ("created_at", "timestamp"),
            ("updated_at", "timestamp"),
            ("closed_at", "timestamp"),
            ("url", "string"),
            ("content_key", "string"),  # object key of the full item
            ("collected_at", "timestamp"),
        ],
        ["repository", "number"],
    ),
    _spec(
        PULL_REQUESTS_V1,
        [
            ("repository", "string"),
            ("number", "integer"),
            ("node_id", "string"),
            ("title", "string"),
            ("state", "string"),  # open | closed | merged
            ("is_draft", "boolean"),
            ("merged_at", "timestamp"),
            ("head_ref", "string"),
            ("base_ref", "string"),
            ("author", "string"),
            ("closing_issues", "string"),  # JSON list of "owner/repo#n"
            ("additions", "integer"),
            ("deletions", "integer"),
            ("changed_files", "integer"),
            ("created_at", "timestamp"),
            ("updated_at", "timestamp"),
            ("closed_at", "timestamp"),
            ("url", "string"),
            ("content_key", "string"),
            ("collected_at", "timestamp"),
        ],
        ["repository", "number"],
    ),
    _spec(
        PROJECT_ITEMS_V1,
        [
            ("project", "string"),  # owner#number
            ("item_id", "string"),
            ("content_type", "string"),  # Issue | PullRequest | DraftIssue
            ("repository", "string"),
            ("number", "integer"),
            ("title", "string"),
            ("status", "string"),
            ("iteration", "string"),
            ("field_values", "string"),  # JSON object: field name -> value
            ("created_at", "timestamp"),
            ("updated_at", "timestamp"),
            ("collected_at", "timestamp"),
        ],
        ["project", "item_id"],
    ),
    # One row per repository ("repo:owner/repo") and board ("project:owner#n").
    _spec(
        SYNC_STATE_V1,
        [
            ("scope", "string"),
            ("last_synced_at", "timestamp"),
            ("backfilled_at", "timestamp"),
        ],
        ["scope"],
    ),
)

TABLE_PRIMARY_KEYS: dict[str, tuple[str, ...]] = {
    spec.name: tuple(spec.primary_key) for spec in TABLE_SPECS
}
