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

ForgejoAdapter, LocalGitAdapter, InMemoryAdapter, plus `SourceControlSecondaryAdapterNATSClient`.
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
  (`SourceControlSecondaryAdapterNATSClient_broker_test.py`). Forgejo keeps its
  `FakeSession` tests: there is no live Forgejo in CI.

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
