# SourceControl Service - AGENTS.md

## Purpose

Manage repositories, files, branches, proposals, reviews, and checks through interchangeable providers.

## Files

- `SourceControlPorts.py`: port, value types, and domain errors.
- `SourceControlService.py`: service orchestration, routing to forges and event publication.
- `SourceControlFactory.py`: composition helpers.
- `names.py`: what a repository id (with its forge), file path, ref, commit and username may be.
- `opener.py`: the line that names the person in the text of a proposal that the bot opened (below).
- `repo_access.py`: the one rule that gives a person's forge user access to a repository (below).
- `forge_access.py`, `forge_access_host.py`: the access and the git tokens end when the right does (below).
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

### Branch protection

`set_branch_protection(repo_id=..., branch=..., required_approvals=None,
required_checks=None, service_only=False)` makes the protection of a branch, or
changes the one it has: safe to repeat. None keeps the approvals or the checks
that the protection has, and each other thing that it asks for. `service_only`: only the forge account of the adapter
pushes to the branch and merges into it, administrators of the repository too;
a call without it never takes it off. Over NATS, `keep_approvals` and
`keep_checks` say None, so a request of an older client keeps its meaning.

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
  The same holds for a forge user's git tokens: `GitTokenMinted` (also from
  `mint_revocable_git_token`) names the forge user, and `GitTokenRevoked` the
  forge user and the token's name.
- `update_proposal` records `ProposalUpdated`: the new state, target branch and
  title, and the names of the fields that changed (`changed`), never the body.
- Adapters: InMemory gives a random fake token and records it until it is
  revoked. GitHub (`auth: app`) mints an installation token limited to that
  repository (see "GitHub adapter"). GitLab with `repo_tokens: true` mints a
  project access token (see "GitLab adapter"). Forgejo and LocalGit raise
  `NotImplementedError` (Forgejo has no token limited to one repository: it
  keeps `mint_git_token`; LocalGit serves `file://` clones, which need no
  token), and so do GitHub with `auth: token` and GitLab with
  `repo_tokens: false`.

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
branch was modified" to `ProposalHeadChangedError`. Just after a push, GitHub
can still show the old head and answer the merge with 405 ("Base branch was
modified. Review and try the merge again." or "Pull Request is not
mergeable"): the adapter then reads the pull request again and gives
`ProposalHeadChangedError` once the head moved (see "GitHub adapter").

### Merge pinned to a target

`merge(..., target_branch=...)` merges only while the proposal goes into that
branch; else it raises `ProposalTargetChangedError` and merges nothing. Who can
write to a repository can change the target of a proposal at any time, also
between the approval and the merge, and no forge takes the target in the merge
call. So:

- each adapter reads the proposal just before it asks for the merge, and again
  before each new try;
- when the forge refuses the merge to the person, ABI's own account takes over
  only for a branch where tasks land (`tasks_land_on`). Else the refusal stands
  (`MergeBlockedError`);
- after the merge, the service reads the proposal again. Another target is an
  error in the log and `ProposalMergedElsewhereError` (a
  `ProposalTargetChangedError`): the proposal **is** merged, so the event is
  `ProposalMerged`, and the caller says that the code is on the other branch. A
  read that fails gives a warning only.

Some milliseconds stay between the last read and the merge: the last rule
reports a change in that time. Over NATS: `MergeRequest.target_branch` (6) and
the error codes `PROPOSAL_TARGET_CHANGED` and `PROPOSAL_MERGED_ELSEWHERE`. The work service gives the branch on
each merge.

### A branch with more than one merge base

The merge bases are the commits of the base branch that the branch was made on or
merged, without each one that another of them holds. `ForgejoAdapter.get_diff`
refuses a branch with more than one (`ValidationError`, 409): from one merge
base, the diff can hide a file that the merge changes, so the person would
approve less than what lands. To merge the base branch into the branch corrects
it.

### Who opens and merges a proposal

`create_proposal` and `merge` act as the forge user of the **call's person**, on a
forge where the adapter can (`acts_as_users`: Forgejo and InMemory). The proposal, its
merge and its merge commit then show that person. Else the forge's own account (the
bot) acts. This is for each caller, in process and over NATS.

- **The person is the call's verified user** (`CallContext.user`), never a request
  field: the service has no argument for it, and the NATS messages have none. For an
  agent's account that acts for a person, it is that person. An account that acts for
  no one is no person: the bot acts. Only the port has `as_user`, which the service
  alone fills. The NATS client refuses it (`NotImplementedError`): the owning service
  reads the person of the verified caller.
- **The order.** IAM decides the operation (`CreateProposal`, `Merge`). Then the
  service reads the forge user bound to the person's id (`find_user`), and asks IAM
  if the person may write to the repository, with the person's own rights: an agent's
  account with fewer rights does not lower the access of its person. Then it reads
  what the forge lets that user do (`permission_of`). Below `write`, it gives write
  access by the one rule (`grant_repository_access`, `need=WRITE`). It does not touch
  `write` or more: more than IAM gives is for the sweep ("Access ends with the
  right"). Then the forge user acts.
- **The bot acts** when an answer says so: the forge has no user accounts (GitHub,
  GitLab) or is a named forge, the person has no forge user, IAM does not let them
  write to the repository (nothing is granted), the forge refuses that user
  (`AccessDeniedError`), or the adapter's token may not read the forge's users (403:
  it is not an administrator's). A refusal of the merge itself (approvals, checks, a
  head that moved, a conflict) is raised at once, and the bot does not try again.
- **On a branch where tasks land, the bot merges.** Its protection (`service_only`) lets
  only the bot push and merge there, so the forge refuses the person's own merge, and the
  bot does it: the person needs `Merge` in IAM, as for each merge. The proposal still
  shows the person as its author, and the approvals and checks of the branch still hold.
- **An error that is no answer never changes who acts.** When the forge or IAM does not
  answer (no connection, a timeout, a 5xx, 429, a refused login), the call raises and
  the bot does nothing. The caller tries again.
- **The bot's proposals name the person.** The text ends with "Opened for <name>."
  (`opener.py`): the display name from IAM, else the part of the email before the `@`,
  never the email, also when the display name has one in it (`without_emails`,
  `services/iam/person_name.py`). The name is plain text: what a forge acts on is
  removed or broken (`@`, `#12`, `GH-12`, links, `www.` hosts, markup, new lines). The
  name is read before the proposal opens. A caller
  that replaces the text keeps the line: `with_opener(new, opener_of(old))`.
- `update_proposal`, `add_comment`, `submit_review` and `delete_branch` stay the
  bot's.
- **A person does not approve their own proposal.** The forge refuses an approval by
  the author, but the bot submits each review, so the forge cannot see that the
  person is the author. `submit_review` checks it: an approval (each event that is not
  a comment or a request for changes) is `ValidationError` (422) when a forge user
  bound to the call's person opened the proposal, also when an agent's account acts for
  them. The adapter answers it (`opened_by`) with the forge's id of the two accounts,
  never with usernames: a person can rename their own forge user at any moment, also
  between two reads. If the forge user or the proposal cannot be read, or an answer has
  no id, the call raises and approves nothing.
  So on Forgejo an approval needs an administrator's token. The forge itself still
  refuses an approval of a proposal that the bot opened.
- **Over NATS**, `create_proposal` and `submit_review` have a deadline of 30 s
  (`AS_PERSON_TIMEOUT_SECONDS`), as they are up to five calls of the forge, and `merge`
  one of 45 s (`MERGE_TIMEOUT_SECONDS`); or the client's own when it is longer.
- The merge commit has the name and the email of the forge user, as Forgejo writes
  them. A forge user that a forge administrator blocked (`prohibit_login`) still opens
  and merges this way: take the person's rights away in IAM.
- Tests: `tests/source_control_as_person_test.py`, `opener_test.py`,
  `ForgejoAdapter_test.py` and, on a real Forgejo with an administrator's token,
  `ForgejoAdapter_live_test.py`.

### Update a proposal

`update_proposal(*, repo_id, number, state=None, target_branch=None,
title=None, body=None) -> Proposal` closes (`state="closed"`) or reopens
(`"open"`) a proposal, moves it to another target branch, or replaces its
title or body, in one call; it returns the proposal as it is then. A field
left None does not change; at least one is set. An empty body is a change (it
clears the body); an empty or blank title is `ValidationError`. The service
checks the fields (`state` only `open` or `closed`; `target_branch` by git's
rules; no new target with `state="closed"`) before IAM and the adapter. No
event is published.

One rule for every adapter (`proposal_update_steps` in `SourceControlPorts.py`),
checked after the adapter reads the proposal and before it sends anything; a
refused call changes nothing:

* A merged proposal does not change: `ProposalMergedError` (NATS error code
  `PROPOSAL_MERGED`).
* The target changes only when the proposal is open after the call. A new
  target with `state="closed"`, or on a closed proposal that the call does not
  reopen, is `ValidationError` (GitHub refuses the base of a closed pull
  request). To close a proposal on another target: retarget it, then close it
  (two calls).
* A target that is the proposal's own source branch is `ValidationError`.
* A target the repository does not have is `ValidationError`: the adapter reads
  the branch first.
* A reopen with a new target is two requests on every forge: the reopen (with
  the title and body), then the new target. When the forge refuses the second
  (a second open proposal for that source and target), the proposal is open on
  its old target and the call raises `ValidationError`.
* A second open proposal for the same source and target (a reopen, or a
  retarget) is `ValidationError`, from the forge.

Over NATS: `UpdateProposalRequest` (`state` 4, `target_branch` 5, `title` 6,
`body` 7, each `optional`: unset is "does not change"). Adapter mappings:
Forgejo reads `GET /repos/{owner}/{repo}/pulls/{n}` and, for a new target,
`GET /repos/{owner}/{repo}/branches/{target}` (404: `ValidationError`), then
sends `PATCH /repos/{owner}/{repo}/pulls/{n}` with the fields set (`state`,
`base`, `title`, `body`); its 409 for a second open pull request is
`ValidationError`. GitHub and GitLab: in their tables below. InMemory does all
of it (a closed proposal keeps its head and base commits; a reopen needs its
source branch); LocalGit raises `NotImplementedError`, as for its other
proposal methods.

The work service uses it for a landing: a discard closes the pull request,
"reopen and retry" reopens it, and a change of base moves the open pull
request to the new target.

### Conditional writes

`upsert_files(..., expected_head=<commit id>)` commits only if `branch` is still at that
commit (compare-and-swap), else `HeadMovedError` with `.head`, the branch's head now (None
when it is gone); nothing is committed, and a conditional write is one commit, never retried
on a newer head. A missing branch is `BranchNotFoundError`; the service refuses an
`expected_head` that is not a commit id (`ValidationError`). The Slides write path uses it
(ADR `docs/adr/20261223_nexus_slides_write_path.md`, D2):

