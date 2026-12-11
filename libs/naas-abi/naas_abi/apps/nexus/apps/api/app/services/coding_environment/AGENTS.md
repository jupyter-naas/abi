# Nexus coding_environment - AGENTS.md

## Purpose

The code section of Nexus (`/api/coding-environments`): repositories of a workspace,
their files and branches, personal coding environments (Coder, or `local_directory`
in development), and the git access of the people who use them. The kernel services
(`source_control`, `coding_environment`) decide on repositories and environments with
IAM; read their `AGENTS.md` first.

## Files

- `adapters/primary/coding_environment__primary_adapter__FastAPI.py`: the routes.
- `adapters/primary/coding_environment__primary_adapter__guard.py`: kernel answers as
  HTTP (`authorize_repo`, `authorize_environment`, `require_path`, `require_ref`,
  `require_own_branch`); shared with `code_review`.
- `repo_access.py`: which repositories and environments a workspace owns, the write
  grant (`grant_write`, as `api`, after IAM allowed it), placements, and the office
  branches of the shared repository (`foreign_office_branch`).
- `agent_credentials.py`: the key an environment's agent holds (a `coding` key, bound
  to its sidecar, narrowed to its workspace).
- `accounts.py`: the Coder and forge account name of a user.
- `forge_access.py`: forge access that follows IAM after membership changes, ends
  with a deactivated or deleted account, and the hourly sweep of expired tokens.
- `sidecar_binding.py`: the sidecar URL and the agent's key moved when a build renames
  the workspace container.
- `testing.py`: a real IAM and the kernel services for the route tests.

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/coding_environment \
  libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/code_review
```

## Decision: git credentials of an environment, and forge access after IAM changes

Audit #904, C4, C5, C14, Cn5 and B9.

Decision:

- **No token in a clone URL.** `repo_url` (and every other template parameter) carries
  no credential, for the code section and the office runtimes (documents, sheets,
  slides). A Coder workspace's git calls its credential helper
  (`~/.abi-git-credential`, set by the template) at each fetch and push to the forge:
  it is registered for the forge's URL alone (`credential.<forge URL>.helper`; a
  global `credential.helper` an earlier start set for it is unset, the person's own
  helpers stay) and answers only the host it was given, so a clone of any other host
  (a URL of the person's, a submodule) never gets the token. git's own credential
  cache answers before it, for an hour (less than a token's life): one token for many
  fetches and pushes; a token refused is erased from it. Each start that builds
  sends the clone URL again (`repo_url`, with no credential,
  `repo_access.repo_url_for_build`): Coder keeps a parameter's last value, and a
  workspace of before kept one with a token in it. A forge that does not answer
  sends none, never a guessed URL, and the start goes on. The
  templates also take any credential out of the URL they are given. A checkout of
  before whose `origin` carries a credential (`http(s)://…@…`) gets it moved to the URL
  with no credential; an `origin` the person set stays. The helper
  asks `POST /api/coding-environments/git-credential` with the environment's own key
  (`$ABI_TOKEN`). That path takes a `coding` key and nothing else
  (`auth/credentials.py`, `GIT_CREDENTIAL_PATH`). The route finds the environment by
  the key's sidecar, checks the person's right to the environment (a code
  environment: `WriteCode`; an office runtime, labelled `<kind>/<workspace>/<slug>`:
  `EnsureProjectRuntime` on its project, as its runtime route does) and a write of the
  environment's repository as the person (`api` on their behalf, not narrowed to the
  key's scope), and answers a short-lived token labelled `env-<environment>` in git's
  credential format. A runtime that clones on the engine host
  (`CodingEnvironmentService.clones_with_token`) gets `git_username` and `git_token`
  apart from the URL. Deleting an environment revokes its `env-` tokens.
