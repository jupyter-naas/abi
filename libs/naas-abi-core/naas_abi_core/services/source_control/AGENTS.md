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
  revoked. Forgejo and LocalGit raise `NotImplementedError` (Forgejo has no
  token limited to one repository: it keeps `mint_git_token`; LocalGit
  serves `file://` clones, which need no token).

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
client raises again as `ProposalHeadChangedError`.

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

ForgejoAdapter, GitLabAdapter, LocalGitAdapter, InMemoryAdapter, plus `SourceControlSecondaryAdapterNATSClient`.
Unsupported methods must explicitly raise `NotImplementedError`, with the reason
in its message.

- InMemory: files are one flat store for each repository (a read does not
  depend on its ref); commits form a graph, so `get_diff`, a proposal's diff,
  commits and `head_sha`, and a merge follow the branches. A proposal that is
  not open merges no more (`MergeBlockedError`).
- `get_diff` with a commit the repository does not have raises
  `ValidationError` (InMemory, LocalGit, and Forgejo after it checks that the
  repository exists).
- Forgejo and LocalGit raise `NotImplementedError` for `mint_repo_token`
  and `revoke_repo_token`; GitLab mints one only with `repo_tokens: true`
  (see "GitLab adapter").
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
  (`SourceControlSecondaryAdapterNATSClient_broker_test.py`). Forgejo keeps its
  `FakeSession` tests: there is no live Forgejo in CI. GitLab can run it live on
  a scratch project when its variables are set (`GitLabAdapter_live_test.py`),
  but that run has not been done yet: see the GitLab adapter's tests below.

### GitLab adapter

`adapters/secondary/GitLabAdapter.py`: gitlab.com and self-managed GitLab over
the REST API (v4). It acts as one bot: one token with the `api` scope (on
gitlab.com Free, a bot user's personal access token; on Premium, Ultimate or a
self-managed GitLab, it can be a group access token). ABI IAM decides who may
act, so the adapter manages no GitLab account.

```yaml
source_control:
  source_control_adapter:
    adapter: "gitlab"
    config:
      api_url: "https://gitlab.com/api/v4"   # self-managed: https://<host>/api/v4
      token: "{{ secret.GITLAB_TOKEN }}"     # scope api
      group: ""          # set: ensure_repo and create_repo make projects there only; scope of list_repos
      repo_tokens: false # true only where project access tokens exist (Premium, Ultimate, self-managed)
      timeout: 30
```

- **The token.** It goes in the `PRIVATE-TOKEN` header, only to the origin of
  `api_url`. The adapter follows no redirect (a 3xx is a `SourceControlError`),
  masks the token in every text it makes, and its repr, the config's repr and
  the config's errors never show it: a wrong `gitlab` config raises
  `SourceControlConfigurationError` with the fields and their problems only,
  not a pydantic error, whose text holds the input.
- **Repository ids.** `owner/name` is the project's path, sent URL-encoded as
  one segment (`/projects/owner%2Fname`). Projects in subgroups are out of
  reach for now (the routing task adds them).
- **Errors (all methods).** 404 is the not-found error of what was asked
  (`RepoNotFoundError` when GitLab says "Project Not Found",
  `BranchNotFoundError`, `ProposalNotFoundError`). GitLab also answers 401 to
  a good token that has no right for the operation: the adapter then asks
  `GET /user` once, and raises `AccessDeniedError` "GitLab refused this to
  <bot>: <reason>", or "GitLab refused the token" when `/user` refuses it too.
  403 is `AccessDeniedError`; 400 and 422 are `ValidationError` (unless the
  table says otherwise); 429 is a `SourceControlError` with status 429 and the
  `Retry-After` value in `retry_after` (the adapter does not sleep); 5xx is a
  `SourceControlError` with the status. A message is GitLab's `message` (a
  string, a list or an object), else its `error`, on one line, at most 400
  characters.

