# SourceControl Service - AGENTS.md

## Purpose

Manage repositories, files, branches, proposals, reviews, and checks through interchangeable providers.

## Files

- `SourceControlPorts.py`: port, value types, and domain errors.
- `SourceControlService.py`: service orchestration and event publication.
- `SourceControlFactory.py`: composition helpers.
- `names.py`: what a repository segment, file path, ref, commit and username may be.
- `adapters/primary/`: NATS RPC server.
- `adapters/secondary/`: local/provider implementations and NATS RPC client.
- `tests/`: generic adapter contract tests.

## Port

Implement every abstract method of `ISourceControlAdapter` in `SourceControlPorts.py`.
Keep provider dependencies in secondary adapters and preserve typed domain errors.

Platform admin operations (the Nexus System app uses them): `delete_repo(repo_id=...)`
removes a repository irreversibly (RepoNotFoundError when missing; Forgejo
`DELETE /repos/{owner}/{repo}`, local git removes the checkout). Delete a file with
`upsert_files([FileWrite(path, b"", delete=True)], ...)`: one commit, and the
`delete` flag crosses NATS (`FileWrite.delete`, field 4).

### Repository tokens

`mint_repo_token(repo_id=..., permission="write", ttl_seconds=3600) -> RepoToken`
gives a short git token for that one repository only. `RepoToken` has `token`,
`username` (the git user name to send with the token over HTTPS), `expires_at`
(ISO 8601, UTC) and `permission` (`read` or `write`). The forge can give the
token another life than `ttl_seconds`: `expires_at` is its true end.
`revoke_repo_token(repo_id=..., token=...)` revokes a token that
`mint_repo_token` gave; a token revoked or expired already, or one the adapter
does not know for that repository, is not an error. So `RepoTokenRevoked`
records a revoke request that the forge accepted, not that a token was active.

- The token never goes in a log, an error, an exception text or a repr:
  `RepoToken`'s repr (and the SDK's) hides it, and the audit events
  (`RepoTokenMinted`, `RepoTokenRevoked`) hold the repository, the permission
  and the end, never the token. Over NATS it is only in the reply to its caller.
- Adapters: InMemory gives a random fake token and records it until it is
  revoked. GitHub (`auth: app`) mints an installation token limited to that
  repository (see "GitHub adapter"). Forgejo and LocalGit raise
  `NotImplementedError` (Forgejo has no token limited to one repository: it
  keeps `mint_git_token`; LocalGit serves `file://` clones, which need no
  token), and so does GitHub with `auth: token`.

### Merge pinned to a head

`Proposal.head_sha` is the head commit of the source branch (None when the
forge does not say). `merge(..., head_sha=...)` merges only while the
proposal's head is that commit; else it raises `ProposalHeadChangedError` and
merges nothing. `head_sha` is a full commit id (40 or 64 hexadecimal digits,
as `Proposal.head_sha` gives it; else `ValidationError`): a short id could never
match on GitHub or Forgejo. The service gives it to the adapter in lowercase,
publishes `ProposalMergeBlocked` with the reason, as for
`MergeBlockedError`, and raises the error again. Forgejo sends
`head_commit_id` in the merge body and maps its 409 "head out of date" to
`ProposalHeadChangedError`. Over NATS: `MergeRequest.head_sha` (5),
`Proposal.head_sha` (12), and the error code `PROPOSAL_HEAD_CHANGED`, which the
client raises again as `ProposalHeadChangedError`. GitHub compares the head
before it asks, then sends `sha` in the merge body, and maps its 409 "Head
branch was modified" to `ProposalHeadChangedError`.

## Service API

`SourceControlService(adapter)` authorizes each operation (below), delegates to the port and publishes domain events.
See its public methods for orchestration beyond the adapter contract.

## Authorization

