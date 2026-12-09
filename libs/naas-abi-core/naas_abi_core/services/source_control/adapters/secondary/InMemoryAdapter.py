from __future__ import annotations

from collections.abc import Sequence

from naas_abi_core.services.source_control.SourceControlPorts import (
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
    Comment,
    Commit,
    ContentEntry,
    Diff,
    FileContent,
    FileWrite,
    ISourceControlAdapter,
    MergeBlockedError,
    MergeResult,
    Proposal,
    ProposalNotFoundError,
    Repo,
    RepoExistsError,
    RepoNotFoundError,
    Review,
    SourceControlError,
    WorkflowRun,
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
    """

    def __init__(self) -> None:
        self._users: dict[str, str] = {}  # username -> user id
        self._owners: dict[str, str] = {}  # username -> external id
        self._forge_users: dict[str, str] = {}  # external id -> username
        self._repos: dict[str, dict] = {}  # repo_id -> record
        # token -> {"user": username, "label": label, "revoked": bool}
        self._tokens: dict[str, dict] = {}
        self._counter = 0

    def _next_id(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}-{self._counter}"

    def _next_sha(self) -> str:
        """A commit id shaped like git's (40 hexadecimal digits)."""
        self._counter += 1
        return f"{self._counter:040x}"

    def _repo(self, repo_id: str) -> dict:
        if repo_id not in self._repos:
            raise RepoNotFoundError(repo_id)
        return self._repos[repo_id]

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
            branches = (
                {"main": {"name": "main", "commit_sha": self._next_sha()}}
                if auto_init
                else {}
            )
            self._repos[repo_id] = {
                "id": self._next_id("repo"),
                "owner": owner,
                "name": name,
                "default_branch": "main" if auto_init else "",
                "branches": branches,
                "proposals": [],
                "protection": {},  # branch -> {required_approvals, required_checks}
                "private": private,
                "empty": not auto_init,
                "files": {"README.md": f"# {name}\n"} if auto_init else {},
            }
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
        files = self._repo(repo_id).get("files", {})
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
        repo.setdefault("files", {})[path] = content
        repo["empty"] = False
        sha = self._next_sha()
        if branch in repo["branches"]:
            repo["branches"][branch]["commit_sha"] = sha
        commits = repo.setdefault("commits", [])
        commit = Commit(
            sha=sha,
            message=message.split("\n", 1)[0],
            author=author_name or "in-memory",
            date=None,
        )
        commits.insert(0, {"ref": branch, "commit": commit})
        return commit

    def upsert_files(
        self,
        *,
        repo_id: str,
        files: Sequence[FileWrite],
        message: str,
        branch: str,
        author_name: str | None = None,
        author_email: str | None = None,
    ) -> Commit:
        writes = [item for item in files if item.path]
        if not writes:
            raise SourceControlError("upsert_files requires at least one path")
        repo = self._repo(repo_id)
        if branch and branch not in repo["branches"]:
            raise BranchNotFoundError(f"{repo_id}@{branch}")
        store = repo.setdefault("files", {})
        for item in writes:
            if item.delete:
                store.pop(item.path, None)
            else:
                store[item.path] = item.content
        repo["empty"] = False
        sha = self._next_sha()
        if branch in repo["branches"]:
            repo["branches"][branch]["commit_sha"] = sha
        commits = repo.setdefault("commits", [])
        commit = Commit(
            sha=sha,
            message=message.split("\n", 1)[0],
            author=author_name or "in-memory",
            date=None,
        )
        commits.insert(0, {"ref": branch, "commit": commit})
        return commit

    def list_commits(
        self, *, repo_id: str, ref: str | None = None, limit: int = 20
    ) -> list[Commit]:
        repo = self._repo(repo_id)
        commits = repo.get("commits", [])
        # A commit id reads from that commit, on the branch it was made on.
        start = next(
            (
                i
                for i, entry in enumerate(commits)
                if isinstance(entry.get("commit"), Commit)
                and entry["commit"].sha == ref
            ),
            None,
        )
        if start is not None:
            ref = commits[start].get("ref")
            commits = commits[start:]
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
        self._repo(repo_id).setdefault("collaborators", {}).pop(username, None)

    def list_user_repos(self, *, username: str) -> list[str]:
        return [
            repo_id
            for repo_id, record in self._repos.items()
            if username in record.get("collaborators", {})
        ]

    def sweep_git_tokens(self) -> int:
        return 0  # its tokens have no life to outlive

    def _as(self, repo_id: str, actor: str | None) -> None:
        """As the forge does for a user (``Sudo``): a private repository is
        not found for one who is no collaborator of it."""
        record = self._repo(repo_id)
        if actor is None or not record.get("private", True):
            return
        if actor != record["owner"] and actor not in record.get("collaborators", {}):
            raise RepoNotFoundError(repo_id)

    def collaborators(self, repo_id: str) -> dict[str, str]:
        """Who may reach ``repo_id`` with a token of theirs (tests)."""
        return dict(self._repo(repo_id).get("collaborators", {}))

    def token_reaches(self, token: str, repo_id: str) -> bool:
        """Whether a git request with ``token`` reaches ``repo_id``: the token
        is live and its user a collaborator (what a forge answers, tests)."""
        record = self._tokens.get(token)
        return (
            record is not None
            and not record["revoked"]
            and record["user"] in self.collaborators(repo_id)
        )

    @staticmethod
    def _to_repo(record: dict) -> Repo:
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

    def get_branch(self, *, repo_id: str, name: str) -> Branch:
        repo = self._repo(repo_id)
        if name not in repo["branches"]:
            raise BranchNotFoundError(f"{repo_id}@{name}")
        sha = repo["branches"][name]["commit_sha"]
        return Branch(name=name, commit_sha=sha, protected=name in repo["protection"])

    def create_branch(self, *, repo_id: str, name: str, from_ref: str) -> Branch:
        repo = self._repo(repo_id)
        if name in repo["branches"]:
            raise BranchNameConflictError(f"branch '{name}' already exists")
        sha = self._next_sha()
        repo["branches"][name] = {"name": name, "commit_sha": sha}
        return Branch(name=name, commit_sha=sha, protected=name in repo["protection"])

    def delete_branch(self, *, repo_id: str, name: str) -> None:
        repo = self._repo(repo_id)
        if name not in repo["branches"]:
            raise BranchNotFoundError(f"{repo_id}@{name}")
        del repo["branches"][name]

    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff:
        self._repo(repo_id)
        return Diff(files=())

    def create_proposal(
        self,
        *,
        repo_id: str,
        title: str,
        body: str,
        source_branch: str,
        target_branch: str,
        reviewers: list[str] | None = None,
        actor: str | None = None,
    ) -> Proposal:
        self._as(repo_id, actor)
        repo = self._repo(repo_id)
        number = len(repo["proposals"]) + 1
        record = {
            "id": self._next_id("pr"),
            "number": number,
            "title": title,
            "body": body,
            "state": PROPOSAL_OPEN,
            "source_branch": source_branch,
            "target_branch": target_branch,
            "author": actor or "in-memory",
            "comments": [],
            "reviews": [],
            "merge_sha": None,
        }
        repo["proposals"].append(record)
        return self._to_proposal(repo_id, record)

    def _to_proposal(self, repo_id: str, record: dict) -> Proposal:
        approvals = sum(
            1 for r in record["reviews"] if r["state"] == REVIEW_APPROVED
        )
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

    def get_proposal_diff(self, *, repo_id: str, number: int) -> Diff:
        self._proposal(repo_id, number)
        return Diff(files=())

    def list_proposal_commits(self, *, repo_id: str, number: int) -> list[Commit]:
        self._proposal(repo_id, number)
        return []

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
        actor: str | None = None,
    ) -> Comment:
        self._as(repo_id, actor)
        record = self._proposal(repo_id, number)
        comment = Comment(
            id=self._next_id("comment"),
            path=path,
            line=line,
            body=body,
            author=actor or "in-memory",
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
        self,
        *,
        repo_id: str,
        number: int,
        event: str,
        body: str = "",
        actor: str | None = None,
    ) -> Review:
        self._as(repo_id, actor)
        record = self._proposal(repo_id, number)
        state = _REVIEW_EVENTS.get(event.upper(), REVIEW_COMMENT)
        review = Review(
            id=self._next_id("review"),
            state=state,
            body=body,
            author=actor or "in-memory",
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
        required_approvals: int,
        required_checks: list[str],
    ) -> None:
        repo = self._repo(repo_id)
        repo["protection"][branch] = {
            "required_approvals": required_approvals,
            "required_checks": list(required_checks),
        }

    def required_approvals(self, *, repo_id: str, branch: str) -> int:
        protection = self._repo(repo_id)["protection"].get(branch)
        return int(protection["required_approvals"]) if protection else 0

    def merge(
        self,
        *,
        repo_id: str,
        number: int,
        method: str = "merge",
        actor: str | None = None,
    ) -> MergeResult:
        self._as(repo_id, actor)
        repo = self._repo(repo_id)
        record = self._proposal(repo_id, number)
        protection = repo["protection"].get(record["target_branch"])
        if protection is not None:
            required = protection["required_approvals"]
            approvals = sum(
                1 for r in record["reviews"] if r["state"] == REVIEW_APPROVED
            )
            if approvals < required:
                raise MergeBlockedError(
                    f"merge blocked: {approvals}/{required} required approvals"
                )
        sha = self._next_sha()
        record["state"] = PROPOSAL_MERGED
        record["merge_sha"] = sha
        return MergeResult(merged=True, sha=sha, message="merged")

    def mint_git_token(
        self, *, user_id: str, external_id: str | None = None, label: str = ""
    ) -> str:
        token = self._next_id("git-token")
        self._tokens[token] = {"user": user_id, "label": label, "revoked": False}
        return token

    def revoke_git_tokens(self, *, user_id: str, label: str | None = None) -> int:
        revoked = 0
        for record in self._tokens.values():
            if (
                record["user"] == user_id
                and not record["revoked"]
                and (label is None or record["label"] == label)
            ):
                record["revoked"] = True
                revoked += 1
        return revoked