| Method | GitLab REST v4 |
|---|---|
| `ensure_user`, `find_user`, `mint_git_token`, `mint_revocable_git_token`, `revoke_git_token` | `NotImplementedError`: ABI does not manage GitLab accounts; the adapter acts as one bot |
| `ensure_repo` | `GET /projects/{id}`; when it is missing, `create_repo` |
| `create_repo` | With `group` set, an `owner` other than it is `ValidationError`. `GET /namespaces/{owner}`, then `POST /projects` (`namespace_id`, `path`, `name`, `visibility`, `initialize_with_readme`). "has already been taken" (any letter case) is `RepoExistsError` |
| `list_repos` | `group` set: `GET /groups/{group}/projects?include_subgroups=false`; else `GET /projects?membership=true&min_access_level=30`. All pages (`X-Next-Page`), at most 1,000 |
| `delete_repo` | `DELETE /projects/{id}` |
| `add_collaborator` | `GET /users?username=`, then `POST /projects/{id}/members` (read 20, write 30, admin 40); 409 (a member already): `PUT /projects/{id}/members/{user_id}` |
| `list_contents` | `GET /projects/{id}/repository/tree?path=&ref=`, all pages |
| `get_file` | `GET /projects/{id}/repository/files/{path}?ref=` (the default branch when no ref), base64; a file that is not UTF-8 is binary |
| `upsert_file`, `upsert_files` | One commit: `POST /projects/{id}/repository/commits`; each path `create` or `update` by whether it exists on the branch (`HEAD …/repository/files/{path}`), `delete` only for a path that exists. A 400 race ("already exists", "doesn't exist"): read again and try once more |
| `list_commits` | `GET /projects/{id}/repository/commits?ref_name=&per_page=` |
| `list_branches` | `GET /projects/{id}/repository/branches`, all pages, with `protected` |
| `create_branch` | `POST /projects/{id}/repository/branches?branch=&ref=`; "Branch already exists" is `BranchNameConflictError` |
| `delete_branch` | `DELETE /projects/{id}/repository/branches/{name}`; 404 is `BranchNotFoundError` |
| `get_diff` | `GET /projects/{id}/repository/compare?from=&to=`; a 404 for a ref, in a project that exists, is `ValidationError` |
| `create_proposal` | `POST /projects/{id}/merge_requests` (`reviewer_ids` from the usernames). 409 (one is open for that source and target): the open one is returned |
| `list_proposals` | `GET /projects/{id}/merge_requests?state=` (`open` is `opened`; `closed`, `merged`, `all`), all pages, at most 1,000. `number` is the `iid` |
| `get_proposal` | `GET …/merge_requests/{iid}`. `mergeable`: false with `has_conflicts`, true when `detailed_merge_status` is `mergeable`; while GitLab still computes it (`unchecked`, `checking`, `preparing`, `approvals_syncing`), read again, 3 times at most, 1 second apart. `approvals` from `…/approvals` (`approved_by`). `head_sha` is `sha` |
| `get_proposal_diff` | `GET …/merge_requests/{iid}/diffs`, all pages |
| `list_proposal_commits` | `GET …/merge_requests/{iid}/commits`, reversed (newest last) |
| `list_comments` | `GET …/merge_requests/{iid}/discussions`, all pages: the notes that are not `system` and not reviews; `path` and `line` from a note's `position` (`new_path`, `new_line`) |
| `add_comment` | No path: `POST …/notes`. With `path` and `line`: `POST …/discussions` with a `text` position from the merge request's `diff_refs`. A path without a line is `ValidationError` |
| `list_reviews` | Each approval (`approved_by`) as an `approved` review (id `approval-<user id>`), then the review notes (below) |
| `submit_review` | See "Reviews on GitLab" |
| `list_checks` | The jobs of the head pipeline (`head_pipeline.id`, then `GET /projects/{id}/pipelines/{pipeline}/jobs`). See "Checks on GitLab" |
| `list_workflow_runs` | `GET /projects/{id}/pipelines?per_page=<limit>`: `name` (else `pipeline`), `workflow_id` `.gitlab-ci.yml`, `run_number` (`iid`), `event` (`source`), `head_branch` (`ref`), `head_sha` (`sha`), `url` (`web_url`) |
| `set_branch_protection` | `DELETE` then `POST /projects/{id}/protected_branches` (push 40, merge 30). See "Protection on GitLab" |
| `merge` | Reads the merge request first (not open: `MergeBlockedError`; another head than `head_sha`: `ProposalHeadChangedError`, nothing sent), then `PUT …/merge_requests/{iid}/merge` with `sha` = `head_sha`. 409 "SHA does not match HEAD" is `ProposalHeadChangedError`; 406, or 422 "cannot be merged", is `MergeConflictError`; 405 is `MergeBlockedError` with GitLab's reason and the `detailed_merge_status` |
| `mint_repo_token` | `repo_tokens: true`: `POST /projects/{id}/access_tokens`. See "Repository tokens on GitLab". `repo_tokens: false`: `NotImplementedError` |
| `revoke_repo_token` | `repo_tokens: true`: `DELETE /personal_access_tokens/self` with that token. `repo_tokens: false`: `NotImplementedError` |