Every operation is checked inside `SourceControlService` (`iam_catalog.py`)
once the service is wired with IAM, so in-process and NATS callers are checked
alike. A NATS facade is not wired and checks nothing itself: the owner it calls
does. The guard is described in [`services/iam/AGENTS.md`](../iam/AGENTS.md)
("Enforcing in a domain service").

Actions by resource (the NATS subject is the operation under
`abi.svc.source_control.v1.`, in snake case: `UpsertFile` is `upsert_file`):

| Level | Action: resource |
|---|---|
| list | `ListRepos`: each `repo`; `ListContents`, `ListCommits`, `ListWorkflowRuns`: `repo`; `ListBranches`: each `branch`; `ListProposals`: each `proposal`; `ListProposalCommits`, `ListComments`, `ListReviews`, `ListChecks`: `proposal` |
| read | `GetFile`, `GetDiff`: `repo`; `GetProposal`, `GetProposalDiff`: `proposal` |
| write | `EnsureRepo`: `repo` (creates; `create_repo` is the same action); `UpsertFile`, `UpsertFiles`: `branch/<repo>/<branch>`; `CreateBranch`, `DeleteBranch`: `branch`; `CreateProposal`: `proposal/<repo>/-` (creates); `AddComment`, `SubmitReview`, `Merge`: `proposal`; `MintRepoToken`: `repo` (`mint_repo_token` and `revoke_repo_token`); `MintGitToken` (`mint_git_token`, `mint_revocable_git_token`), `RevokeGitToken`: `forge_user/<principal>` |
| admin | `DeleteRepo`, `AddCollaborator`: `repo`; `SetBranchProtection`: `branch`; `EnsureUser`: `forge_user/<principal>` |

- **Resources.** `repo/<owner>%2F<name>` is a placed container (the service's id,
  never a Nexus value); its branches `branch/<repo>/<name>` and proposals
  `proposal/<repo>/<number>` take its placement. `forge_user/<principal id>` is
  personal.
- **The principal is the call's**, never a request field: the call's user, or the
  actor when the call is on behalf of no one. `ensure_user` binds the forge user to
  it (`ISourceControlAdapter.find_user`, persisted by Forgejo in the user's local
  `login_name`); a username bound to another principal is refused
  (`AccessDeniedError`). `mint_git_token` mints for that forge user only:
  `user_id` and `external_id` in requests are ignored. Every user holds
  `EnsureUser`, `MintGitToken` and `RevokeGitToken` on their own forge user
  (`builtin.self`).
- **Git tokens that are revoked.** `mint_revocable_git_token` mints as
  `mint_git_token` and also returns the token's name (`GitToken`; its `repr`
  hides the value). `revoke_git_token(name=...)` revokes a token of the call's
  own forge user only, so a name of another user's token reaches nothing. A
  token that is gone already is not an error. Forgejo deletes it by name, with
  BASIC auth as the user, as it mints (a throwaway password set by the admin);
  LocalGit has no token to revoke; InMemory keeps the names
  (`git_token_names`). The token crosses NATS only in the reply to its caller.
  A sandbox that holds a token revokes it when the sandbox is deleted
  (`coding_environment`). `mint_git_token` stays for its current callers: its
  tokens are not revoked.
  An existing forge account is the caller's only when it is bound to it, or
  when it predates the binding (its `login_name` is empty or its own login), a
  first party (`api`, `engine`: `vouched_by_first_party()`) vouches for the
  email it carries and it is the account's email, and the caller has no account
  yet; an account bound to another principal is never handed over, and neither
  is an administrator. One principal has one forge account: a new username renames it.
- **IAM names a repository by its lowercase id** (`repo_key`), because forges
  look repositories up case-insensitively.
- **`ensure_repo`** applies the create rule (see `services/iam/AGENTS.md`): placed in the container of
  the call (exact id and `<id>/*`), on the platform without one. A repository that
  exists with no placement predates IAM and is recorded on the platform, so no
  container can claim it. A container of the call IAM does not know (not registered
  under that path) is refused as not found. `delete_repo` drops its placements.
