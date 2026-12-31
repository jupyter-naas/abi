# Git-backed projects in the workspace's Code repository

- **Status:** Accepted
- **Date:** 2026-12-22 (#2209, epic #2201)

## Context

Each Slides deck was a branch `slides/<workspace>/<deck>` of one platform-wide repository
(`settings.coding_repo_id`, `abi/monorepo`): a workspace's decks were kept apart by the branch
name only, and no IAM placement said whose they were. The git code was copied in Slides,
Documents, Sheets and the agent tools; the Apps builder alone had a port
(`AppProjectRepositoryPort`). Opening a deck provisioned a Coder workspace whose sidecar
(`abi-slides`) held a second copy of the deck. The epic decided that a deck's source lives in
the workspace's Code repository, one repository per workspace, shaped like an ABI module, one
branch per deck, and that binaries go to the workspace drive.

## Decision

- **D1: one shared git-backed project layer.** `services/git_projects` holds the port (a
  project is one branch and one directory: list, create, read, commit, history; one file, one
  directory, a diff restricted to the project, publish onto the default branch) and its source
  control adapter, extracted from the Apps builder. Features use the port; only the adapter calls
  source control, as `api` after the feature's route authorized the user, with the user as
  commit author. Slides moved onto it; the Apps builder runs on it unchanged; Documents and Sheets
  move in their own issues.
- **D2: the workspace's Code repository.** It is the workspace's default repository
  (`coding_default_repo_id`) when IAM places it in the workspace. Without one, the first project
  creates `<owner>/<workspace slug>` as `api` in the workspace's container, places it there and
  records it as the default; reading never creates. The deployment's shared repository is the
  platform's and never a workspace's: a workspace whose default is that one gets its own.
- **D3: a deck in the repository.** Branch `slides/<deck>`, files under `slides/<deck>/`
  (`deck.json`, opaque at this layer, and `project.json`), published by copying the directory
  onto the default branch in one commit; theme overrides under `assets/slides/theme/`; nothing
  under `ontologies/`. Images and exports go to the workspace drive under
  `operations/slides/<deck>/`, by the Files rules.
- **D4: legacy decks are read-only, with no migration.** Decks of the platform repository are
  listed and read as before (same ownership rules) and refuse every write (409).
- **D5: no Coder runtime for Slides.** The sidecar routes, reads and writes, the Slides
  ContextVar binding and the `abi-slides` template are removed. The `coding_environments`
  columns of migration 0039 stay: Documents and Sheets still use them. *Amended:* Documents and
  Sheets start no Coder runtime either (#2351), and nothing writes a row any more; the
  columns stay for the environments of older versions.
- **D6: local git compares commits.** `LocalGitAdapter.get_diff` reads like Forgejo's compare,
  and the local default branch stays `main` whatever branch was written last.

## Consequences

- A workspace's decks are placed in it in IAM: another workspace's routes, and the code section,
  find no such repository. The repository shows in the code section like any other.
- The first deck of a workspace on a deployment without a forge fails with 503, as any deck did.
- Until #2206, the agent's Slides tools still address the platform repository (legacy decks):
  they reach decks made after this change only once they move onto `services/slides/decks.py`.
- Publishing is a copy, not a git merge: a deck owns its directory, so nothing else changes
  there; the deck branch keeps the full history.
- Tests: `services/git_projects/` and `services/slides/` (see their `AGENTS.md`).
