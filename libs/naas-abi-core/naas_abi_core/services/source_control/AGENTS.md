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

`get_branch(repo_id, name)` reads one branch by its exact name
(`refs/heads/<name>`: never a tag or another ref of that name), or
BranchNotFoundError: Forgejo `GET /repos/{o}/{r}/branches/{name}`, local git
`show-ref --verify refs/heads/<name>` (never `rev-parse`, which falls back to
`refs/tags/refs/heads/<name>`). On Forgejo a missing repository is also
BranchNotFoundError there (each 404 under `/branches` is); the other adapters
give RepoNotFoundError. `list_branches` gives every branch (Forgejo reads pages
until an empty one or one with no new branch, at most 1000; local git names each
by its full name, never `heads/<x>`). The local
git adapter reads a short ref as a branch, then a tag, before any other place git
looks (`refs/<x>`, `$GIT_DIR/<x>`), for reads and for a new branch's source.

Forge access (see "Decision: forge access follows IAM" below):
`remove_collaborator`, `list_user_repos` (what a forge user reaches as a
collaborator, never through a team: Forgejo checks each repository's collaborators), `revoke_git_tokens(user_id, label=None)`, `sweep_git_tokens()` (the
expired tokens of every forge user), `required_approvals(repo_id, branch)`; `mint_git_token(..., label="")` makes a short-lived token; `create_proposal`,
`add_comment`, `submit_review` and `merge` take `actor`, the forge username the
operation is made as (None: the backend's own account).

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
| read | `GetFile`, `GetDiff`: `repo`; `GetBranch`: `branch`; `GetProposal`, `GetProposalDiff`: `proposal` |
| write | `EnsureRepo`: `repo` (creates; `create_repo` is the same action); `UpsertFile`, `UpsertFiles`: `branch/<repo>/<branch>`; `CreateBranch`, `DeleteBranch`: `branch`; `CreateProposal`: `proposal/<repo>/-` (creates); `AddComment`, `SubmitReview`, `Merge`: `proposal`; `MintGitToken` (also `revoke_git_tokens` and `reconcile_forge_user`): `forge_user/<principal>` |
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
  `EnsureUser` and `MintGitToken` on their own forge user (`builtin.self`).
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
- Wire codes `PERMISSION_DENIED` and `NOT_FOUND`; an invisible repository, branch
  or proposal is `REPO_NOT_FOUND`, `BRANCH_NOT_FOUND`, `PROPOSAL_NOT_FOUND`.
- Audit events go through `EventService.emit`.
- Tests: `tests/source_control_authorization_test.py` (the `AuthorizationContract`
  for `GetFile` and `AddCollaborator`, forge-user binding, placement, lists).

## Decision: forge access follows IAM; the forge records the real user

Audit #904, C4 and C5. A forge token reached every repository its user was ever made a
collaborator of, for ever (Forgejo tokens do not expire), whatever IAM said later.
Proposals, comments, reviews and merges were made with the admin token, so the forge
recorded its administrator: an author's own approval counted toward branch protection.

Decision:

- **Short-lived tokens.** `mint_git_token` names each token after the end of its life
  (`abi-<label>-<unix end>-<hex>`, `git_token_ttl_seconds`, 8 hours by default, at most
  a week) and deletes the user's tokens past it, and those named before with no end.
  `label` names what a token is for (`env-<environment>`, `personal`, `clone`);
  `revoke_git_tokens(label=...)` ends those alone, with no label every one.
- **Collaborations in step with IAM.** Each mint first drops the user's collaborations
  IAM no longer allows (`source_control:UpsertFile` on the repository, asked as the
  call's principal). `reconcile_forge_user()` does the same at once and, when one is
  dropped, revokes every token of the user (a token reaches every repository of its
  user). Both, and `revoke_git_tokens`, act for the call's principal only
  (`MintGitToken` on its own `forge_user`). Nexus calls `reconcile_forge_user` after
  each membership or role change (its `coding_environment/forge_access.py`). IAM is
  asked for the person, not for the credential of the call: a key narrowed to one
  workspace keeps the person's collaborations of the others.
- **Access that ends without a mint.** `end_forge_access(principal_id=...)` drops every
  collaboration and token of a person whatever IAM answers (a deactivated or deleted
  account), an admin action on their forge user (`EnsureUser`, held by `api`).
  `sweep_git_tokens()` (`EnsureUser` on every forge user: the platform's) revokes the
  expired tokens of every forge user bound to a principal, of the local auth source
  only (`source_id` 0: an LDAP or OAuth user's source is never touched); a user it
  cannot act as (two-factor authentication, a prohibited login) is logged and the
  sweep goes on. Forgejo's tokens do not
  expire on their own, so their end is the sweep's (Nexus runs it each hour) or the
  next mint's, whichever comes first.
- **One password reset at a time.** Forgejo's token API takes basic auth only, so each
  mint, revoke or sweep sets a throwaway password: the adapter holds a lock per forge
  user for it, and tries a call refused with 401 once again (another process reset
  the password in between).
- **As the user.** The service passes the call's forge username as `actor`; Forgejo
  makes the request with the admin token and `Sudo: <actor>`, so the forge records and
  checks the real author, reviewer and merger. A call for a user with no forge user is
  refused (`ValidationError`: `ensure_user` first); a service acting for no one acts as
  the forge's own account.
- **No self-approval.** `submit_review` refuses (`AccessDeniedError`) an approval by the
  proposal's author. `merge` by the author needs, when the target branch requires
  approvals (`required_approvals`, its protection rules matched as Forgejo's globs:
  `*` stops at `/`, `**` does not), that many approvals by others: each other
  reviewer's latest verdict (approved, changes requested; a comment or a pending
  review changes none) counts once, and the author's own never count
  (`MergeBlockedError`). Known limit: the rule match is case-sensitive and takes
  `[...]` and `{a,b}` as literal text, where Forgejo does not; a rule that uses them
  is not counted here, and Forgejo still checks it at the merge. Forgejo enforces the same once it acts as the user.

Consequences:

- A laptop token (`/api/coding-environments/git-token`) lives a working day; people
  mint a new one, or use a coding environment, whose git asks Nexus for one.
- Minting resets the forge user's throwaway password and calls Forgejo's token API as
  the user (basic auth), as before; revoking does the same.
- Over NATS: `actor` is the owner's to set (the client ignores it), a token minted over
  NATS has no label, and `remove_collaborator`, `list_user_repos`, `revoke_git_tokens`,
  `sweep_git_tokens` and `required_approvals` are not served (`UNIMPLEMENTED`): Nexus calls its engine's
  service in process.
- Local git has no collaborators (nothing to drop) and no proposals; the in-memory
  adapter keeps collaborators and tokens (`token_reaches`, for tests), and refuses
  (not found) a proposal operation of an actor who is no collaborator, as Forgejo does
  for a private repository: a caller grants write before it acts as the user.
- Approvals the forge recorded before under its administrator still count in Forgejo's
  own check of a merge by someone other than the author.
- Tests: `tests/source_control_forge_access_test.py`,
  `adapters/secondary/ForgejoAdapter_test.py`.

## Names

Every value the service passes to an adapter names something inside one
repository (`names.py`), whoever calls (Nexus, a module over NATS, in process):

- a **file path** has no empty, `.`, `..` or `.git` segment, no `?`, `#`, `\`
  or control character (a leading `/` and, for a listing, a trailing `/` are
  accepted);
- a **branch or ref** follows `git check-ref-format` (no `..`, `~`, `^`, `:`,
  space, `@{`, leading `-` or `.`), and has no `#` or `?`;
- a **new branch** (`create_branch`) also takes no name git reads elsewhere
  first (`new_branch_name_ok`): no first segment that is a ref namespace (`refs`,
  `heads`, `tags`, `remotes`, `pull`, `notes`, `for`, ..., in any case) or a
  pseudo-ref (`HEAD`, `ORIG_HEAD`, `FETCH_HEAD`, `AUTO_MERGE`, ...): a branch
  `pull/1/head` would be read as the pull request's `refs/pull/1/head`; and no
  segment that is a full commit id (40 or 64 hex digits): git and Forgejo read a
  branch before a commit of the same name, so it would hide that commit. Short
  hex segments stay allowed (a date such as `20261209` is one);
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
Unsupported methods must explicitly raise `NotImplementedError`.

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
3. Add the relevant factory/configuration wiring.

## NATS RPC adapters

`adapters/primary/source_control__primary_adapter__NATS.py` exposes the service's
protobuf endpoints. `adapters/secondary/SourceControlSecondaryAdapterNATSClient.py` implements the outbound
port. Wire contracts live under `naas_abi_core/proto/source_control/v1/`.

A `NotImplementedError` in the wrapped adapter crosses NATS as the non-retryable
code `UNIMPLEMENTED` and is raised again as `NotImplementedError` by the client.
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
