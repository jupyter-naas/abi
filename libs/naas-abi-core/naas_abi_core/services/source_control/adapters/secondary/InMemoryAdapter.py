from __future__ import annotations

import secrets
import threading
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.source_control.names import commit_ok
from naas_abi_core.services.source_control.SourceControlPorts import (
    PROPOSAL_CLOSED,
    PROPOSAL_MERGED,
    PROPOSAL_OPEN,
    REVIEW_APPROVED,
    REVIEW_CHANGES_REQUESTED,
    REVIEW_COMMENT,
    AccessDeniedError,
    Branch,
    BranchNameConflictError,
    BranchNotFoundError,
    Check,
    Collaborator,
    Comment,
    Commit,
    ContentEntry,
    Diff,
    DiffFile,
    FileContent,
    FileWrite,
    ForgeUser,
    GitToken,
    HeadMovedError,
    ISourceControlAdapter,
    MergeBlockedError,
    MergeResult,
    Proposal,
    ProposalHeadChangedError,
    ProposalNotFoundError,
    Repo,
    RepoExistsError,
    RepoNotFoundError,
    RepoToken,
    Review,
    SourceControlError,
    ValidationError,
    WorkflowRun,
    check_target,
    proposal_update_steps,
)

# Forge review "event" verbs -> normalized review state.
_REVIEW_EVENTS = {
    "APPROVED": REVIEW_APPROVED,
    "APPROVE": REVIEW_APPROVED,
    "REQUEST_CHANGES": REVIEW_CHANGES_REQUESTED,
    "REQUEST_CHANGE": REVIEW_CHANGES_REQUESTED,
    "COMMENT": REVIEW_COMMENT,
}