- **Local git**: the commit is built in an index of its own (`GIT_INDEX_FILE`, from
  `expected_head`'s tree) and the ref swapped with `git update-ref <ref> <new> <expected>`,
  atomic under git's ref lock, across processes. The checkout is not touched, so the plain
  write path checks a branch out with `checkout -f` (index and tree follow a moved ref). A
  write under or over a link, a file or a submodule of the tree is `ValidationError`.
- **In memory**: compared and committed under a lock.
- **Forgejo**: no ref compare-and-swap in its API. The head is checked under the adapter's
  branch lock, then change-files carries every file's blob as it was at `expected_head`
  (`update` + `sha`, `create` for a file it lacked), which Forgejo verifies in its commit; a
  refusal is `HeadMovedError` with the head re-read. A commit that touched other files only
  can land in between; none of the written files is overwritten. Always change-files, even
  for one file; without that route (old Gitea), `NotImplementedError`, never file by file.
- **GitHub**: the commit's parent is `expected_head`, and the ref moves with `force: false`: GitHub
  refuses the update when the branch moved on meanwhile (`HeadMovedError`, never tried again).
- **GitLab**: its commits API has no compare-and-swap on a branch: `NotImplementedError`, nothing
  is sent.
- **NATS**: `UpsertFilesRequest.expected_head` (8); the refusal is the code `HEAD_MOVED` with
  `UpsertFilesResponse.error_detail.head` (3). An engine older than the field commits unconditionally.
- Tests: `tests/source_control__secondary_adapter__generic_test.py`
  (`ConditionalWriteContract`: two writers on one head, four racing threads; run by the
  local git, in-memory and NATS broker tests), `ForgejoAdapter_test.py`,
  `GitHubAdapter_test.py`, `GitLabAdapter_test.py`, `LocalGitAdapter_test.py`.

## Service API

`SourceControlService(adapter)` authorizes each operation (below), delegates to the port and publishes domain events.
See its public methods for orchestration beyond the adapter contract.

## Several forges

One engine can serve several forges at once: its **default forge** (the
adapter given first) and **named forges** (outside forges such as GitHub or
GitLab): `SourceControlService(adapter, forges={"github": github_adapter})`.

- **Repository ids.** A repository of a named forge is `<forge>:<owner>/<name>`
  (`github:acme/app`); a repository of the default forge stays `<owner>/<name>`.
  The full id is the id everywhere outside the adapter: requests, IAM names,
  events and the NATS `repo_id` fields. The service removes the forge and
  calls that forge's adapter with `<owner>/<name>`, so an adapter never sees a
  forge. A forge name is 1 to 32 lowercase letters, digits and `-`, and starts
  with a letter (`names.forge_ok`). An id with a forge the engine does not
  have is not found (`RepoNotFoundError`), as a repository that does not exist.
  `names.split_repo_id`, `names.join_repo_id` and `names.full_repo_id(repo)`
  make and read full ids.
- **`Repo.forge`** is the forge's name, empty for the default forge.
- **New repositories.** `ensure_repo` and `create_repo` take `forge=` (none:
  the default forge); a forge the engine does not have is `ValidationError`.
- **Users stay on the default forge.** `ensure_user`, `find_user` and the git
  tokens of users (`mint_git_token`, `mint_revocable_git_token`,
  `revoke_git_token`) go to the default forge only. Repository tokens
  (`mint_repo_token`) go to the repository's forge.
- **Lists.** `list_repos(forge=None)` lists the default forge; `forge="github"`
  lists that forge; `forge="*"` (`ALL_FORGES`) lists all of them, and raises
  when one fails. The IAM listers of the service (placements of what exists)
  list all forges and leave out a named forge that fails, with a warning.
- **`service.adapter`** stays the default forge's adapter; `service.forges` is
  the named forges, read-only.
- **Configuration.** `source_control_adapter` is the default forge; the
  optional `forges:` map names the others, each with its `adapter` and
  `config`, as `source_control_adapter`:

  ```yaml
  source_control:
    source_control_adapter:
      adapter: "forgejo"
      config: { ... }
    forges:
      github:
        adapter: "github"
        config: { ... }
      gitlab:
        adapter: "gitlab"
        config: { ... }
  ```

  A wrong forge is a configuration error that names it
  (`services.source_control.forges.<name>`). The local storage of the engine
  names the storage of each forge (`forge <name>: ...`).
- **A NATS facade forwards forges.** An engine whose default adapter is
  `nats_rpc` sends the full id and the forge unchanged to the engine it calls,
  which routes them: its `forges:` must be empty (a configuration error
  otherwise), and a named forge is never `nats_rpc`. The client says so with
  `forwards_forges = True`.
- **Subgroups.** An adapter whose forge nests owners says so with
  `nested_owners = True` (GitLab only, see "GitLab adapter"). On such a forge
  an owner can have up to 20 segments (`gitlab:group/sub/app`,
  `names.repo_id_ok(repo_id, nested=True)`). On any other forge a nested owner
  is not found (an id) or `ValidationError` (`ensure_repo`, `create_repo`).
  Nexus opens `<owner>/<name>` ids only: with a GitLab default forge, its
  repository lists leave out projects in subgroups (`repo_access.nexus_repos`).
- Tests: `tests/source_control_forges_test.py` (the landing scenario on a
  named forge, routing, lists, IAM, a NATS facade), the live GitHub and GitLab
  tests (a named-forge class each), and
  `adapters/secondary/SourceControlSecondaryAdapterNATSClient_broker_test.py`.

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
| list | `ListRepos`: each `repo`; `ListContents`, `ListCommits`, `ListWorkflowRuns`, `ListCollaborators`: `repo`; `ListGitTokens`: `forge_user/<principal>`; `ListBranches`: each `branch`; `ListProposals`: each `proposal`; `ListProposalCommits`, `ListComments`, `ListReviews`, `ListChecks`: `proposal` |
| read | `GetFile`, `GetDiff`: `repo`; `GetProposal`, `GetProposalDiff`: `proposal` |
| write | `EnsureRepo`: `repo` (creates; `create_repo` is the same action); `UpsertFile`, `UpsertFiles`: `branch/<repo>/<branch>`; `CreateBranch`, `DeleteBranch`: `branch`; `CreateProposal`: `proposal/<repo>/-` (creates); `AddComment`, `SubmitReview`, `Merge`, `UpdateProposal` (close, reopen, retarget, title and body): `proposal`; `MintRepoToken`: `repo` (`mint_repo_token` and `revoke_repo_token`); `MintGitToken` (`mint_git_token`, `mint_revocable_git_token`), `RevokeGitToken`: `forge_user/<principal>` |
| admin | `DeleteRepo`, `AddCollaborator`, `RemoveCollaborator`: `repo`; `SetBranchProtection`: `branch`; `EnsureUser`: `forge_user/<principal>` |

- **Resources.** `repo/<owner>%2F<name>` is a placed container (the service's id,
  never a Nexus value); its branches `branch/<repo>/<name>` and proposals
  `proposal/<repo>/<number>` take its placement. A repository of a named forge
  is named by its full id: `repo/<forge>%3A<owner>%2F<name>`
  (`repo/github%3Aacme%2Fapp`), so a placement covers one forge only.
  `forge_user/<principal id>` is personal.
- **`own_forge_user` reads the forge user bound to the call's principal now**
  (`find_user` for it), checked as `ensure_user` (`EnsureUser` on its own
  `forge_user`): None before any. A caller that grants something to a person's
  forge user reads it there, never a name it kept: the user may have been renamed
  since, and its old name taken by another principal. Over NATS it is its own
  operation (`abi.svc.source_control.v1.own_forge_user`): the request names no
  principal, and the owning service reads the one of the verified caller. The
  NATS client's `find_user` asks it for the call's own principal only, and
  refuses any other (`NotImplementedError`). Its subject is in the catalog's
  `EnsureUser` action, so a module that holds `EnsureUser` may call it.
- **A write where the work service lands tasks needs the right to merge.**
  At each write the service asks the work service of its engine
  (`services.work.tasks_land_on`), which is the service itself with or without
  NATS, and which answers before it serves too. `UpsertFile`, `UpsertFiles`, `CreateBranch` and
  `DeleteBranch` on such a branch also need `Merge` on `proposal/<repo>/-`: a
  write there is a landing with no pull request. A caller who may merge is not
  asked about (one more check, no read). When the work service can't say it, the write is
  refused for now (503), never let through. Nexus's own publishing calls as
  `api`, which may merge. A NATS facade does not check: the owner does. A write
  names its branch without `refs/`: a forge may read `refs/heads/main` as
  `main`.
- **The principal is the call's**, never a request field: the call's user, or the
  actor when the call is on behalf of no one. `ensure_user` binds the forge user to
  it (`ISourceControlAdapter.find_user`, persisted by Forgejo in the user's local
  `login_name`); a username bound to another principal is refused
  (`AccessDeniedError`). `mint_git_token` mints for that forge user only:
  `user_id` and `external_id` in requests are ignored. Every user holds
  `EnsureUser`, `MintGitToken`, `RevokeGitToken` and `ListGitTokens` on their own forge user
  (`builtin.self`).
- **Git tokens that are revoked.** `mint_revocable_git_token` mints as
  `mint_git_token` and also returns the token's name (`GitToken`; its `repr`
  hides the value). `revoke_git_token(name=...)` revokes a token of the call's
  own forge user only, so a name of another user's token reaches nothing. With
  `holder` it is a token of that principal's forge user: for the engine's own
  account, for nobody, alone; an administrator, a module and a call for a person
  are refused, whatever their policies say. The holder is not asked: they can be
  suspended or deleted. A token that is gone already is not an error. Forgejo
  deletes it by name, with BASIC auth as the user, as it mints (a throwaway
  password set by the admin); LocalGit has no token to revoke; InMemory keeps
  the names (`git_token_names`). The token crosses NATS only in the reply to its caller.
  A sandbox that holds a token revokes it when the sandbox is deleted
  (`coding_environment`). `mint_git_token` gives no name back: nobody can say
  that its token is in use, so the engine revokes it once the time of grace is over
  ("Access ends with the right"). Nexus mints with `mint_revocable_git_token`.
  `list_git_tokens` gives the names of the caller's own tokens that ABI minted.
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
- **An outside repository in a workspace.** A repository of a named forge that
  exists already is placed on the platform when the service first sees it, so
  no workspace holds it. A platform admin gives it to a workspace with
  `iam:PutPlacement`, two placements of service `source_control` in the
  workspace's container:
  1. the canonical name of the repository: its lowercase full id, encoded as
     one segment (`ServiceGuard.canonical_id("repo", "github:acme/app")`,
     `github%3Aacme%2Fapp`);
  2. the same name with `/*` (`github%3Aacme%2Fapp/*`), for its branches and
     proposals.

  The workspace's roles then reach it as any repository placed there. A member
  cannot place it.
