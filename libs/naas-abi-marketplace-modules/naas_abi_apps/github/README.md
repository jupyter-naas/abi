# GitHub (`applications.github`)

A remote module: the `GitHub` agent (REST and GraphQL tools, confined by
`agent_write_tools` and `repositories`, see the package README) and the
`collect_github` job, which collects the issues, pull requests and project
board items of the repositories you list into the module's dataset.

The token is the engine secret `applications.github/GITHUB_ACCESS_TOKEN` (name
set by `access_token_secret`). It must read the listed repositories, and the
organization's projects for the boards (classic token: `repo`, `read:org`,
`read:project`; fine-grained: Issues, Pull requests and Metadata read on the
repositories, Projects read on the organization).

## Configuration

```yaml
# github.yaml, pointed at by GITHUB_CONFIG_FILE
# (or the config: block of a modules: entry, copied as it is)
repositories: ""                  # the agent's confinement, comma-separated
collection:
  repositories:                   # "owner/repo"
    - jupyter-naas/abi
  projects:                       # organization project boards (ProjectV2)
    - owner: jupyter-naas
      number: 10
  cron: "0 5 * * *"               # UTC; 5 or 6 fields, or @daily...; default 05:00
  enabled: true                   # default: true when something is listed
```

As a variable: `GITHUB_COLLECTION='{"repositories": ["jupyter-naas/abi"],
"projects": [{"owner": "jupyter-naas", "number": 10}]}'`.

When `repositories` (the agent's confinement) is set, every collected
repository must be in it; the job refuses the others. A bad entry (not
`owner/repo`, a duplicate, a cron of another shape) stops the module at
start, as any configuration error.

## The job

`collect_github` is declared in `on_load` from `collection` (its schedule
comes from the configuration):

- schedule: `collection.cron` in UTC, by default every day at 05:00 (the NATS
  schedule `0 0 5 * * *`); no schedule when nothing is listed or
  `enabled: false` (a manual run from Nexus > Orchestrations still works);
- one run at a time (`skip_if_running`: an overlapping tick ends SKIPPED),
  1 h timeout, 3 attempts (a rate limit or a network error is retried);
- nothing listed: the run ends SKIPPED;
- no token: the run FAILS at once with the secret's name; the module, its
  agent and the workspace start as before;
- a rate limit (403 or 429 with `retry-after` / `x-ratelimit-reset`, or a
  GraphQL `RATE_LIMITED` error) fails the attempt with when to try again;
- a 401, or a 403 that is not a rate limit, fails the run at once: another
  attempt with the same token would get the same answer.

Each run, per repository:

1. issues (pull requests included) through REST `GET /repos/{owner}/{repo}/issues`
   (`state=all&sort=updated&direction=asc&per_page=100`, `since` the previous
   run's start), every page;
2. pull requests through GraphQL (`pullRequests`, the most recently updated
   first, 100 per page), down to the previous run's start, with the issues each
   one closes (`closingIssuesReferences`);

and per project board, every item (GraphQL `organization.projectV2.items`,
100 per page) with its field values.

**Backfill.** A repository with no mark (the first run) is collected from the
beginning. To collect the whole history again, run the job with the input
`{"backfill": true}`. A scope's mark (`sync_state_v1`) moves only once its
rows are written: a run that stops half-way collects again from the previous
mark, and the upserts make that harmless.

## Dataset

The tables live in the module's own namespace (the dataset service's
`default` for a module account), created when missing.
Rows are written by 200 with `mode="upsert"` on the primary key: a second run
updates the rows it collects again, it never adds them twice. Lists and objects
are JSON strings; times are ISO-8601 UTC.

`issues_v1`, key (`repository`, `number`): every issue and pull request.

| Column | Type | |
|---|---|---|
| repository | string | `owner/repo` |
| number | integer | |
| node_id | string | GraphQL id |
| kind | string | `issue` or `pull_request` |
| title, state, state_reason | string | `open`/`closed`; `completed`, `not_planned`, `reopened` |
| author | string | login |
| assignees, labels | string | JSON lists of logins, label names |
| milestone | string | title |
| comments | integer | |
| created_at, updated_at, closed_at | timestamp | |
| url | string | |
| content_key | string | object key of the full item |
| collected_at | timestamp | |

`pull_requests_v1`, key (`repository`, `number`): repository, number,
node_id, title, state (`open`, `closed`, `merged`), is_draft (boolean),
merged_at, head_ref, base_ref, author, closing_issues (JSON list of
`owner/repo#n`), additions, deletions, changed_files (integers, left empty:
GitHub answers 502 when a listing of pull requests asks for those diff
stats), created_at, updated_at, closed_at, url, content_key, collected_at.

`project_items_v1`, key (`project`, `item_id`): project (`owner#number`),
item_id, content_type (`Issue`, `PullRequest`, `DraftIssue`), repository,
number, title, status (the `Status` field), iteration (the first iteration
field's title), field_values (JSON object, field name to value: single select,
iteration, text, date, number), created_at, updated_at, collected_at.

`sync_state_v1`, key (`scope`): scope (`repo:owner/repo`,
`project:owner#n`), last_synced_at (the start of the run that collected it
last), backfilled_at (the start of its last full collection).

## Object storage

The module writes only under its own prefix `applications.github/`. One JSON
file per item, overwritten when the item changes; the rows' `content_key` is
its key:

```
applications.github/<owner>/<repo>/issues/<number>.json   {"body", "raw": REST issue, ...}
applications.github/<owner>/<repo>/pulls/<number>.json    {"body", "raw": GraphQL node, ...}
applications.github/<owner>/<repo>/commits/<sha>.json     (reserved: commits are not collected yet)
```

A pull request's row in `issues_v1` points to its `pulls/` file.

## Who sees the data

The namespace belongs to the module: `m_applications_github_<digest>` (the
digest of the project and the module id, `iam.modules.dataset_namespace`).
No workspace sees it until its offer gives it that namespace: in Nexus,
Settings > Datasets of the workspace, give the module's namespace; the four
tables then appear in the workspace's datasets. Nothing is placed in a
workspace by the job itself.