- **Access ends with IAM's.** A refusal of the credential route for a code
  environment runs `reconcile_forge_user` for the person (an office runtime's refusal
  says nothing of the person's other access, and ends nothing). Deactivating or
  deleting an account runs the accounts service's `ACCESS_ENDED_FOLLOWERS`:
  `forge_access.end_access` ends every collaboration and token of the person. The API
  runs `forge_access.sweep_forever`, which revokes expired tokens of every forge user
  each hour. After each membership or role change that removes a group or a policy
  (a grouped plan, a role detached by `revoke` or a demotion by `grant` or `seed`,
  `leave_seat`, `set_level`, `clear_level`, and `drop_scope` for each person who held
  a role in the deleted workspace or organization), `Memberships` runs its
  `principal_followers` with the person's principal:
  `forge_access.follow_after_change` drops their collaborations IAM no longer allows
  and, when one is dropped, every git token of theirs. Each mint drops them too, and
  tokens are short-lived (source_control `AGENTS.md`).
- **The grant stays explicit.** Only provisioning, `/git-token` and creating a
  repository make a person a collaborator (`grant_write`, after IAM allowed a write).
  The credential route never grants: an office runtime of the shared repository gets
  a token, and the forge decides.
- **Accounts named after stable ids.** The Coder and forge username of a user is
  `account_username(user.id)` (`u-<16 hex>`), never a display name another person
  could take first. The Coder username also names the workspace container
  (`coder-<account>-<environment>`), where Nexus reaches the exec sidecar.
- **Code review as the person.** The code-review routes ensure the caller's forge
  account, a collaborator of the repository when IAM lets them write it
  (`grant_write`, as provisioning does), before a proposal, a comment, a review or a
  merge, which the forge records under it (`Sudo`) and checks as theirs. Never on the
  shared repository (B9): there, only a person the forge shares it with already (a
  code environment opened on it) acts, and anyone else gets a 403 that says so (for
  Forgejo's 404 on the repository, a proposal or a branch alike).
- **Sidecars follow the rename.** A start of a stopped or failed Coder workspace (a
  start that builds it: `PHASE_STOPPED`, `PHASE_ERROR`) whose recorded sidecar URL is not `coder-<account>-<its real name>` (one
  made before the accounts were named after ids, an office workspace of before named
  `sections-<slug>`) hands the build a key bound to the new URL (`abi_token`,
  `sidecar_binding.start_rebinding`). Only once the start succeeded is the URL recorded
  and the old key revoked. A start that raised is told apart by the status read
  again: still stopped or failed (Coder did not take the build), the new key is
  revoked and nothing changes; running (it raised after Coder took the build, which
  holds the new key), the move is recorded; anything else (`provisioning` is also a
  workspace still stopping, whose start Coder refused) or a status unreadable is
  unknown: the new key stays, unrecorded. The cost of that choice: a start that
  raised after Coder took the build keeps the old `sidecar_base` (the agent does not
  reach its sidecar) until the next stop and start, which moves it. A URL that could not be recorded keeps its old key until the next start,
  whose mint revokes the unrecorded key (one key per sidecar URL). The code
  section's start route does it, and the office runtimes when they start a stopped
  workspace or bounce a dark one. A running workspace keeps its container, and so its
  URL, until it is built.
- **Values of the person's choosing are data.** The Coder templates
  (`.deploy/docker/coder_prototype/*/main.tf`) pass every value to the startup script
  base64-encoded inside single quotes; `/sandbox/runtime` checks its branch is a ref,
  as provisioning does.
- **Office branches stay with their workspace.** In the shared repository
  (`coding_repo_id`), `documents/`, `sheets/`, `slides/`, `apps/` and `nexus-apps/`
  branches are `<prefix>/<workspace segment>/<slug>`. The code and code-review routes
  answer 404 for one of another workspace (or one with no workspace in its name), by
  its short or its full name (`refs/heads/…`, `heads/…`, `refs/remotes/<r>/…`), for a
  proposal from or into one, and list none (branches, proposals, workflow runs).
  - **A request's ref** on the shared repository is an allow-list
    (`repo_access.served_ref` / `served_branch`, `require_served_ref` /
    `require_served_branch`), wherever a route takes one: a full commit id (40 or 64
    hex digits, any case), or a branch that exists by that exact name
    (`refs/heads/<x>`, `heads/<x>` or `<x>`) and is not another workspace's office
    branch. The branch is read with `get_branch`, one lookup by name, as `api`: the
    route's guard already decided the read, so a caller with `GetFile` needs no
    `ListBranches`, and the forge's pages do not limit it. Everything else is a 404:
    a pull request's `refs/pull/<n>/head` (it holds the commits of the branch it came
    from, is kept after the merge, and its number is easy to guess), any other
    namespace, a pseudo-ref (`ORIG_HEAD`), a tag, a short commit id (a 7-digit prefix
    is guessed), a name in another case or one that does not exist.
  - **What goes on to the forge:** where it only needs a commit (a file, a listing,
    commits, a new branch's source in the code routes, code review and provisioning)
    the branch's commit id from the lookup, never a short name the forge or git
    could read as another ref (`refs/<x>` comes before `refs/heads/<x>`). Where it
    takes a branch (a proposal's source and target, a checkout in provisioning and
    the sandbox) the branch's name, and a commit id is refused. A branch to delete
    is named by its name with no lookup (`requested_branch`: the office check on the
    normalized name), and the forge answers its own "not found". With no forge
    wired, provisioning and the sandbox check the name the same way: nothing is
    cloned.
  - **A new branch** takes no name under a git ref namespace or a pseudo-ref
    (`pull/1/head`, `notes/x`, `heads/x`, `ORIG_HEAD`, ...) and no full commit id
    as a segment, on every repository: the core service refuses it
    (`new_branch_name_ok`, 422), so no branch shadows a pull request's ref or the
    commit a full id names (a branch comes first in git and in Forgejo). A branch `heads/<x>` made before stays, read as
    `refs/heads/heads/<x>` (its full name), not by `heads/<x>`.
  - **A name the forge gives** (a listed branch, a proposal's source and target, a
    run's branch) gets the office check only (`foreign_office_branch`): a branch
    named under a git namespace (`changes/…`, `notes/…`) is listed and served. A
    proposal whose source is its own pull ref (AGit, a fork gone) is judged by its
    target: an AGit push is published by a person who has those commits, as a
    branch proposal into `main` is. A pull request's workflow run names its pull
    ref, not its branch: on the shared repository, such runs are not listed.

Consequences:

- An environment made before this kept its token in `origin`: the token ends at the
  first mint of its user or the next sweep (it has no end in its name). Its next start
  moves `origin` to the URL with no credential and registers the helper.
- A full commit id reaches any commit of the shared repository through the code
  routes' `ref`: the guard names branches, not commits. It is not guessed, and the
  routes that would show another workspace's (its branches, proposals, workflow
  runs, pull refs) answer none of them. Tags are not served on the shared
  repository: the port has no tag listing to check them against.
- A person's laptop token lives a working day (`git_token_ttl_seconds`).
- Known limit: `/git-credential` sends no `password_expiry_utc`. git's cache keeps a
  token an hour; with `git_token_ttl_seconds` under an hour, it may hold a token the
  forge already deleted, until a 401 erases it and git asks again.
- Known limit (B9, the forge side): Forgejo cannot limit reads by branch, so a person
  who is a collaborator of the shared repository (a Code environment opened on it, or
  `/git-token` for it) reads, and writes, every workspace's office branches through
  git. One repository for each
  workspace is the fix; the office services are being reworked, which takes it.
- Tests: `adapters/primary/coding_environment__primary_adapter__FastAPI_test.py`,
  `../code_review/adapters/primary/code_review__primary_adapter__FastAPI_test.py`,
  `../auth/credentials_test.py`, CLI `deploy/coder_template_test.py`.