- **`add_collaborator` is `AddCollaborator`, an admin action.** A person's forge
  user clones the default forge's repositories with its own token, so the forge
  must let it in. One rule gives that access, for every path that clones
  (`repo_access.grant_repository_access`): IAM decides for the person, on the
  repository as placed, `source_control:UpsertFile` giving `write` and
  `ListContents` alone `read` (a writer before is made a reader); neither gives
  nothing (`RepositoryAccessRefused`); then the grant is made as `api`. A
  repository of a named forge needs none: its clone takes a token for that one
  repository. The paths: Nexus's coding environment routes (`grant_write`, after
  its own check that the repository is placed in the route's workspace or is the
  deployment's shared repository: another workspace's answers as a missing one),
  Nexus's direct agent session start with a repository (404 when the caller may not
  read it), and the work service's clone of a project's repository for a build or a
  Master (`WorkService._ensure_forge_user`, at each clone, for the person
  themself, never their agent's account, to the forge user bound to them then:
  `own_forge_user`).
  `remove_collaborator` is `RemoveCollaborator`, an admin action too, and it needs
  `AddCollaborator` as well: an approval of `source_control:*` with a Deny of
  `AddCollaborator`, from before the action existed, does not open it. It takes what the
  user has as a collaborator. For a member of a team that opens the repository it
  changes nothing and is a `ValidationError`: the team can open repositories that the
  caller may not touch. Only the engine's sweep takes a user out of a team
  (`leave_teams`, in process only). Only the Forgejo adapter names teams: on GitHub and
  GitLab nothing is refused, and an access through a team or a group stays.
  `list_collaborators` is `ListCollaborators`, a list action on the repository. When
  the right ends, the engine takes the access back: "Access ends with the right".
- Lists (`list_repos`, `list_branches`, `list_proposals`) keep the items the caller
  may list, by the full id; branch and proposal lists first need the repository
  to be visible.
- **`mint_repo_token` and `revoke_repo_token` are `MintRepoToken`, a write
  action on the repository as placed**: a token gives git write on it. The
  service checks `permission` (`read` or `write`), `ttl_seconds` (60 to
  86,400) and the token to revoke (`ValidationError`, without the token's
  value) before IAM; a repository id that is not `[<forge>:]<owner>/<name>` is
  not found, as for every operation.
- Wire codes `PERMISSION_DENIED` and `NOT_FOUND`; an invisible repository, branch
  or proposal is `REPO_NOT_FOUND`, `BRANCH_NOT_FOUND`, `PROPOSAL_NOT_FOUND`.
- Audit events go through `EventService.emit`.
- Tests: `tests/source_control_authorization_test.py` (the `AuthorizationContract`
  for `GetFile`, `AddCollaborator` and `MintRepoToken`, a reader who cannot mint,
  forge-user binding, placement, lists).

## Access ends with the right

On the default forge a person's clone uses their own forge user and token, so the
forge, not IAM, answers `git`. The engine that serves keeps the forge equal to IAM
(`forge_access.py` compares, `forge_access_host.py` is its thread; started and
stopped with the lease in `Engine`).

**The rule: IAM decides.** It holds for the forge users that ABI made and for the
tokens that ABI minted:

- no right to a repository in IAM: the forge user loses the access to it, however they
  got it: from a clone, by hand on the forge, or as a member of a team. A user who
  leaves a team keeps, as a collaborator, the other repositories that IAM gives them.
  Those that a group of the identity provider may give them stay too, with at most what
  they can do on the code now. The others end with the team, each one recorded;
- the right to read only: the access becomes `read` (they clone, they cannot push);
- no right to any repository, or a person who is suspended or removed: all their git
  tokens of ABI are revoked too, also one that a sandbox holds. The engine does this as
  itself: over NATS nobody can act for a suspended or deleted person, since IAM gives
  no service token for them;
- a repository that the forge user **owns** and IAM does not give them: taken by the
  forge's own account. A git token can fork a repository, and a proposal in the fork goes
  on receiving the commits of the repository it came from, also after the access there
  ended. The repository gets the name `<name>-<number>`; its collaborators, keys,
  webhooks, mirrors, and the secrets and variables of its Actions are deleted, its open
  proposals are closed, its Actions are off, and a pull mirror does not fetch its source
  by itself any more. It is not archived then, and private; the fork of a public
  repository stays public (see the limits). Its content stays. Until all that is
  done its name ends with `-<number>-taking`: the next pass finishes it, also of an
  engine that started again (its record then names no person). One that IAM places in a
  container is only reported (a warning in the log): other people use it by its name, so
  an administrator changes its owner;
- a git token of ABI (`abi-…`) that nothing uses: revoked after a time of grace.

The Compose files of ABI also start Forgejo without forks (`DISABLE_FORKS`). Set it on a
forge of your own. With a git token a person can also import a repository, which is their
own then: when nobody needs that, set `DISABLE_MIGRATIONS` too.

