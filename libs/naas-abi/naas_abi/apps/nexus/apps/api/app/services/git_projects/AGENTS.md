# Git-backed projects - AGENTS.md

## Purpose

The shared layer of the Nexus features whose items live in a git repository: one
branch and one directory per project. The Apps builder's app projects and Slides'
decks use it; Documents and Sheets still have their own git code and move onto it in
their own issues, but every one of their writes goes through `content_saves.py` (#1301). ADR: `docs/adr/20261222_workspace_code_repo_projects.md`.

## Files

| File | Role |
|---|---|
| `port.py` | `ProjectKey` (branch, root, `meta_path` of one project), `ProjectRepositoryPort` (list, create, read, commit, history), `ProjectFilesPort` (one file, one file at a commit (`read_version`), one directory, a diff restricted to the project, publish, what is published), `ReviewPublisherPort` and `ProjectSubmission` (files sent to another repository for review), records and errors |
| `adapters/secondary/source_control.py` | `GitProjectRepository`: the ports on the engine's source control (Forgejo, local git, in memory). `AsNexus` calls it as `api` |
| `adapters/secondary/github.py` | `GitHubRepoPublisher`: a review branch and a draft pull request on GitHub, one commit per send, the same branch and pull request the next time; `prune` directories, `unchanged_ok`. The Apps builder's submit (`apps/projects`, per deployment) and a workspace's GitHub link (`github_link`, per workspace) |
| `adapters/secondary/content_saves.py` | Conditional saves of a one-file project (a workbook, a document), for the routes and the agents' tools: `read_content` (text and revision), `save_content` (lands only if the content is still what it was at `base`, else `ProjectConflictError`; content and settings in one commit), `update_meta` (settings on the head they are read on). ADR: `docs/adr/20261227_nexus_office_save_conflicts.md` |
| `testing.py` | `FakeGitHub`: one GitHub repository in memory, the publisher's `opener` in tests |
| `workspace_repo.py` | `find_workspace_repo` / `ensure_workspace_repo`: the workspace's Code repository, made on first use |

## Rules

- **Only the adapter calls source control.** A feature's routes and domain code use
  the port; Slides' routes are checked for it
  (`slides/adapters/primary/slides__primary_adapter__FastAPI_repo_test.py`).
- **Nexus writes as itself.** The adapter runs every call as `api` after the route
  authorized the user for the project (the feature's IAM actions); commits carry the
  user as author. Users get no repository-wide grant.
- **A commit on a base is conditional.** `commit(..., base=<head read>)` passes it to source
  control as `expected_head`: the head is compared and the commit made atomically, across API
  processes and replicas, and a moved branch is `ProjectConflictError(base, current)` with
  nothing committed. No lock in Nexus. Without `base`, the commit lands on whatever the head is.
- **A project is its branch and its directory.** `list_projects(workspace_id)` lists the
  branches under the feature's prefix (`branch_prefix(workspace_id)`); a diff reports only
  files under `key.root` (or `key.meta_path`), whatever commits the caller names;
  `publish` copies the project's directory onto the default branch in one commit and
  makes none when nothing changed. A repository that does not exist has no projects.
- **The workspace's Code repository** is its default repository
  (`WorkspaceModel.coding_default_repo_id`, `GET/PUT /coding-environments/default-repo`)
  when IAM places it in the workspace. Without one, `ensure_workspace_repo` creates
  `<owner>/<workspace slug>` (owner: `settings.coding_repo_id`'s) as `api` in the
  workspace's container, places it there (`repo_access.place_created_repo`) and records
  it as the default; a name held elsewhere gets a `-<hash>` suffix. The deployment's
  shared repository is never a workspace's. `find_workspace_repo` never creates.

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/git_projects -q --no-cov
```

`adapters/secondary/source_control_test.py` (local git: files, diff, publish, what is
published), `adapters/secondary/github_test.py` (the publisher on `FakeGitHub`),
`adapters/secondary/content_saves_test.py` (local git and in memory),
`workspace_repo_test.py` (a real IAM: made on first use, placed in the workspace,
another workspace cannot reach it, the shared repository is not reused). The Apps
builder's tests (`apps/projects/`) run on the same adapter unchanged.