- **`create_repo` is create-only.** Unlike `ensure_repo` it never hands back a
  repository that exists (`RepoExistsError`, for one with that id in any
  letter case) and places nothing then, so a caller that places or grants access
  to what it gets back knows it created it. A repository's owner and name are
  plain segments (letters, digits, `.`, `_`, `-`); any other id is not found.
- **`add_collaborator` is `AddCollaborator`, an admin action.** Nexus grants a member
  write on a workspace repository after its own check, as `api`
  (`apps/nexus/.../coding_environment/repo_access.py`): only when the repository is
  placed in the route's workspace (or is the deployment's shared repository), the
  caller's role there is member or above, and IAM allows `source_control:UpsertFile`
  for them. Another workspace's repository answers as a missing one.
- Lists (`list_repos`, `list_branches`, `list_proposals`) keep the items the caller
  may list; branch and proposal lists first need the repository to be visible.
- **`mint_repo_token` and `revoke_repo_token` are `MintRepoToken`, a write
  action on the repository as placed**: a token gives git write on it. The
  service checks `permission` (`read` or `write`), `ttl_seconds` (60 to
  86,400) and the token to revoke (`ValidationError`, without the token's
  value) before IAM; a repository id that is not `<owner>/<name>` is not found,
  as for every operation.
- Wire codes `PERMISSION_DENIED` and `NOT_FOUND`; an invisible repository, branch
  or proposal is `REPO_NOT_FOUND`, `BRANCH_NOT_FOUND`, `PROPOSAL_NOT_FOUND`.
- Audit events go through `EventService.emit`.
- Tests: `tests/source_control_authorization_test.py` (the `AuthorizationContract`
  for `GetFile`, `AddCollaborator` and `MintRepoToken`, a reader who cannot mint,
  forge-user binding, placement, lists).

## Names

Every value the service passes to an adapter names something inside one
repository (`names.py`), whoever calls (Nexus, a module over NATS, in process):