GitLab limits:

- **Reviews on GitLab.** GitLab has no review object. `approve` is
  `POST …/approve` (a body, when given, goes as a plain note). `comment` is a
  note that ends with the marker `<!-- abi-review: comment -->` (GitLab does
  not show an HTML comment); `list_reviews` gives such notes as reviews, and
  `list_comments` leaves them out. `changes_requested` is a note with the
  marker `<!-- abi-review: changes_requested -->`, then
  `POST …/unapprove` when the bot had approved. A project setting that
  refuses the approval (the author cannot approve) is `AccessDeniedError` with
  GitLab's reason. Anyone who can write a note can write a marker: read a
  review's `author`.
- **Checks on GitLab.** No head pipeline: no checks. A pipeline without jobs
  is one check, `pipeline`. `success` passes; `skipped`, `manual`, and a
  `failed` job with `allow_failure` do not block (status `success`, the job's
  status in `conclusion`); `failed`, `canceled` and `canceling` fail; any other
  status is pending.
- **Protection on GitLab.** GitLab cannot require named checks: with
  `required_checks` the adapter turns on the project setting
  `only_allow_merge_if_pipeline_succeeds` (project-wide; an empty list leaves
  it as it is). `required_approvals` above 0 is an approval rule
  (`abi <branch>`, `/projects/{id}/approval_rules`), which needs GitLab
  Premium: on Free the adapter raises `ValidationError` "required approvals
  need GitLab Premium".
- **Merge methods on GitLab.** `squash` sends `squash: true`. `merge` and
  `rebase` use the project's own merge method (merge commit, merge commit with
  semi-linear history, or fast-forward): set it on the project.
- **Deletion delay.** gitlab.com can keep a deleted project "marked for
  deletion" for some days: its path stays taken until GitLab removes it.
- **Repository tokens on GitLab.** Project access tokens need Premium or
  Ultimate on gitlab.com (any license on a self-managed GitLab) and the
  Maintainer role. With `repo_tokens: true` the adapter mints one named
  `abi-<random>`, scope `read_repository` or `write_repository`, role
  Developer (30). GitLab counts in days and a token stops at midnight UTC at
  the start of its `expires_at` date, so the adapter asks the day after the
  end of `ttl_seconds`: the token lives at least `ttl_seconds`, at most about
  two days, and `RepoToken.expires_at` is that midnight. `username` is
  `oauth2` (GitLab accepts any non-blank user name with the token over
  HTTPS). A revoke asks GitLab which token it is (`GET
  /personal_access_tokens/self` with it; 401: expired or revoked, nothing to
  do), checks that it is a token of that project (`GET
  /projects/{id}/access_tokens/{token id}` with the bot token; 404: nothing to
  revoke), then revokes it with itself. The bot token is never revoked. With
  `repo_tokens: false` (gitlab.com Free), give the bot token to a sandbox
  through a secret grant instead.
- Tests: `GitLabAdapter_test.py` (a fake session: each method, each error,
  pages, both values of `repo_tokens`, no token in an error, no request off
  the API origin) and `GitLabAdapter_live_test.py`, the landing scenario on a
  scratch project, which runs only when `SOURCE_CONTROL_LIVE_GITLAB_TOKEN` and
  `SOURCE_CONTROL_LIVE_GITLAB_PROJECT` are set (`SOURCE_CONTROL_LIVE_GITLAB_API_URL`
  for another GitLab than gitlab.com), with `repo_tokens: false`. Else it is
  skipped.
- **Not run live yet.** The GitLab landing scenario has not run on a real
  GitLab. The adapter is checked only against the fake GitLab answers of
  `GitLabAdapter_test.py`. Run the live test before you depend on GitLab.

## Factory

Use `SourceControlFactory` for the existing provider composition helpers
(`SourceControlServiceForgejo`, `SourceControlServiceGitLab`,
`SourceControlServiceInMemory`, `SourceControlServiceLocalGit`).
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