It never gives anything: a clone does, and a proposal that a person opens or merges
(`grant_repository_access`). It never touches a
forge user that ABI did not make, their tokens, an administrator of the forge, or a
token with another name. On Forgejo, ABI's users are the local accounts with a
`login_name` (only `ensure_user` and a mint write it). An account whose `login_name` is
its own name belongs to the principal with that id. When IAM has none, the account
predates the binding: it belongs to the IAM user with its email, and with no such user
nobody has a right through it. The email never decides first: a module can have said it.
A service account's *name* never decides: only its id does. Nobody takes the id of
another principal as a username (`ensure_user` refuses it).

**An account is known by the forge's number of it, not by its name.** A person changes
the name of their own account at will (`ensure_user`). The adapter gives no account a new
name while the sweep reads a list, or acts on a name (`name_held`).

**One forge belongs to one ABI.** The IAM of a second installation does not know the
people of the first one, and would end their access. A copy of an installation (a
test, a restore) that still names the live forge must have `mode: "off"`.

**When.** After each IAM change (its listener, and the store's revision for a change of
another process) a check of who has less than before, and of each repository that a
person owns; every 5 minutes a sweep of each repository; every 15 minutes the sweep
reads the tokens too. What changes on the forge with no change in IAM (an access by
hand, a new fork) ends at the next of these that looks at it: at most 5 minutes.

**A read error decides nothing.** What could not be read stays as it is, and the
pass runs again after 10 s, then after longer waits:

| Not read | What stays |
|---|---|
| IAM's store (its revision, asked before each act too) | everything |
| the forge's users or repositories | everything |
| the rights of one person | that person's access and tokens |
| the collaborators or teams of one repository | the access to that repository, and in its organization each access through a team, for this pass |
| the tokens of one person | that person's tokens |
| the tokens in use (a sandbox gateway, Nexus's database) | each token that looks unused |
| whether Nexus's moves of rights at a start are done | everything |

**A change that fails in the middle** leaves more access, never less than IAM gives:
the lower access is given before the user leaves the team. The next pass finishes it.
When the forge made a removal and its answer was lost, the next pass sees that and
records it (in memory: not across a restart of the engine).

**What a user may do** is the most of what Forgejo's permission call says and of what
each team gives in any part of the repository (`units_map`: the code, the wiki, the
issues). The call alone can say `read` for a member of a team that may push. Each list
of Forgejo is read until a page is empty: a server with a small `MAX_RESPONSE_ITEMS`
gives short pages.

IAM is asked again for the one person just before each act, and once more after the
other repositories of a team were read. A right that a group of the
identity provider gives travels in the person's sign-in only: a person who would have
the right through a mapped group keeps the access (logged as kept).

**Tokens in use** come from `GitTokenUses`: the engine names those of its own
sandboxes (`CodingEnvironmentService.held_git_tokens`), Nexus those of its coding
environments and those that people took for their computer (`Engine.register_git_token_uses`,
the platform module only). With nobody registered, no token is called unused. A new user
of git tokens registers itself, or its tokens end. The time of grace starts when a sweep
first sees the token unused, because a sandbox holds its token before anything lists it;
Forgejo gives no creation time of a token. Nexus saves the name of a token before it
makes the environment, and starts nothing when it cannot. A name conflict gives back the
environment that has the name: it keeps the token of its clone, and the new one ends at
once. A backend that takes no URL to clone (OpenShell) gets no token from Nexus.

The names go with the environment, also when an administrator deletes it on the System
page, and when it was gone already. A deletion holds no transaction while the backend
works: the tokens first get an end in 30 days, which a deletion that fails takes back
(`git_tokens.ending`).

**Recorded.** `RepoChange` (`remove_collaborator`, `add_collaborator` with the lower
permission, or `take_repository`) and `GitTokenRevoked` hold the person, the repository and the reason
(`no_right`, `read_only`, `suspended`, `removed`, `unused`), never the token. A
token that ends for more than one repository names none. The actions are `api`'s.

```yaml
source_control:
  forge_access:
    mode: "enforce"             # "report": only log what the sweep would do; "off"
    sweep_seconds: 300
    token_sweep_seconds: 900
    token_grace_seconds: 900
```

`mode: "report"` is the dry run: one log line for each change that a sweep would make,
and nothing changes. Run it first on an installation with old tokens: the first sweep
revokes each one that no environment names. That includes the token in the clone of an
environment of an older version, on Coder or in a local directory, that no row names:
push the work with a git token of your own (Clone, on the repository's page). An OpenShell sandbox names
its token itself, and keeps it.

**Limits.** Forgejo 9 and 11 have no call to remove a runner. One that the owner
registered on a repository that was taken stays, with nothing new to run: a job that
waited at that moment can still run, and sees what the repository had then. Do not turn
the Actions of such a repository on again. The owner can take the mark `-taking` off
until the repository moves, and the next call puts it on again: when the engine stops
between the two, no pass finishes that take. A server that has proposals turned off for
all (`DISABLED_REPO_UNITS`) hides the open ones and does not close them, and they still
receive commits: there, the take of each repository that ever had a proposal, a fork or
not, is a failure of each pass. Turn proposals on until the next sweep. Forgejo keeps
the fork of a public repository public and answers 200 to the change: the take ends,
with a warning in the log, and everybody can still read what it has.

**A take that fails** is finished by the next pass (after 10 s, then after longer
waits, at most 5 minutes). Until then:

- *before the transfer*, the person is still the owner. They can open a closed proposal
  again, and it receives commits until the next pass;
- *after the transfer*, the forge's own account is the owner, and the name ends with
  `-<number>-taking`. The person has no access as its owner any more; a collaborator, a
  key or a webhook can still be there.

In both cases the proposals that bring commits from another repository are closed at
once. One error or one timeout in that does not leave another one open; when the forge
does not answer at all, they stay open until the next pass, and the log says so. When a
take fails each time, look at that repository on the forge.

**A transfer that waits** (Forgejo permits no other one meanwhile) is refused first, as
its recipient. The recipient gets `read` for that, which ends with the close. An account
that is not active is active for a moment, with its sign-in off, so nobody can use it. A recipient that the
owner blocked is not blocked for a moment. For an organization, the forge's own account
is one of its owners for a moment; the organization stays in the list of collaborators,
because Forgejo cannot remove it, and opens nothing to its members. When the recipient
was deleted, Forgejo has no call to end the transfer: the person stays the owner, and
each pass is a failure. The proposals that bring commits from another repository are
deleted then, with their reviews and comments, so nothing new arrives, and the
owner cannot make one again. No other error deletes a proposal. An administrator deletes
that repository on the forge.

Each change of a moment is put back, also when the answer to it was lost, and tried two
times. When that fails, a warning in the log says what to look at: an account that has
its sign-in off, an owner too many in an organization, or a block that is missing.

**"Nothing was read" in each pass**, with an error 500 of the forge, means that no
access ends for anybody. Forgejo 9 and 11 answer 500 to each list that has a repository
which is marked as "being transferred" and has no transfer. No call of the forge mends
or deletes that repository: an administrator sets its state back in the database of the
forge. Watch the log for it.

The tokens of a forge user that ABI made and that is not active cannot be read: each
sweep of the tokens says so. They open nothing while the account is not active. The last member of the forge's own team of
owners stays in it. The sweep does
not know who made a deploy key, a webhook or a mirror of a repository that it does not
take: a person whom somebody made its administrator by hand can leave one. Look at them
on the forge when such a person leaves. A repository that somebody renames or moves on
the forge itself keeps its rights under the old name in IAM: rename it through ABI only.
Forgejo lists tokens with BASIC auth as the user only, so
the token sweep sets a throwaway password for each ABI user after each start of the
engine: with a mailer, Forgejo tells the user by email. The named forges have no user
accounts of ABI (`NotImplementedError`): nothing runs for them, nor for a default forge
like that.

A provision or a start whose result is not known (a timeout) counts as failed: its token
ends at once, and a backend that makes the clone all the same (Coder) leaves one that
cannot push. A deletion that is cut off and leaves the
environment there (the process ends, or the database stops) leaves its token 30 days.

Tests: `tests/source_control_forge_access_test.py`; on a real Forgejo and a real NATS
broker, with `git`: `tests/source_control_forge_access_live_test.py`.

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
repository's tree, never in `.git` or through a symbolic link, refuses a ref that
starts with `-` before git runs, puts `--end-of-options` before refs (except in
`checkout`, where git 2.43 would read the `--` that follows as a second ref) and
`--` before paths, and runs every git command with
`core.hooksPath=/dev/null` and `core.fsmonitor=false`. Tests:
`tests/source_control_names_test.py`.

## Adapters

ForgejoAdapter, GitHubAdapter, GitLabAdapter, LocalGitAdapter, InMemoryAdapter, plus `SourceControlSecondaryAdapterNATSClient`.
Unsupported methods must explicitly raise `NotImplementedError`, with the reason
in its message.

- InMemory: files are one flat store for each repository (a read does not
  depend on its ref); commits form a graph, so `get_diff`, a proposal's diff,
  commits and `head_sha`, and a merge follow the branches. A proposal that is
  not open merges no more (`MergeBlockedError`). `update_proposal` follows the
  rule of every adapter ("Update a proposal") and refuses a missing target and
  a second open proposal for one source and target (`ValidationError`), as a
  forge does.
- `get_diff` with a commit the repository does not have raises
  `ValidationError` (InMemory, LocalGit, and Forgejo after it checks that the
  repository exists).
- `Diff.truncated` says that the forge cut the file list, so files that
  changed may be missing: GitHub at 300 files, GitLab when its diffs overflow,
  Forgejo at 300 files (`MAX_DIFF_FILES`, see "Forgejo diff"). InMemory and
  LocalGit list every file: never cut. A caller that must see each changed file (a secret
  scan) stops on a cut list.
- Forgejo and LocalGit raise `NotImplementedError` for `mint_repo_token`
  and `revoke_repo_token`; GitLab mints one only with `repo_tokens: true`
  (see "GitLab adapter").
- Forgejo: `set_branch_protection` changes the rule named as the branch
  (`PATCH /branch_protections/{name}`) when there is one, else makes it (a
  second `POST` is a 403 "Branch protection already exist"). A branch that a
  pattern rule holds (`release/*`) gets its own rule, which wins over the
  pattern: it starts with all that the pattern asks for (approvals, checks,
  files). A later change of the pattern does not reach it. A branch that is
  not there gets no rule (`BranchNotFoundError`): Forgejo names the pattern
  that holds a branch only when it exists, and a rule made before would take
  the approvals of that pattern from it the day it comes. `service_only`
  puts the token's account (`GET /user`) alone on the push and merge
  whitelists, with `apply_to_admins`. The approvals that the rule asks for hold
  for the account's own merge too.
- Forgejo: the rule of `service_only` is a pattern that holds the one branch
  (`[m]ain`, special characters escaped), not the branch's name. Forgejo 11
  lets a write collaborator rename a branch (`PATCH /branches/{name}`), and a
  rule of the exact name goes with it: another branch could then take the name
  with no protection. Forgejo refuses to rename a branch that a pattern holds.
  A rule of the exact name gives its settings to the pattern and is deleted.
  The exact name wins over each pattern, and between patterns the older one
  wins. So when an older pattern (`release/*`) holds the branch, the rule of
  the exact name is kept, or made, beside ours. The branch is then protected,
  but it can be renamed on Forgejo 11: there `set_branch_protection` raises
  `SourceControlError`, until a forge administrator deletes the older pattern
  and makes it again. Forgejo 9 has no rename call (405), so no error. A branch
  name with no ASCII letter or digit is a `ValidationError`. A call without
  `service_only` changes the rules that exist, else makes one of the exact name.
  Verified on Forgejo 9.0.3 and 11.0.16: a write collaborator's commit, push,
  merge and rename are refused, the account's own writes pass, and the other
  branches stay open.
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
  approve its own proposal), the checks, a close, a new target on the closed
  proposal (`ValidationError`), a reopen with a move to a second new branch,
  a close with a new target, a move to a missing branch and a move to its own
  source branch (`ValidationError` each, and the proposal does not change),
  a move back to the default branch with a new title and body, a wait of at most 30 seconds for
  `mergeable`, a merge on a wrong head (`ProposalHeadChangedError`, nothing
  merges), a merge on the head, an update of the merged proposal
  (`ProposalMergedError`), the branch deleted (twice), and the typed
  errors (an unknown repository, proposal, and commit in `get_diff`). `NotImplementedError` at a proposal step skips the
  proposal steps and the test says why; `test_landing_repo_token` mints and
  revokes a repository token, and is skipped when the adapter has none.
- InMemory runs all of it; LocalGit runs its branch and file steps; the NATS
  client runs it over a local `nats-server` on an in-memory forge
  (`SourceControlSecondaryAdapterNATSClient_broker_test.py`). Forgejo, GitHub
  and GitLab keep their `FakeSession` tests in CI: there is no live forge there.
  GitHub runs it live in `GitHubAdapter_live_test.py` (see "GitHub adapter").
  GitLab can run it live in `GitLabAdapter_live_test.py`, but that run has not
  been done yet (see "GitLab adapter"). Forgejo runs it live in
  `ForgejoAdapter_live_test.py` (with a branch diff, see "Forgejo diff",
  a merge conflict, `test_live_merge_conflict`, and a proposal as a user and the rules
  of a protected branch, which need an administrator's token). It
  passes on Forgejo 9.0.3 and 11.0.16 with the token of a user who is not an
  administrator (the repository token step is skipped). See "Forgejo answers
  of the landing scenario".

### Forgejo: acting as a user

With `as_user`, `create_proposal` and `merge` send the administrator's token and the
header `Sudo: <username>`. Forgejo then does the request as that user, with the user's
rights. Checked live on 9.0.3 and 11.0.16: what it refuses to that user is
`AccessDeniedError`, and nothing was done: 404 (a private repository they cannot reach,
a user who is gone), 403 (a token that is not an administrator's), and 405 "User not
allowed to merge PR" (no write access, or not in the merge whitelist of the branch).
Another 405 is the merge's own refusal, as before. `find_user` takes only a list as an
answer: anything else is `SourceControlError`, not "no user".

### Forgejo answers of the landing scenario

Forgejo 9 and 11 answer some steps in their own way. The adapter maps them to
the port's contract (checked live on both versions):

- **Comments on a line.** `add_comment(path=, line=)` makes a review that
  comments (`POST /pulls/{n}/reviews` with `comments`, `new_position`); the
  comment is in that review (`GET /pulls/{n}/reviews/{id}/comments`), not in
  the issue comments. `list_comments` gives the issue comments
  (`GET /issues/{n}/comments`) and the comments of each review that has some
  (`comments_count`; a `PENDING` review is a draft and is left out), in time
  order. A line comment's `line` is its `position` (new side), else its
  `original_position` (old side). A review's own body is not a comment
  (`list_reviews` gives it). `add_comment` on a line gives the comment as
  `list_comments` gives it (its own id, not the review's).
- **A merge while Forgejo checks the pull request.** Just after a push, a new
  target or a refused merge, Forgejo answers the merge with 405 `Please try
  again later`, and nothing merges. `merge` waits and sends the same merge
  again (with `head_sha`: pinned to the same head) after 0.5, 1, 2 and 4
  seconds (`MERGE_CHECKING_WAITS`). Any other 405 is `MergeBlockedError` at
  once. Live, the merge after a refused merge went through at its third try,
  and the merge of a new pull request in 0.7 to 2.5 seconds.
- **A merge conflict.** Forgejo gives the same 405 `Please try again later`
  for a pull request that conflicts, and `GET /pulls/{n}` tells the two apart
  with no field: `mergeable` is false in both, `conflicted_files` is null, and
  an administrator sees the same. So, when the last try is still refused,
  `merge` reads the pull request (`_still_refused`):
  - its head is not `head_sha` any more: `ProposalHeadChangedError` (Forgejo
    gives its 409 once its check ends);
  - `mergeable` is true, or it has no base `sha` or head `sha`:
    `MergeBlockedError`;
  - else it finds the merge base of the live base and head `sha`s from the
    compare's commits, as `get_diff` does (`_merge_base`). It does not use the
    pull request's `merge_base`: Forgejo writes it when its check runs, so it
    can be from before the last push (a builder that merged the base and
    solved the conflict). No merge base (the head is in the base, no shared
    history, a cut commit list): `MergeBlockedError`;
  - it compares the trees of the merge base with the base's and with the
    head's (`/git/trees`; at most `MAX_DIFF_FILES` paths a side), and merges
    each path that both sides changed, each to its own entry, as git does
    (`_conflicting_paths`). The mode and the blob merge each by itself: one
    side's change, or the same change on both sides, merges (so a mode change
    against a content change merges). Two different modes, a change against a
    removal, two different new files, or a submodule conflict. Two different
    contents of one file: its three blobs are read (`/git/blobs`) and their
    lines compared (`difflib`, merge base → base and merge base → head). It
    conflicts when a changed range of one side overlaps or touches (git
    conflicts on next lines too) a changed range of the other, unless the two
    changes are the same. A binary blob, a blob over `MAX_DIFF_BLOB` or one
    the forge does not give whole conflicts. At most
    `MAX_CONFLICT_LINE_MERGES` (20) paths get their lines compared.
  - A path that conflicts: `MergeConflictError` ("changed on both sides: …",
    five paths at most). Else `MergeBlockedError`: its text ends with "(not
    all paths compared)" when a side's tree was cut, a path was over the cap,
    a blob read failed or the budget was spent, so a person knows why a
    Retry may not help.
  - A read that fails (a forge error, a `requests` error, a body that is not
    JSON) or a spent budget before the paths: `MergeBlockedError`. The reads
    have `CONFLICT_READ_BUDGET` (15 s) from their start: each request waits
    no longer than what is left, and none starts after it.

  The lines are `difflib`'s, not git's: they can differ when lines repeat. A
  path that git merges cleanly does not stay refused: Forgejo's check finds
  the pull request mergeable, and it merges during the waits (live on 9 and
  11). Only a Forgejo that checks for longer than all the waits reads the
  paths; a false conflict then sends the task back to its builder, who
  rebases. A conflict's merge takes about 8.3 seconds (live: 7.5 s of waits,
  then the reads).
- **The deadline of a merge over NATS.** `SourceControlSecondaryAdapterNATSClient`
  gives `merge` a deadline of `MERGE_TIMEOUT_SECONDS` (45 s), or the client's
  own `timeout_seconds` when it is longer; the other calls keep the client's
  (10 s by default). With 10 s, a merge that goes through at its last try or a
  conflict's reads can pass the deadline while the forge merged: the caller
  then gets no answer, and a retry finds the pull request merged. A Forgejo
  adapter behind NATS needs a deadline above the waits (7.5 s) plus its reads
  (at most `CONFLICT_READ_BUDGET`, 15 s).
- **The delete of a missing branch** is a 500 with an empty message (Forgejo's
  log: `DeleteBranch: object does not exist`), not a 404. On a 500,
  `delete_branch` reads the branch (`GET /branches/{name}`): its 404 is
  `BranchNotFoundError`; a branch that is there raises the 500 again.
- **The branches of a missing repository.** `list_branches` maps the 404 of
  `GET /branches` to `RepoNotFoundError` (the list names no branch).

### Forgejo diff

Forgejo's compare (`GET /repos/{o}/{r}/compare/{base}...{head}`) gives no usable
file list: Forgejo 9 gives only `total_commits` and `commits`; Forgejo 11 adds
`files`, one entry for each commit that changed a path (a path two times when two
commits change it), with no patch and no counts. The web route
`compare/{base}...{head}.diff` is missing on Forgejo 9, and on Forgejo 11 it
diffs from the base's head, not from the merge base. So `get_diff`:

1. reads the compare's commits only. No commit: an empty diff, after this one
   request.
2. takes the head (the commit that is no other's parent) and the merge base: a
   parent outside the list. When the branch merged the base, there are more
   such parents; a compare of two of them says which one holds the other, and
   the newest is the merge base (git's `base...head`). No such parent: the
   branch shares no history with the base, and each file is added.
3. compares the merge base's tree with the head's (`GET /git/trees/{sha}`, page
   by page on `total_count`), and reads a folder only when its tree changed.
4. reads each changed blob (`GET /git/blobs/{sha}`) and makes its patch: hunks
   of three context lines, from the first `@@` on (as a forge's `patch`), with
   git's `\ No newline at end of file`, and counts its added and removed lines.
   The lines are matched by `difflib` (autojunk on, after the common first and
   last lines): a valid patch whose hunks can differ from git's.

Each path comes once, sorted. A blob with a NUL byte in its first 8000 bytes
(git's rule) gets git's `Binary files a/x and b/x differ` line (`/dev/null` for
a side that is missing), which the work service shows as binary. A blob over
`MAX_DIFF_BLOB` (1 MiB) on one side is not read: no patch, counts 0. So is a
blob that Forgejo does not give whole: over its `[api] DEFAULT_MAX_BLOB_SIZE`
(10 MiB by default; an admin can set it lower) `/git/blobs` gives an empty
`content` with the blob's `size`, and a decoded blob of another length than its
tree entry's `size` gets no patch either. An empty text there would hide the new
lines: with no patch, a reader that must see them (the landing's secret scan)
reads the whole file, and the Changes tab shows the file with +0 −0 and "The
forge gives no diff for this file". A mode change only, and a non-empty blob
moved with no change (`renamed`, with `old_path`), get an empty patch. A
submodule gets git's `Subproject commit` line on its side (the other side, a
file, its own lines). Past `MAX_DIFF_FILES` (300) files, or with fewer commits than
`total_commits`, the diff is `truncated`.

A base Forgejo does not have is a 404; a head it does not have is a 500 (git's
"bad revision", which Forgejo shows to an administrator only). Either one, in
a repository that exists, is `ValidationError`; for a 500 the adapter first
reads the head's commit (`GET /git/commits/{head}`, the head as one encoded
segment: Forgejo 9 and 11 find a branch with slashes there, checked live), and
raises the 500 again when the commit is there. `get_proposal_diff` keeps the `Binary files` line of
a binary file too.

Tests: `ForgejoAdapter_diff_test.py` replays the answers of Forgejo 9.0.3 and
11.0.16 (`forgejo_recordings/`), and checks the limits on made-up answers.
`ForgejoAdapter_live_test.py::test_live_branch_diff` runs on a live Forgejo.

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
| `ensure_user`, `find_user`, `list_forge_users`, `mint_git_token`, `mint_revocable_git_token`, `revoke_git_token`, `list_git_tokens` | `NotImplementedError`: the adapter acts as one bot; ABI does not manage GitHub accounts, and ABI IAM decides who may act. Use `mint_repo_token` |
| `ensure_repo` | `GET /repos/{o}/{r}`; when missing, `create_repo` |
| `create_repo` | `POST /orgs/{owner}/repos`, or `POST /user/repos` (`auth: token`, an owner that is not `organization` and is the token's own user, from `GET /user`). 422 "name already exists": `RepoExistsError` |
| `Repo.empty` | GitHub has no flag: a repository with `size` 0 (KB, computed late) is empty when `GET /repos/{o}/{r}/branches?per_page=1` is empty (one read for each repository of size 0; a failed read: not empty) |
| `list_repos` | App: `GET /installation/repositories`. Token: `GET /orgs/{organization}/repos`, else `GET /user/repos` |
| `delete_repo` | `DELETE /repos/{o}/{r}` |
| `add_collaborator` | `PUT /repos/{o}/{r}/collaborators/{user}` (read: `pull`, write: `push`, admin: `admin`); GitHub sends an invitation; safe to call again |
| `remove_collaborator` | `DELETE /repos/{o}/{r}/collaborators/{user}`, then the user's open invitations. A team or the organization can still give access: `list_collaborators` shows it |
| `list_collaborators` | `GET /repos/{o}/{r}/collaborators?affiliation=all` (maintain: `write`, triage: `read`) |
| `list_contents`, `get_file` | `GET /repos/{o}/{r}/contents/{path}?ref=`; a file over 1 MB: `GET /git/blobs/{sha}`. A directory in `get_file`: `ValidationError`. 404 "This repository is empty.": `list_contents` gives `[]` |
| `upsert_file` | Contents API `PUT`, with the blob `sha` when the file exists; on a 409 or 422 sha race, read again and try once more |
| `upsert_files` | One commit with the Git Data API: the ref, its commit and tree, a blob for each file, a tree on the base tree (`sha: null` deletes; the delete of a missing path is dropped), the commit (author when given), the ref moved with `force: false`. 422 "not a fast forward": start again, 3 times at most. A path in the base tree keeps its mode (`100755`, `120000`), read with `GET /git/trees/{sha}` once for each folder on the way; a new path gets `100644` |
| `list_commits` | `GET /repos/{o}/{r}/commits?per_page=<limit>&sha=<ref>` (100 at most) |
| `list_branches` | `GET /repos/{o}/{r}/branches`, with `protected` |
| `create_branch` | `GET /repos/{o}/{r}/commits/{from_ref}`, then `POST /git/refs`. 422 "Reference already exists": `BranchNameConflictError`; an unknown `from_ref`: `BranchNotFoundError` |
| `delete_branch` | `DELETE /repos/{o}/{r}/git/refs/heads/{name}`; 404 or 422: `BranchNotFoundError` |
| `get_diff` | `GET /repos/{o}/{r}/compare/{base}...{head}`; a 404 or 422 with an existing repository: `ValidationError`. GitHub lists 300 files at most, with no flag and no paging: a list of 300 is `truncated` |
| `create_proposal` | `POST /pulls`; reviewers with `POST /pulls/{n}/requested_reviewers` (when GitHub refuses them, the proposal is given and a warning is logged). 422 "A pull request already exists": the open one from that head into that base (`GET /pulls?head=<owner>:<branch>&base=<base>&state=open`) |
| `list_proposals` | `GET /pulls?state=` (`merged` and `closed` read the closed ones: merged has `merged_at`). Limit: `merged` and `closed` filter the 1,000 newest closed pull requests; older ones are not given, and nothing shows it |
| `get_proposal` | `GET /pulls/{n}`; while `mergeable` is null, read again 3 times at most, 1 second apart (still null: `False`). `approvals`: users whose latest review that approves, asks for changes or was dismissed is an approval (a comment changes nothing, as on GitHub). `head_sha`: `head.sha` |
| `update_proposal` | `GET /pulls/{n}` (merged, `merged` or `merged_at`: `ProposalMergedError`, nothing sent), the rule of every adapter ("Update a proposal"), for a new target `GET /branches/{target}` (404: `ValidationError`), then `PATCH /pulls/{n}` with the fields set: `state` (`open`, `closed`), `base`, `title`, `body`; a reopen with a new base is two `PATCH`es (`state`, then `base`: GitHub refuses the base of a closed pull request). 422 (a second open pull request) is `ValidationError` |
| `get_proposal_diff` | `GET /pulls/{n}/files` |
| `list_proposal_commits` | `GET /pulls/{n}/commits` (newest last) |
| `list_comments` | `GET /issues/{n}/comments` and `GET /pulls/{n}/comments` (line comments: `line`, else `original_line`), in time order |
| `add_comment` | No path: `POST /issues/{n}/comments`. A path and a line: `POST /pulls/{n}/comments` with `commit_id` (the head) and `side: RIGHT`; a path alone: `subject_type: file` |
| `list_reviews` | `GET /pulls/{n}/reviews` (APPROVED, CHANGES_REQUESTED, COMMENTED, PENDING; dismissed ones dropped) |
| `submit_review` | `POST /pulls/{n}/reviews` with `APPROVE`, `REQUEST_CHANGES` or `COMMENT`. 422 "Can not approve your own pull request": `AccessDeniedError` with that reason |
| `list_checks` | On the head commit: `GET /commits/{sha}/check-runs` (not completed: pending; success, neutral, skipped: success, `conclusion` the forge's word; else failure) and `GET /commits/{sha}/status` (success; pending; failure or error: failure) |
| `list_workflow_runs` | `GET /actions/runs?per_page=<limit>` (`status`: the conclusion once completed; `workflow_id`: the workflow file) |
| `set_branch_protection` | `GET`, then `PUT /branches/{b}/protection` (required approving reviews, required status check contexts; `service_only`: `restrictions` to the token's user or the App, and `enforce_admins`). The `PUT` replaces the whole protection, so what the call does not name is sent as it was read: a pull request required with 0 approvals, the App of each check, `lock_branch`, `block_creations`. `service_only` does not keep `allow_force_pushes` and `allow_deletions`: they are for each writer. With `enforce_admins`, the approvals and the checks required, and a lock, stop ABI's own merge until they are met or taken off: ABI gets no bypass. Only a repository of an organization takes `restrictions`: else GitHub's refusal is the error. 403 on a plan without protection: `AccessDeniedError` with GitHub's reason |
| `merge` | `GET /pulls/{n}` (not open: `MergeBlockedError`; another head: `ProposalHeadChangedError`), then `PUT /pulls/{n}/merge` with `merge_method` (`merge`, `squash`, `rebase`) and `sha` = `head_sha`. 409: `ProposalHeadChangedError`. 405: nothing merged; `GET /pulls/{n}` again: another head is `ProposalHeadChangedError`, `mergeable` false is `MergeConflictError`. Else, for the 405s that GitHub gives while it still works on a push ("Base branch was modified. Review and try the merge again.", "Pull Request is not mergeable"; `_MERGE_RETRY_REASONS`), the same merge (still pinned to `head_sha`) after 0.5, 1, 2 and 4 seconds (`MERGE_RETRY_WAITS`). After the last wait, or for any other 405 (a branch rule): `MergeBlockedError` with GitHub's reason. Live, the merge pinned to the head read before a push got 405 "Pull Request is not mergeable", and the read after it showed the new head |
| `mint_repo_token` | `auth: app`: `POST /app/installations/{id}/access_tokens` with `repositories: [<name>]` and `permissions: {contents: <read or write>, metadata: read}`; username `x-access-token`; `expires_at` is GitHub's (1 hour at most, whatever `ttl_seconds`). `auth: token`: `NotImplementedError` (the sandbox gets the one token through the secret grant) |
| `revoke_repo_token` | `auth: app`: `GET /installation/repositories` with that token (401, or another repository: nothing to revoke), then `DELETE /installation/token` with it (401: revoked already). `auth: token`: `NotImplementedError` |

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
  `api_url`, which is https (http only on a loopback host, so the token never
  goes in clear text; as for GitHub). The adapter follows no redirect (a 3xx is a `SourceControlError`),
  masks the token in every text it makes, and its repr, the config's repr and
  the config's errors never show it: a wrong `gitlab` config raises
  `SourceControlConfigurationError` with the fields and their problems only,
  not a pydantic error, whose text holds the input.
- **Repository ids.** `owner/name` is the project's path, sent URL-encoded as
  one segment (`/projects/owner%2Fname`).
- **Subgroups.** The adapter says `nested_owners = True`: the owner of a project
  in a subgroup is the subgroup's full path, up to 20 segments
  (`group/sub/name`, sent as `/projects/group%2Fsub%2Fname`). `create_repo`
  looks up the subgroup's namespace (`GET /namespaces/group%2Fsub`), and
  returns `owner="group/sub"`. With `group` set, the group and its subgroups
  are allowed (any letter case), nothing else.
- **Errors (all methods).** 404 is the not-found error of what was asked
  (`RepoNotFoundError` when GitLab says "Project Not Found",
  `BranchNotFoundError`, `ProposalNotFoundError`). A missing file, tree or
  ref in `get_file`, `list_contents` or `list_commits` is `RepoNotFoundError`
  with status 404, as in Forgejo and InMemory: callers (Nexus slides and
  sheets) catch it for a missing file. GitLab also answers 401 to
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
| `ensure_user`, `find_user`, `list_forge_users`, `mint_git_token`, `mint_revocable_git_token`, `revoke_git_token`, `list_git_tokens` | `NotImplementedError`: ABI does not manage GitLab accounts; the adapter acts as one bot |
| `ensure_repo` | `GET /projects/{id}`; when it is missing, `create_repo` |
| `create_repo` | With `group` set, an `owner` other than it or one of its subgroups is `ValidationError`. `GET /namespaces/{owner}`, then `POST /projects` (`namespace_id`, `path`, `name`, `visibility`, `initialize_with_readme`). "has already been taken" (any letter case) is `RepoExistsError` |
| `list_repos` | `group` set: `GET /groups/{group}/projects?include_subgroups=true`; else `GET /projects?membership=true&min_access_level=30`. All pages (`X-Next-Page`), at most 1,000. A project in a subgroup (`a/b/c`) has the subgroup as its owner (`a/b`); a path deeper than 20 owner segments is left out |
| `delete_repo` | `DELETE /projects/{id}` |
| `add_collaborator` | `GET /users?username=`, then `POST /projects/{id}/members` (read 20, write 30, admin 40); 409 (a member already): `PUT /projects/{id}/members/{user_id}` |
| `remove_collaborator` | `DELETE /projects/{id}/members/{user_id}` (404: not a member). A group can still give access: `list_collaborators` shows it |
| `list_collaborators` | `GET /projects/{id}/members/all`, the highest level of each |
| `list_contents` | `GET /projects/{id}/repository/tree?path=&ref=`, all pages |
| `get_file` | `GET /projects/{id}/repository/files/{path}?ref=` (the default branch when no ref), base64; a file that is not UTF-8 is binary |
| `upsert_file`, `upsert_files` | One commit: `POST /projects/{id}/repository/commits`; each path `create` or `update` by whether it exists on the branch (`HEAD …/repository/files/{path}`), `delete` only for a path that exists. A 400 race ("already exists", "doesn't exist"): read again and try once more |
| `list_commits` | `GET /projects/{id}/repository/commits?ref_name=&per_page=` |
| `list_branches` | `GET /projects/{id}/repository/branches`, all pages, with `protected` |
| `create_branch` | `POST /projects/{id}/repository/branches?branch=&ref=`; "Branch already exists" is `BranchNameConflictError` |
| `delete_branch` | `DELETE /projects/{id}/repository/branches/{name}`; 404 is `BranchNotFoundError` |
| `get_diff` | `GET /projects/{id}/repository/compare?from=&to=`; a 404 for a ref, in a project that exists, is `ValidationError`. `compare_timeout` (GitLab's name for a diff that went past its limits) is `truncated` |
| `create_proposal` | `POST /projects/{id}/merge_requests` (`reviewer_ids` from the usernames). 409 (one is open for that source and target): the open one is returned |
| `list_proposals` | `GET /projects/{id}/merge_requests?state=` (`open` is `opened`; `closed`, `merged`, `all`), all pages, at most 1,000. `number` is the `iid` |
| `get_proposal` | `GET …/merge_requests/{iid}`. `mergeable`: false with `has_conflicts`, true when `detailed_merge_status` is `mergeable` (on a GitLab before 15.6, which has no `detailed_merge_status`: `merge_status` is `can_be_merged`); while GitLab still computes it (`unchecked`, `checking`, `preparing`, `approvals_syncing`, `cannot_be_merged_recheck`), read again, 3 times at most, 1 second apart. `approvals` from `…/approvals` (`approved_by`). `head_sha` is `sha` |
| `update_proposal` | `GET …/merge_requests/{iid}` (`merged`: `ProposalMergedError`; `locked`, while GitLab merges it: `ValidationError`; nothing sent), the rule of every adapter ("Update a proposal"), for a new target `GET …/repository/branches/{target}` (404: `ValidationError`), then `PUT …/merge_requests/{iid}` with the fields set: `state_event` (`close` when it is open, `reopen` when it is closed; nothing when it has the state asked), `target_branch`, `title`, `description`; a reopen with a new target is two `PUT`s (`reopen`, then `target_branch`). Nothing to change: no `PUT` (GitLab takes no empty update). 409 (another open merge request from the source branch), 400 and 422 are `ValidationError`. A project in a subgroup as for the other merge request calls |
| `get_proposal_diff` | `GET …/merge_requests/{iid}/diffs`, all pages |
| `list_proposal_commits` | `GET …/merge_requests/{iid}/commits`, reversed (newest last) |
| `list_comments` | `GET …/merge_requests/{iid}/discussions`, all pages: the notes that are not `system` and not reviews; `path` and `line` from a note's `position` (`new_path`, `new_line`) |
| `add_comment` | No path: `POST …/notes`. With `path` and `line`: `POST …/discussions` with a `text` position from the merge request's `diff_refs`. A path without a line is `ValidationError` |
| `list_reviews` | Each approval (`approved_by`) as an `approved` review (id `approval-<user id>`), then the review notes (below) |
| `submit_review` | See "Reviews on GitLab" |
| `list_checks` | The jobs of the head pipeline (`head_pipeline.id`, then `GET /projects/{id}/pipelines/{pipeline}/jobs`, all pages). See "Checks on GitLab" |
| `list_workflow_runs` | `GET /projects/{id}/pipelines?per_page=<limit>`: `name` (else `pipeline`), `workflow_id` `.gitlab-ci.yml`, `run_number` (`iid`), `event` (`source`), `head_branch` (`ref`), `head_sha` (`sha`), `url` (`web_url`) |
| `set_branch_protection` | `GET /projects/{id}/protected_branches/{branch}`; a protection that lets in more than push 40, merge 30 (`service_only`: merge 40): `PATCH`, or `DELETE`, then `POST /projects/{id}/protected_branches`. See "Protection on GitLab" |
| `merge` | Reads the merge request first (not open: `MergeBlockedError`; another head than `head_sha`: `ProposalHeadChangedError`, nothing sent), then `PUT …/merge_requests/{iid}/merge` with `sha` = `head_sha`. 409 "SHA does not match HEAD" is `ProposalHeadChangedError`; 406, or 422 "cannot be merged", is `MergeConflictError`; 405 is `MergeBlockedError` with GitLab's reason and the `detailed_merge_status` |
| `mint_repo_token` | `repo_tokens: true`: `POST /projects/{id}/access_tokens`. See "Repository tokens on GitLab". `repo_tokens: false`: `NotImplementedError` |
| `revoke_repo_token` | `repo_tokens: true`: `DELETE /personal_access_tokens/self` with that token. `repo_tokens: false`: `NotImplementedError` |

GitLab limits:

- **Reviews on GitLab.** GitLab has no review object. `approve` is
  `POST …/approve`; a body, when given, goes as a plain note once the
  approval is in (a refused approval leaves no note). When the bot approved
  already, nothing is sent and the approval that is there is given (GitLab
  answers 401 to a second approve). `comment` is a
  note that ends with the marker `<!-- abi-review: comment -->` (GitLab does
  not show an HTML comment); `list_reviews` gives such notes as reviews, and
  `list_comments` leaves them out. `changes_requested` is a note with the
  marker `<!-- abi-review: changes_requested -->`, then
  `POST …/unapprove` when the bot had approved. A project setting that
  refuses the approval (the author cannot approve) is `AccessDeniedError` with
  GitLab's reason. Anyone who can write a note can write a marker: read a
  review's `author`.
- **Checks on GitLab.** No head pipeline: no checks. A pipeline without jobs
  is one check, `pipeline`. `success` passes; `skipped`, and a `manual` or
  `failed` job with `allow_failure`, do not block (status `success`, the job's
  status in `conclusion`); a `manual` job without `allow_failure` holds the
  pipeline until someone runs it (pending); `failed`, `canceled` and
  `canceling` fail; any other status is pending. The jobs list has no bridge
  (trigger) jobs: when the pipeline failed and no job check fails, one more
  check, `pipeline`, fails.
- **Protection on GitLab.** The adapter asks for push 40 and merge 30, or merge
  40 with `service_only`: ABI gives people and repository tokens Developer (30)
  at most, so only its own account and the project's Maintainers pass (GitLab
  names one account only on Premium). A level that is stricter ("No one",
  administrators) stays, and a protection that lets in nobody else is not
  touched. When the ABI account can then not merge, GitLab's refusal says it.
  With `service_only`, people, groups and deploy keys that the protection names
  go; a list that held names only gets the adapter's own account.
  The levels change in place (`PATCH`): the approval rules that name the
  protection stay on it, and the branch is never open. Verified on GitLab
  19.7 with no license; its documentation says that this needs Premium. A
  GitLab that can't do it (4xx, or a level that did not change) gets the
  protection deleted and made again; when it refuses the new one (429, 5xx, a
  network error), the adapter tries once to put the old one back, then raises
  the first error. A protection with a part that this would lose (an approval
  rule that names it, the code owners' approval, a name, who may unprotect) is
  never replaced: each call is the error. GitLab applies the most permissive of the rules that
  hold a branch, so with `service_only` a pattern (`release/*`) or a rule of
  the group that lets others in is an error that names it: the adapter does not
  change that rule.
  GitLab cannot require named checks: with `required_checks` the
  adapter turns on the project setting `only_allow_merge_if_pipeline_succeeds`
  (project-wide; an empty list leaves it as it is). `required_approvals` above
  0 is an approval rule (`abi <branch>`, `/projects/{id}/approval_rules`),
  always scoped to the branch's protection as it is now; 0 removes that rule
  when it exists. Approval rules need GitLab Premium: a 403, or a 404 that is
  not "Project Not Found", on `approval_rules` is `ValidationError` "required
  approvals need GitLab Premium (approval rules), and the Maintainer role"
  (with 0 approvals, it is no error: there is no rule to remove). Any other
  refusal keeps its own error.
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
- **Live, in part.** The protection of a branch ran on GitLab 19.7 with no
  license (`test_live_branch_protection_for_the_service_only`). The landing
  scenario, and what only Premium has (approval rules, names on a protection),
  are checked only against the fake GitLab answers of `GitLabAdapter_test.py`.
  Run the live test before you depend on GitLab.

`get_diff(base, head)` reads like Forgejo's compare (`base...head`, from the merge
base) on Forgejo and local git: one `DiffFile` per file with its status (`added`,
`modified`, `removed`, `renamed`, `copied`), line counts, patch and, for a rename, the
old path. So a deck's history diff works on `abi dev` (#2209). The in-memory adapter
reports no files.

`get_file(ref=<commit id>)` reads a file as it was at that commit, on every adapter
(`ConditionalWriteContract`); Sheets and Documents compare a save's base with the head
this way (#1301).

## Factory

Use `SourceControlFactory` for the existing provider composition helpers
(`SourceControlServiceForgejo`, `SourceControlServiceGitHub`,
`SourceControlServiceGitLab`, `SourceControlServiceInMemory`,
`SourceControlServiceLocalGit`).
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
`ProposalHeadChangedError` crosses as `PROPOSAL_HEAD_CHANGED`,
`ProposalTargetChangedError` as `PROPOSAL_TARGET_CHANGED`,
`ProposalMergedElsewhereError` as `PROPOSAL_MERGED_ELSEWHERE`, and
`ProposalMergedError` as `PROPOSAL_MERGED`. The RPCs
`mint_repo_token` and `revoke_repo_token` carry a token only in the reply to
the caller (`MintRepoTokenResponse.repo_token`) and in the revoke request; no
log or error records it (the engine's log sink has no `diagnose`).
`adapters/secondary/SourceControlSecondaryAdapterNATSClient_broker_test.py` runs the
admin operations against a local `nats-server` (no Docker).

Full ids cross NATS in the `repo_id` fields. `Repo.forge` (field 11),
`EnsureRepoRequest.forge` and `CreateRepoRequest.forge` (field 6) and
`ListReposRequest.forge` (field 2) carry the forge; empty is the default
forge. A primary that wraps a bare adapter (no service) has the default forge
only: a named forge is `VALIDATION_ERROR`, and `*` lists that adapter.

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