- a **file path** has no empty, `.`, `..` or `.git` segment, no `?`, `#`, `\`
  or control character (a leading `/` and, for a listing, a trailing `/` are
  accepted);
- a **branch or ref** follows `git check-ref-format` (no `..`, `~`, `^`, `:`,
  space, `@{`, leading `-` or `.`), and has no `#` or `?`;
- `get_diff` takes two **commit ids** (7 to 64 hexadecimal digits);
- a **username** is one segment of letters, digits, `.`, `_` and `-`.

Anything else is `ValidationError` (422) before IAM or the adapter sees it. The
adapters keep the same property on their own: the Forgejo adapter percent-encodes
every segment it builds from a value and refuses a URL that would leave
`/api/v1/repos/{owner}/{name}/`; the local git adapter writes only inside the
repository's tree, never in `.git` or through a symbolic link, puts
`--end-of-options` and `--` before refs and paths, and runs every git command with
`core.hooksPath=/dev/null` and `core.fsmonitor=false`. Tests:
`tests/source_control_names_test.py`.

## Adapters

ForgejoAdapter, GitHubAdapter, LocalGitAdapter, InMemoryAdapter, plus `SourceControlSecondaryAdapterNATSClient`.
Unsupported methods must explicitly raise `NotImplementedError`, with the reason
in its message.

- InMemory: files are one flat store for each repository (a read does not
  depend on its ref); commits form a graph, so `get_diff`, a proposal's diff,
  commits and `head_sha`, and a merge follow the branches. A proposal that is
  not open merges no more (`MergeBlockedError`).
- `get_diff` with a commit the repository does not have raises
  `ValidationError` (InMemory, LocalGit, and Forgejo after it checks that the
  repository exists).
- LocalGit: no proposals, no checks, no workflow runs and no repository tokens.
  A write checks its branch out and puts HEAD back on the branch it was on (the
  default branch), so a read with no ref reads the default branch. A write
  that fails also puts HEAD back, after it drops what it left in the working
  tree.

### Generic adapter test and landing scenario

`tests/source_control__secondary_adapter__generic_test.py` is the contract each
adapter test class runs (subclass `GenericSourceControlSecondaryAdapterTest`):

- `adapter_class`: the class has each method of the port (`REQUIRED_METHODS`).
- The **landing scenario** runs when the class also gives `adapter` (an
  instance) and `scratch_repo` (a repository id with a default branch and one
  commit); a class that cannot (a fake HTTP session) skips it and says why. It
  goes through `SourceControlService` (no IAM wired) on a new branch with a
  unique name, and deletes that branch at the end, whatever happens. Steps: a
  branch (and its conflict), one commit of two files and a delete of a missing
  path, the files and the diff, a proposal (open, `head_sha` set), its diff and
  commits, two comments (one on a line), a review that comments (a bot cannot
  approve its own proposal), the checks, a wait of at most 30 seconds for
  `mergeable`, a merge on a wrong head (`ProposalHeadChangedError`, nothing
  merges), a merge on the head, the branch deleted (twice), and the typed
  errors (an unknown repository, proposal, and commit in `get_diff`). `NotImplementedError` at a proposal step skips the
  proposal steps and the test says why; `test_landing_repo_token` mints and
  revokes a repository token, and is skipped when the adapter has none.
- InMemory runs all of it; LocalGit runs its branch and file steps; the NATS
  client runs it over a local `nats-server` on an in-memory forge
  (`SourceControlSecondaryAdapterNATSClient_broker_test.py`). Forgejo and
  GitHub keep their `FakeSession` tests in CI: there is no live forge there.
  GitHub runs it live in `GitHubAdapter_live_test.py` (see "GitHub adapter").

### GitHub adapter

`adapters/secondary/GitHubAdapter.py`: github.com and GitHub Enterprise
Server over the REST API (`X-GitHub-Api-Version: 2022-11-28`), as one bot. It
uses an injectable `requests`-style session, as Forgejo does.

```yaml
source_control:
  source_control_adapter:
    adapter: "github"
    config:
      api_url: "https://api.github.com"   # GitHub Enterprise Server: https://<host>/api/v3
      auth: "app"                          # or "token"
      app_id: "{{ secret.GITHUB_APP_ID }}"
      private_key: "{{ secret.GITHUB_APP_PRIVATE_KEY }}"
      installation_id: ""                  # optional: else found from the repository or the organization
      token: ""                            # auth "token" only: "{{ secret.GITHUB_TOKEN }}"
      organization: ""                     # where ensure_repo and create_repo make repositories; scope of list_repos
      timeout: 30
```

- **Config.** `auth: app` needs `app_id` and `private_key`; `auth: token`
  needs `token`; `api_url` is https (http only on a loopback host), with no
  credentials, query or fragment. Else the config is refused
  (`SourceControlAdapterGitHubConfiguration`, `extra="forbid"`) with
  `SourceControlConfigurationError`: each field's reason, and no value (not
  a `ValueError`, which pydantic would wrap and show with the config given).
  `SourceControlAdapterConfiguration` keeps `config` out of its `repr`. Factory:
  `SourceControlFactory.SourceControlServiceGitHub(...)`.
- **`auth: app`.** A JWT signed RS256 (`iat` 60 seconds back, `exp` 9 minutes
  ahead), then `POST /app/installations/{id}/access_tokens`. With no
  `installation_id`, the installation comes from
  `GET /repos/{o}/{r}/installation`, else `GET /orgs/{org}/installation`
  (then `/users/{owner}/installation`), else the App's only installation; it
  is kept for each owner. An installation token is kept until 5 minutes
  before its `expires_at`; threads that need a new one mint it once. A token
  that GitHub refuses (401) is dropped, so the next call mints again.