class InMemoryAdapter(ISourceControlAdapter):
    """In-process fake git forge.

    Fully functional for unit-testing the domain and for driving the prototype
    frontend without a live Forgejo/Gitea. Repositories, branches, proposals,
    comments, reviews and branch protection all live in memory.

    One flat file tree per repository, shared by its branches; each commit
    keeps the tree as it was, so a file reads back at a commit id. Commits form
    a graph (each records its parents and the paths it changed), so diffs, a
    proposal's commits, its head and a merge follow the branches. Repository
    tokens are random fakes, recorded until revoked.
    """

    acts_as_users = True

    def __init__(self) -> None:
        self._users: dict[str, str] = {}  # username -> user id
        self._owners: dict[str, str] = {}  # username -> external id
        self._forge_users: dict[str, str] = {}  # external id -> username
        self._repos: dict[str, dict] = {}  # repo_id -> record
        self._repo_tokens: dict[str, dict] = {}  # token -> repo_id, permission, end
        self._git_tokens: dict[str, dict[str, str]] = {}  # username -> name -> token
        self._counter = 0
        # Conditional writes compare and commit under it.
        self._write_lock = threading.Lock()

    def _next_id(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}-{self._counter}"

    def _next_sha(self) -> str:
        """A commit id shaped like git's (40 hexadecimal digits)."""
        self._counter += 1
        return f"{self._counter:040x}"

    @staticmethod
    def _record(repo: dict, sha: str) -> None:
        """Keep the tree as of commit ``sha`` (contents are shared, not copied)."""
        repo.setdefault("trees", {})[sha] = dict(repo.get("files", {}))

    def _repo(self, repo_id: str) -> dict:
        if repo_id not in self._repos:
            raise RepoNotFoundError(repo_id)
        return self._repos[repo_id]

    # -- commit graph -------------------------------------------------------

    def _new_commit(
        self,
        repo: dict,
        *,
        parents: tuple[str, ...],
        changes: dict[str, str],
        message: str,
        author: str,
    ) -> Commit:
        """Record a commit: its parents and the paths it changed (path ->
        added | modified | removed)."""
        sha = self._next_sha()
        commit = Commit(sha=sha, message=message.split("\n", 1)[0], author=author)
        repo.setdefault("graph", {})[sha] = {
            "parents": parents,
            "changes": dict(changes),
            "commit": commit,
        }
        self._record(repo, sha)
        return commit

    @staticmethod
    def _resolve(repo: dict, ref: str | None) -> str | None:
        """The commit a branch name or a commit id names, or None."""
        if not ref:
            return None
        if ref in repo["branches"]:
            return repo["branches"][ref]["commit_sha"]
        if ref in repo.get("graph", {}):
            return ref
        return None

    @staticmethod
    def _ancestors(repo: dict, sha: str | None) -> set[str]:
        graph = repo.get("graph", {})
        seen: set[str] = set()
        todo = [sha] if sha else []
        while todo:
            current = todo.pop()
            if current in seen or current not in graph:
                continue
            seen.add(current)
            todo.extend(graph[current]["parents"])
        return seen

    def _between(self, repo: dict, base: str | None, head: str | None) -> list[str]:
        """The commits of ``head`` that ``base`` does not have, oldest first
        (a commit id is its counter, so its number is its age)."""
        new = self._ancestors(repo, head) - self._ancestors(repo, base)
        return sorted(new, key=lambda sha: int(sha, 16))

    def _changes(self, repo: dict, base: str | None, head: str | None) -> Diff:
        changes: dict[str, str] = {}
        for sha in self._between(repo, base, head):
            for path, status in repo["graph"][sha]["changes"].items():
                before = changes.get(path)
                if before == "added" and status == "removed":
                    del changes[path]
                elif before == "added":
                    continue
                elif before == "removed" and status != "removed":
                    changes[path] = "modified"
                else:
                    changes[path] = status
        return Diff(
            files=tuple(
                DiffFile(path=path, status=status, additions=0, deletions=0)
                for path, status in sorted(changes.items())
            )
        )

    def _write_commit(
        self,
        repo: dict,
        branch: str,
        changes: dict[str, str],
        message: str,
        author_name: str | None,
    ) -> Commit:
        """A commit of ``changes`` on ``branch`` (none: no branch moves)."""
        head = repo["branches"].get(branch, {}).get("commit_sha")
        commit = self._new_commit(
            repo,
            parents=(head,) if head else (),
            changes=changes,
            message=message,
            author=author_name or "in-memory",
        )
        if branch in repo["branches"]:
            repo["branches"][branch]["commit_sha"] = commit.sha
        repo.setdefault("commits", []).insert(0, {"ref": branch, "commit": commit})
        return commit

    def _proposal(self, repo_id: str, number: int) -> dict:
        repo = self._repo(repo_id)
        for proposal in repo["proposals"]:
            if proposal["number"] == number:
                return proposal
        raise ProposalNotFoundError(f"{repo_id}#{number}")

    # -- Port implementation ------------------------------------------------

    def ensure_user(
        self,
        *,
        external_id: str,
        email: str,
        username: str,
        vouched_email: bool = False,
    ) -> str:
        bound = self._owners.get(username)
        if bound is not None and bound != external_id:
            raise AccessDeniedError(
                f"Forge user {username} belongs to another principal"
            )
        if username not in self._users:
            self._users[username] = self._next_id("user")
        self._owners[username] = external_id
        self._forge_users[external_id] = username
        return self._users[username]

    def find_user(self, *, external_id: str) -> str | None:
        return self._forge_users.get(external_id)

    def ensure_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        repo_id = f"{owner}/{name}"
        if repo_id not in self._repos:
            graph: dict[str, dict] = {}
            branches: dict[str, dict] = {}
            if auto_init:
                initial = self._new_commit(
                    {"graph": graph},
                    parents=(),
                    changes={"README.md": "added"},
                    message="Initial commit",
                    author="in-memory",
                )
                branches["main"] = {"name": "main", "commit_sha": initial.sha}
            self._repos[repo_id] = {
                "id": self._next_id("repo"),
                "owner": owner,
                "name": name,
                "default_branch": "main" if auto_init else "",
                "branches": branches,
                "proposals": [],
                "protection": {},  # branch -> {required_approvals, required_checks, service_only}
                "private": private,
                "empty": not auto_init,
                "files": {"README.md": f"# {name}\n"} if auto_init else {},
                "graph": graph,
            }
            for branch in branches.values():
                self._record(self._repos[repo_id], branch["commit_sha"])
        return self._to_repo(self._repos[repo_id])

    def create_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        repo_id = f"{owner}/{name}"
        if any(existing.lower() == repo_id.lower() for existing in self._repos):
            raise RepoExistsError(f"Repository {repo_id} exists")
        return self.ensure_repo(
            owner=owner, name=name, private=private, auto_init=auto_init
        )

    def list_contents(
        self, *, repo_id: str, path: str = "", ref: str | None = None
    ) -> list[ContentEntry]:
        files = self._repo(repo_id).get("files", {})
        # Flat fake tree: only top-level files are modelled.
        return sorted(
            (
                ContentEntry(name=p, path=p, type="file", size=len(c))
                for p, c in files.items()
            ),
            key=lambda e: e.name.lower(),
        )

    def get_file(
        self, *, repo_id: str, path: str, ref: str | None = None
    ) -> FileContent:
        repo = self._repo(repo_id)
        files = repo.get("files", {})
        if ref and ref not in repo["branches"] and commit_ok(ref):
            trees = repo.get("trees", {})
            if ref not in trees:
                raise RepoNotFoundError(f"{repo_id}@{ref}")
            files = trees[ref]
        if path not in files:
            raise RepoNotFoundError(f"{repo_id}:{path}")
        stored = files[path]
        if isinstance(stored, bytes):
            try:
                text = stored.decode("utf-8")
                is_binary = False
            except UnicodeDecodeError:
                text = None
                is_binary = True
            return FileContent(
                path=path,
                name=path.rsplit("/", 1)[-1],
                size=len(stored),
                text=text,
                is_binary=is_binary,
                data=stored,
            )
        return FileContent(
            path=path, name=path.rsplit("/", 1)[-1], size=len(stored), text=stored
        )

    def upsert_file(
        self,
        *,
        repo_id: str,
        path: str,
        content: str | bytes,
        message: str,
        branch: str,
        author_name: str | None = None,
        author_email: str | None = None,
    ) -> Commit:
        repo = self._repo(repo_id)
        if branch and branch not in repo["branches"]:
            raise BranchNotFoundError(f"{repo_id}@{branch}")
        store = repo.setdefault("files", {})
        status = "modified" if path in store else "added"
        store[path] = content
        repo["empty"] = False
        return self._write_commit(repo, branch, {path: status}, message, author_name)

    def upsert_files(
        self,
        *,
        repo_id: str,
        files: Sequence[FileWrite],
        message: str,
        branch: str,
        author_name: str | None = None,
        author_email: str | None = None,
        expected_head: str | None = None,
    ) -> Commit:
        with self._write_lock:
            return self._upsert_files(
                repo_id=repo_id,
                files=files,
                message=message,
                branch=branch,
                author_name=author_name,
                expected_head=expected_head,
            )

    def _upsert_files(
        self,
        *,
        repo_id: str,
        files: Sequence[FileWrite],
        message: str,
        branch: str,
        author_name: str | None,
        expected_head: str | None,
    ) -> Commit:
        writes = [item for item in files if item.path]
        if not writes:
            raise SourceControlError("upsert_files requires at least one path")
        repo = self._repo(repo_id)
        if branch and branch not in repo["branches"]:
            raise BranchNotFoundError(f"{repo_id}@{branch}")
        if expected_head is not None:
            head = repo["branches"].get(branch, {}).get("commit_sha")
            if head != expected_head:
                raise HeadMovedError(
                    f"{repo_id}@{branch} is at {head}, not {expected_head}", head=head
                )
        store = repo.setdefault("files", {})
        changes: dict[str, str] = {}
        for item in writes:
            if item.delete:
                if store.pop(item.path, None) is not None:
                    changes[item.path] = "removed"
            else:
                changes[item.path] = "modified" if item.path in store else "added"
                store[item.path] = item.content
        repo["empty"] = False
        return self._write_commit(repo, branch, changes, message, author_name)

    def list_commits(
        self, *, repo_id: str, ref: str | None = None, limit: int = 20
    ) -> list[Commit]:
        repo = self._repo(repo_id)
        commits = repo.get("commits", [])
        out: list[Commit] = []
        for entry in commits:
            if ref and entry.get("ref") not in (None, ref):
                continue
            commit = entry.get("commit")
            if isinstance(commit, Commit):
                out.append(commit)
            if len(out) >= limit:
                break
        return out

    def list_repos(self) -> list[Repo]:
        return [self._to_repo(record) for record in self._repos.values()]

    def delete_repo(self, *, repo_id: str) -> None:
        self._repo(repo_id)
        del self._repos[repo_id]

    def add_collaborator(
        self, *, repo_id: str, username: str, permission: str = "write"
    ) -> None:
        self._repo(repo_id).setdefault("collaborators", {})[username] = permission

    def remove_collaborator(self, *, repo_id: str, username: str) -> None:
        self._repo(repo_id).get("collaborators", {}).pop(username, None)

    def list_collaborators(self, *, repo_id: str) -> list[Collaborator]:
        held = self._repo(repo_id).get("collaborators", {})
        return [
            Collaborator(name, held[name], user_id=self._users.get(name, ""))
            for name in sorted(held)
        ]

    def find_repo(self, *, repo: Repo) -> Repo | None:
        return next((now for now in self.list_repos() if now.id == repo.id), None)

    def take_repo(self, *, repo: Repo) -> str:
        name = f"{repo.name}-{repo.id}"
        record = self._repos.pop(f"{repo.owner}/{repo.name}")
        record.update(owner="in-memory", name=name, collaborators={})
        self._repos[f"in-memory/{name}"] = record
        return f"in-memory/{name}"

    def list_forge_users(self) -> list[ForgeUser]:
        return [
            ForgeUser(name, external_id=self._owners[name], id=self._users[name])
            for name in sorted(self._owners)
        ]

    def _require_writer(self, repo_id: str, as_user: str | None) -> None:
        """A user who opens or merges a proposal writes to the repository, as its
        owner or a collaborator; None is the forge's own account."""
        repo = self._repo(repo_id)
        if as_user is None or as_user == repo["owner"]:
            return
        if repo.get("collaborators", {}).get(as_user) not in ("write", "admin"):
            raise AccessDeniedError(f"{as_user} may not write to {repo_id}", status=404)

    def permission_of(self, *, repo_id: str, username: str) -> str | None:
        repo = self._repo(repo_id)
        if username == repo["owner"]:
            return "admin"
        return repo.get("collaborators", {}).get(username)

    def _to_repo(self, record: dict) -> Repo:
        repo_id = f"{record['owner']}/{record['name']}"
        return Repo(
            id=record["id"],
            name=record["name"],
            owner=record["owner"],
            default_branch=record["default_branch"],
            clone_url=f"https://forge.local/{repo_id}.git",
            html_url=f"https://forge.local/{repo_id}",
            private=bool(record.get("private", True)),
            empty=bool(record.get("empty", False)),
            owner_id=self._users.get(record["owner"], ""),
        )

    def list_branches(self, *, repo_id: str) -> list[Branch]:
        repo = self._repo(repo_id)
        return [
            Branch(
                name=b["name"],
                commit_sha=b["commit_sha"],
                protected=b["name"] in repo["protection"],
            )
            for b in repo["branches"].values()
        ]

    def create_branch(self, *, repo_id: str, name: str, from_ref: str) -> Branch:
        repo = self._repo(repo_id)
        if name in repo["branches"]:
            raise BranchNameConflictError(f"branch '{name}' already exists")
        # From the commit ``from_ref`` names; one it does not know gives the
        # branch a commit of its own, as before the commit graph.
        sha = self._resolve(repo, from_ref)
        if sha is None:
            sha = self._next_sha()
            self._record(repo, sha)
        repo["branches"][name] = {"name": name, "commit_sha": sha}
        return Branch(name=name, commit_sha=sha, protected=name in repo["protection"])

    def delete_branch(self, *, repo_id: str, name: str) -> None:
        repo = self._repo(repo_id)
        if name not in repo["branches"]:
            raise BranchNotFoundError(f"{repo_id}@{name}")
        del repo["branches"][name]

    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff:
        repo = self._repo(repo_id)
        base_sha, head_sha = self._resolve(repo, base), self._resolve(repo, head)
        if base_sha is None or head_sha is None:
            missing = base if base_sha is None else head
            raise ValidationError(f"Unknown commit in {repo_id}: {missing}")
        return self._changes(repo, base_sha, head_sha)

    def create_proposal(
        self,
        *,
        repo_id: str,
        title: str,
        body: str,
        source_branch: str,
        target_branch: str,
        reviewers: list[str] | None = None,
        as_user: str | None = None,
    ) -> Proposal:
        repo = self._repo(repo_id)
        self._require_writer(repo_id, as_user)
        number = len(repo["proposals"]) + 1
        record = {
            "id": self._next_id("pr"),
            "number": number,
            "title": title,
            "body": body,
            "state": PROPOSAL_OPEN,
            "source_branch": source_branch,
            "target_branch": target_branch,
            "author": as_user or "in-memory",
            "comments": [],
            "reviews": [],
            "merge_sha": None,
            # Kept when the proposal merges: its head and its target then.
            "head_sha": None,
            "base_sha": None,
        }
        repo["proposals"].append(record)
        return self._to_proposal(repo_id, record)

    def _heads(self, repo_id: str, record: dict) -> tuple[str | None, str | None]:
        """The proposal's (target, head) commits: the branches' while it is
        open, the ones it merged when it is merged."""
        if record["state"] != PROPOSAL_OPEN:
            return record["base_sha"], record["head_sha"]
        repo = self._repo(repo_id)
        return (
            self._resolve(repo, record["target_branch"]),
            self._resolve(repo, record["source_branch"]),
        )

    def _to_proposal(self, repo_id: str, record: dict) -> Proposal:
        approvals = sum(1 for r in record["reviews"] if r["state"] == REVIEW_APPROVED)
        return Proposal(
            id=record["id"],
            number=record["number"],
            title=record["title"],
            body=record["body"],
            state=record["state"],
            source_branch=record["source_branch"],
            target_branch=record["target_branch"],
            author=record["author"],
            mergeable=record["state"] == PROPOSAL_OPEN,
            approvals=approvals,
            html_url=f"https://forge.local/{repo_id}/pulls/{record['number']}",
            head_sha=self._heads(repo_id, record)[1],
        )

    def list_proposals(self, *, repo_id: str, state: str = "open") -> list[Proposal]:
        repo = self._repo(repo_id)
        return [
            self._to_proposal(repo_id, record)
            for record in repo["proposals"]
            if state == "all" or record["state"] == state
        ]

    def get_proposal(self, *, repo_id: str, number: int) -> Proposal:
        return self._to_proposal(repo_id, self._proposal(repo_id, number))

    def opened_by(self, *, repo_id: str, number: int, external_id: str) -> bool:
        # A name keeps its principal here, also after a new one was bound.
        author = self.get_proposal(repo_id=repo_id, number=number).author
        return self._owners.get(author) == external_id

    def update_proposal(
        self,
        *,
        repo_id: str,
        number: int,
        state: str | None = None,
        target_branch: str | None = None,
        title: str | None = None,
        body: str | None = None,
    ) -> Proposal:
        repo = self._repo(repo_id)
        record = self._proposal(repo_id, number)
        if state not in (None, PROPOSAL_OPEN, PROPOSAL_CLOSED):
            raise ValidationError(f"Unknown proposal state: {state!r}")
        # The rule of every adapter: merged, a target on a closed proposal, its
        # own source as target (nothing changes then).
        proposal_update_steps(
            name=f"{repo_id}#{number}",
            current=record["state"],
            source_branch=record["source_branch"],
            state=state,
            target_branch=target_branch,
        )
        target = record["target_branch"] if target_branch is None else target_branch
        if target_branch is not None and target_branch not in repo["branches"]:
            # As a forge does: a target must be a branch of the repository.
            raise ValidationError(f"{repo_id} has no branch {target_branch}")
        opened = record["state"] if state is None else state
        if opened == PROPOSAL_OPEN:
            if record["state"] != PROPOSAL_OPEN and (
                record["source_branch"] not in repo["branches"]
            ):
                raise ValidationError(f"{repo_id}#{number}: its source branch is gone")
            if any(
                other is not record
                and other["state"] == PROPOSAL_OPEN
                and other["source_branch"] == record["source_branch"]
                and other["target_branch"] == target
                for other in repo["proposals"]
            ):
                raise ValidationError(
                    f"{repo_id}: an open proposal from {record['source_branch']}"
                    f" into {target} exists"
                )
        if opened != record["state"]:
            if opened == PROPOSAL_CLOSED:
                # A closed proposal keeps the commits it had, as on a forge.
                base, head = self._heads(repo_id, record)
                record["base_sha"], record["head_sha"] = base, head
            else:
                record["base_sha"] = record["head_sha"] = None
            record["state"] = opened
        record["target_branch"] = target
        if title is not None:
            record["title"] = title
        if body is not None:
            record["body"] = body
        return self._to_proposal(repo_id, record)

    def get_proposal_diff(self, *, repo_id: str, number: int) -> Diff:
        record = self._proposal(repo_id, number)
        base, head = self._heads(repo_id, record)
        if head is None:
            return Diff(files=())
        return self._changes(self._repo(repo_id), base, head)

    def list_proposal_commits(self, *, repo_id: str, number: int) -> list[Commit]:
        record = self._proposal(repo_id, number)
        base, head = self._heads(repo_id, record)
        if head is None:
            return []
        repo = self._repo(repo_id)
        return [repo["graph"][sha]["commit"] for sha in self._between(repo, base, head)]

    def list_workflow_runs(self, *, repo_id: str, limit: int = 20) -> list[WorkflowRun]:
        self._repo(repo_id)
        return []

    def list_comments(self, *, repo_id: str, number: int) -> list[Comment]:
        record = self._proposal(repo_id, number)
        return [
            Comment(
                id=c["id"],
                path=c["path"],
                line=c["line"],
                body=c["body"],
                author=c["author"],
                created_at=c["created_at"],
            )
            for c in record["comments"]
        ]

    def add_comment(
        self,
        *,
        repo_id: str,
        number: int,
        body: str,
        path: str | None = None,
        line: int | None = None,
    ) -> Comment:
        record = self._proposal(repo_id, number)
        comment = Comment(
            id=self._next_id("comment"),
            path=path,
            line=line,
            body=body,
            author="in-memory",
            created_at=None,
        )
        record["comments"].append(
            {
                "id": comment.id,
                "path": comment.path,
                "line": comment.line,
                "body": comment.body,
                "author": comment.author,
                "created_at": comment.created_at,
            }
        )
        return comment

    def list_reviews(self, *, repo_id: str, number: int) -> list[Review]:
        record = self._proposal(repo_id, number)
        return [
            Review(
                id=r["id"],
                state=r["state"],
                body=r.get("body", ""),
                author=r.get("author", "in-memory"),
                submitted_at=r.get("submitted_at"),
            )
            for r in record["reviews"]
        ]

    def submit_review(
        self, *, repo_id: str, number: int, event: str, body: str = ""
    ) -> Review:
        record = self._proposal(repo_id, number)
        state = _REVIEW_EVENTS.get(event.upper(), REVIEW_COMMENT)
        review = Review(
            id=self._next_id("review"),
            state=state,
            body=body,
            author="in-memory",
            submitted_at=None,
        )
        record["reviews"].append(
            {
                "id": review.id,
                "state": state,
                "body": review.body,
                "author": review.author,
                "submitted_at": review.submitted_at,
            }
        )
        return review

    def list_checks(self, *, repo_id: str, number: int) -> list[Check]:
        self._proposal(repo_id, number)
        return []

    def set_branch_protection(
        self,
        *,
        repo_id: str,
        branch: str,
        required_approvals: int | None = None,
        required_checks: list[str] | None = None,
        service_only: bool = False,
    ) -> None:
        repo = self._repo(repo_id)
        kept = repo["protection"].get(
            branch,
            {"required_approvals": 0, "required_checks": [], "service_only": False},
        )
        repo["protection"][branch] = {
            "required_approvals": kept["required_approvals"]
            if required_approvals is None
            else required_approvals,
            "required_checks": list(
                kept["required_checks"] if required_checks is None else required_checks
            ),
            "service_only": service_only or kept["service_only"],
        }

    def merge(
        self,
        *,
        repo_id: str,
        number: int,
        method: str = "merge",
        head_sha: str | None = None,
        target_branch: str | None = None,
        as_user: str | None = None,
    ) -> MergeResult:
        repo = self._repo(repo_id)
        self._require_writer(repo_id, as_user)
        record = self._proposal(repo_id, number)
        if record["state"] != PROPOSAL_OPEN:
            # As a forge does: a merged or closed proposal merges no more.
            raise MergeBlockedError(f"{repo_id}#{number} is {record['state']}")
        check_target(repo_id, number, record["target_branch"], target_branch)
        base, head = self._heads(repo_id, record)
        if head_sha is not None and head_sha != head:
            raise ProposalHeadChangedError(
                f"{repo_id}#{number}: the head is not {head_sha}"
            )
        protection = repo["protection"].get(record["target_branch"])
        if protection is not None:
            if protection["service_only"] and as_user is not None:
                # As Forgejo: only the adapter's own account merges there, also for
                # an administrator of the repository.
                raise AccessDeniedError("User not allowed to merge PR", status=405)
            required = protection["required_approvals"]
            approvals = sum(
                1 for r in record["reviews"] if r["state"] == REVIEW_APPROVED
            )
            if approvals < required:
                raise MergeBlockedError(
                    f"merge blocked: {approvals}/{required} required approvals"
                )
        target = record["target_branch"]
        if head is not None and target in repo["branches"]:
            merged = self._new_commit(
                repo,
                parents=tuple(sha for sha in (base, head) if sha),
                changes={},
                message=f"Merge #{number}",
                author=as_user or "in-memory",
            )
            repo["branches"][target]["commit_sha"] = merged.sha
            repo.setdefault("commits", []).insert(0, {"ref": target, "commit": merged})
            sha = merged.sha
        else:
            sha = self._next_sha()
        record["state"] = PROPOSAL_MERGED
        record["merge_sha"] = sha
        record["base_sha"], record["head_sha"] = base, head
        return MergeResult(merged=True, sha=sha, message="merged")

    def mint_git_token(self, *, user_id: str, external_id: str | None = None) -> str:
        return self.mint_revocable_git_token(
            user_id=user_id, external_id=external_id
        ).token

    def mint_revocable_git_token(
        self, *, user_id: str, external_id: str | None = None
    ) -> GitToken:
        minted = GitToken(
            name=self._next_id(f"abi-{user_id}"), token=self._next_id("git-token")
        )
        self._git_tokens.setdefault(user_id, {})[minted.name] = minted.token
        return minted

    def revoke_git_token(
        self, *, user_id: str, name: str, external_id: str | None = None
    ) -> bool:
        return self._git_tokens.get(user_id, {}).pop(name, None) is not None

    def list_git_tokens(
        self, *, user_id: str, external_id: str | None = None
    ) -> list[str]:
        return self.git_token_names(user_id)

    def git_token_names(self, user_id: str) -> list[str]:
        """The names of the user's tokens that are not revoked (for tests)."""
        return sorted(self._git_tokens.get(user_id, {}))

    def mint_repo_token(
        self, *, repo_id: str, permission: str = "write", ttl_seconds: int = 3600
    ) -> RepoToken:
        self._repo(repo_id)
        token = f"in-memory-{secrets.token_urlsafe(24)}"
        end = datetime.now(UTC) + timedelta(seconds=ttl_seconds)
        expires_at = end.isoformat(timespec="seconds").replace("+00:00", "Z")
        self._repo_tokens[token] = {
            "repo_id": repo_id,
            "permission": permission,
            "expires_at": expires_at,
        }
        return RepoToken(
            token=token,
            username="in-memory",
            expires_at=expires_at,
            permission=permission,
        )

    def revoke_repo_token(self, *, repo_id: str, token: str) -> None:
        self._repo(repo_id)
        record = self._repo_tokens.get(token)
        if record is not None and record["repo_id"] == repo_id:
            del self._repo_tokens[token]

    def repo_token_active(self, *, repo_id: str, token: str) -> bool:
        """Whether ``token`` was minted for ``repo_id`` and is not revoked or
        expired (for tests; not part of the port)."""
        record = self._repo_tokens.get(token)
        if record is None or record["repo_id"] != repo_id:
            return False
        end = datetime.fromisoformat(record["expires_at"])
        return datetime.now(UTC) < end