- **`auth: token`.** `Authorization: Bearer <token>`, the one token for all.
- **Tokens stay with GitHub.** A token goes only to the origin of `api_url`
  (under its path): the session follows no redirect (`allow_redirects=False`);
  the adapter follows a same-origin one (at most 3) and refuses another one,
  and a `Link` page on another origin. A write (not GET or HEAD) follows only
  307 and 308, which keep its method and body: after 301, 302 or 303 it is not
  sent again (`SourceControlError`). Messages are GitHub's `message` and
  `errors`, on one line, at most 300 characters, with the token, the key
  (and each of its long lines) and the bearer of the request masked as `***`.
  `repr` shows only `api_url`, `auth` and `organization`.
- **Errors.** 404 is the not-found error of what was asked (a private
  repository the bot cannot see is `RepoNotFoundError`); 401 is
  `AccessDeniedError` ("the token is refused"); 403 with
  `x-ratelimit-remaining: 0` or `retry-after`, and 429, are
  `SourceControlError` with status 429 and the reset time (the adapter does
  not wait); another 403 is `AccessDeniedError`; 422 is `ValidationError`;
  5xx is `SourceControlError` with the status.
- **Lists** read every page by `Link` header, 100 a page, at most 1,000 items.
- **Live test.** `GitHubAdapter_live_test.py` runs the landing scenario through
  `SourceControlService` with `auth: app`, and a token step: `mint_repo_token`,
  `git ls-remote` over HTTPS with that token (in `GIT_CONFIG_*`, never in a URL
  or an argument; no machine configuration, no credential helper), then
  `revoke_repo_token`, then `git ls-remote` fails. It runs only when
  `SOURCE_CONTROL_LIVE_GITHUB_APP_ID`, `SOURCE_CONTROL_LIVE_GITHUB_APP_KEY` and
  `SOURCE_CONTROL_LIVE_GITHUB_REPO` (`owner/name`) are set
  (`SOURCE_CONTROL_LIVE_GITHUB_API_URL` for a GitHub Enterprise Server). The
  App needs, on that repository only: Metadata read, Contents read and write,
  Pull requests read and write, Checks read, Commit statuses read, Actions
  read. The scenario merges into the scratch repository's default branch.

| Method | GitHub REST |
|---|---|
| `ensure_user`, `find_user`, `mint_git_token`, `mint_revocable_git_token`, `revoke_git_token` | `NotImplementedError`: the adapter acts as one bot; ABI does not manage GitHub accounts, and ABI IAM decides who may act. Use `mint_repo_token` |
| `ensure_repo` | `GET /repos/{o}/{r}`; when missing, `create_repo` |
| `create_repo` | `POST /orgs/{owner}/repos`, or `POST /user/repos` (`auth: token`, an owner that is not `organization` and is the token's own user, from `GET /user`). 422 "name already exists": `RepoExistsError` |
| `Repo.empty` | GitHub has no flag: a repository with `size` 0 (KB, computed late) is empty when `GET /repos/{o}/{r}/branches?per_page=1` is empty (one read for each repository of size 0; a failed read: not empty) |
| `list_repos` | App: `GET /installation/repositories`. Token: `GET /orgs/{organization}/repos`, else `GET /user/repos` |
| `delete_repo` | `DELETE /repos/{o}/{r}` |
| `add_collaborator` | `PUT /repos/{o}/{r}/collaborators/{user}` (read: `pull`, write: `push`, admin: `admin`); GitHub sends an invitation; safe to call again |
| `list_contents`, `get_file` | `GET /repos/{o}/{r}/contents/{path}?ref=`; a file over 1 MB: `GET /git/blobs/{sha}`. A directory in `get_file`: `ValidationError`. 404 "This repository is empty.": `list_contents` gives `[]` |
| `upsert_file` | Contents API `PUT`, with the blob `sha` when the file exists; on a 409 or 422 sha race, read again and try once more |
| `upsert_files` | One commit with the Git Data API: the ref, its commit and tree, a blob for each file, a tree on the base tree (`sha: null` deletes; the delete of a missing path is dropped), the commit (author when given), the ref moved with `force: false`. 422 "not a fast forward": start again, 3 times at most. A path in the base tree keeps its mode (`100755`, `120000`), read with `GET /git/trees/{sha}` once for each folder on the way; a new path gets `100644` |
| `list_commits` | `GET /repos/{o}/{r}/commits?per_page=<limit>&sha=<ref>` (100 at most) |
| `list_branches` | `GET /repos/{o}/{r}/branches`, with `protected` |
| `create_branch` | `GET /repos/{o}/{r}/commits/{from_ref}`, then `POST /git/refs`. 422 "Reference already exists": `BranchNameConflictError`; an unknown `from_ref`: `BranchNotFoundError` |
| `delete_branch` | `DELETE /repos/{o}/{r}/git/refs/heads/{name}`; 404 or 422: `BranchNotFoundError` |
| `get_diff` | `GET /repos/{o}/{r}/compare/{base}...{head}`; a 404 or 422 with an existing repository: `ValidationError` |
| `create_proposal` | `POST /pulls`; reviewers with `POST /pulls/{n}/requested_reviewers` (when GitHub refuses them, the proposal is given and a warning is logged). 422 "A pull request already exists": the open one from that head into that base (`GET /pulls?head=<owner>:<branch>&base=<base>&state=open`) |
| `list_proposals` | `GET /pulls?state=` (`merged` and `closed` read the closed ones: merged has `merged_at`). Limit: `merged` and `closed` filter the 1,000 newest closed pull requests; older ones are not given, and nothing shows it |
| `get_proposal` | `GET /pulls/{n}`; while `mergeable` is null, read again 3 times at most, 1 second apart (still null: `False`). `approvals`: users whose latest review that approves, asks for changes or was dismissed is an approval (a comment changes nothing, as on GitHub). `head_sha`: `head.sha` |
| `get_proposal_diff` | `GET /pulls/{n}/files` |
| `list_proposal_commits` | `GET /pulls/{n}/commits` (newest last) |
| `list_comments` | `GET /issues/{n}/comments` and `GET /pulls/{n}/comments` (line comments: `line`, else `original_line`), in time order |
| `add_comment` | No path: `POST /issues/{n}/comments`. A path and a line: `POST /pulls/{n}/comments` with `commit_id` (the head) and `side: RIGHT`; a path alone: `subject_type: file` |
| `list_reviews` | `GET /pulls/{n}/reviews` (APPROVED, CHANGES_REQUESTED, COMMENTED, PENDING; dismissed ones dropped) |
| `submit_review` | `POST /pulls/{n}/reviews` with `APPROVE`, `REQUEST_CHANGES` or `COMMENT`. 422 "Can not approve your own pull request": `AccessDeniedError` with that reason |
| `list_checks` | On the head commit: `GET /commits/{sha}/check-runs` (not completed: pending; success, neutral, skipped: success, `conclusion` the forge's word; else failure) and `GET /commits/{sha}/status` (success; pending; failure or error: failure) |
| `list_workflow_runs` | `GET /actions/runs?per_page=<limit>` (`status`: the conclusion once completed; `workflow_id`: the workflow file) |
| `set_branch_protection` | `PUT /branches/{b}/protection` (required approving reviews, required status check contexts). 403 on a plan without protection: `AccessDeniedError` with GitHub's reason |
| `merge` | `GET /pulls/{n}` (not open: `MergeBlockedError`; another head: `ProposalHeadChangedError`), then `PUT /pulls/{n}/merge` with `merge_method` (`merge`, `squash`, `rebase`) and `sha` = `head_sha`. 409: `ProposalHeadChangedError`; 405: `MergeConflictError` when `mergeable` is false, else `MergeBlockedError` with GitHub's reason |
| `mint_repo_token` | `auth: app`: `POST /app/installations/{id}/access_tokens` with `repositories: [<name>]` and `permissions: {contents: <read or write>, metadata: read}`; username `x-access-token`; `expires_at` is GitHub's (1 hour at most, whatever `ttl_seconds`). `auth: token`: `NotImplementedError` (the sandbox gets the one token through the secret grant) |
| `revoke_repo_token` | `auth: app`: `GET /installation/repositories` with that token (401, or another repository: nothing to revoke), then `DELETE /installation/token` with it (401: revoked already). `auth: token`: `NotImplementedError` |

## Factory

Use `SourceControlFactory` for the existing provider composition helpers.
Engine configuration can also construct adapters, including `nats_rpc`.

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/source_control/ --import-mode=importlib
```

## Adding a new adapter

1. Implement the complete port with constructor-injected configuration.
2. Add colocated tests and run the generic adapter contract tests.
3. Run the landing scenario: give the test class an `adapter` and a
   `scratch_repo` fixture. For a live forge, read its credentials and the
   scratch repository from the environment and skip without them; never put a
   token, a private host or a scratch repository id in the code.
4. Add the relevant factory/configuration wiring.

## NATS RPC adapters

`adapters/primary/source_control__primary_adapter__NATS.py` exposes the service's
protobuf endpoints. `adapters/secondary/SourceControlSecondaryAdapterNATSClient.py` implements the outbound
port. Wire contracts live under `naas_abi_core/proto/source_control/v1/`.

A `NotImplementedError` in the wrapped adapter crosses NATS as the non-retryable
code `UNIMPLEMENTED` and is raised again as `NotImplementedError` by the client.
`ProposalHeadChangedError` crosses as `PROPOSAL_HEAD_CHANGED`. The RPCs
`mint_repo_token` and `revoke_repo_token` carry a token only in the reply to
the caller (`MintRepoTokenResponse.repo_token`) and in the revoke request; no
log or error records it (the engine's log sink has no `diagnose`).
`adapters/secondary/SourceControlSecondaryAdapterNATSClient_broker_test.py` runs the
admin operations against a local `nats-server` (no Docker).

Every primary runs its domain call as the verified caller: it authenticates the
request with `nats_rpc.authenticate_request` (built on `engine/nats_identity.py`,
it answers a refusal itself) and hands that `CallContext`
(`engine/call_context.py`) to its dispatcher. The actor is the
token's identity; the user it acts for is named by the token itself: a
delegated token (`abi:delegated:agent`, `act` the acting service, `sub` the user)
made by IAM's token exchange, never a header (the old `Abi-On-Behalf-Of` header is
refused); trace and container come from the request's `context`. Never read identity from request fields
(`principal_id` and `tenant_id` are reserved). Clients of `api` and `engine` send a
delegation for the current call's user, and the call's trace and container. The domain service then authorizes the call (see "Authorization").

Clients inherit connection, JWT renewal, deadlines, and error handling from
`naas_abi_core.engine.nats_rpc.NatsRPCClient`; keep domain conversion and exception
mapping in the adapter. Primaries use `respond_protobuf` for bounded replies.
Requests and replies above the broker limit (8 MiB, or lower) overflow as
transfer frames up to 256 MiB; above
that, at the overflow host's capacity, or with an older peer, the call fails
with non-retryable `PAYLOAD_TOO_LARGE`. Micro-service error headers raise
instead of becoming an empty success. Overflowed values are held whole in
memory; results that should not be require streaming or a storage reference. No RPC is automatically replayed after transport failure:
a timeout can hide a completed operation. Reconcile its outcome before retrying.
`close()` releases only the client's transport, including for vector storage.

Run the colocated NATS tests with `--import-mode=importlib`; shared regressions
are in `engine/nats_rpc_test.py` and `engine/nats_rpc_integration_test.py`.
The latter uses a local `nats-server` executable without Docker.
