from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import NoReturn

from naas_abi_core.services.source_control.names import (
    commit_ok,
    path_segments,
    ref_ok,
    segment_ok,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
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
    MergeResult,
    Proposal,
    Repo,
    RepoExistsError,
    RepoNotFoundError,
    RepoToken,
    Review,
    SourceControlError,
    ValidationError,
    WorkflowRun,
)

# Every git call runs with the repository's hooks and fsmonitor turned off:
# what a repository's files or config say never runs as the engine.
_SAFE_GIT = (
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.fsmonitor=false",
)

# ``git diff --name-status`` letters, as Forgejo's compare names them.
_DIFF_STATUS = {
    "A": "added",
    "C": "copied",
    "D": "removed",
    "M": "modified",
    "R": "renamed",
    "T": "modified",
}


def _count(value: str) -> int:
    """A ``--numstat`` count; ``-`` for a binary file."""
    return int(value) if value.isdigit() else 0


def _git_env(
    author_name: str | None = None, author_email: str | None = None
) -> dict[str, str]:
    env = os.environ.copy()
    if author_name:
        env["GIT_AUTHOR_NAME"] = author_name
        env["GIT_COMMITTER_NAME"] = author_name
    if author_email:
        env["GIT_AUTHOR_EMAIL"] = author_email
        env["GIT_COMMITTER_EMAIL"] = author_email
    return env


class LocalGitAdapter(ISourceControlAdapter):
    """Disk-backed git repos for local development (no Forgejo).

    Repositories live at ``{repos_root}/{owner}/{name}/`` as normal (non-bare)
    git checkouts. ``clone_url`` uses the ``file://`` scheme.
    """

    def __init__(self, *, repos_root: str) -> None:
        self._root = Path(repos_root).expanduser().resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._users: dict[str, str] = {}

    def _repo_path(self, repo_id: str) -> Path:
        owner, _, name = repo_id.partition("/")
        if not segment_ok(owner) or not segment_ok(name):
            raise RepoNotFoundError(repo_id)
        return self._root / owner / name

    @staticmethod
    def _ref(ref: str) -> str:
        """A ref as git reads it: never an option, a range or an expression.

        A leading ``-`` is refused here, so a ref is never read as an option
        even where git cannot take ``--end-of-options`` (``checkout``)."""
        if not ref_ok(ref):
            raise ValidationError(f"Invalid ref: {ref!r}")
        return ref

    @staticmethod
    def _rel(path: str) -> str:
        """A file path relative to the repository root, inside its tree."""
        segments = path_segments(path)
        if not segments:
            raise ValidationError(f"Invalid path: {path!r}")
        return "/".join(segments)

    def _target(self, repo_path: Path, path: str) -> tuple[str, Path]:
        """Where a write of ``path`` lands: inside the repository, never in
        ``.git``, and through no symbolic link."""
        rel = self._rel(path)
        root = repo_path.resolve()
        current = root
        for part in rel.split("/"):
            current = current / part
            if current.is_symlink():
                raise ValidationError(f"Invalid path: {path!r}")
        target = (root / rel).resolve()
        try:
            inside = target.relative_to(root)
        except ValueError:
            raise ValidationError(f"Invalid path: {path!r}") from None
        if not inside.parts or inside.parts[0].lower() == ".git":
            raise ValidationError(f"Invalid path: {path!r}")
        return rel, target

    def _run(
        self,
        *args: str,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        data: bytes | None = None,
    ) -> str:
        """Run git; ``data`` is its standard input (bytes, e.g. a blob)."""
        result = subprocess.run(
            ["git", *_SAFE_GIT, *args],
            cwd=cwd,
            capture_output=True,
            text=data is None,
            input=data,
            env=env or os.environ.copy(),
            check=False,
        )
        stdout, stderr = result.stdout, result.stderr
        if data is not None:
            stdout = stdout.decode("utf-8", "replace")
            stderr = stderr.decode("utf-8", "replace")
        if result.returncode != 0:
            message = (stderr or stdout or "git command failed").strip()
            raise SourceControlError(message)
        return stdout.strip()

    def _repo_exists(self, repo_id: str) -> bool:
        path = self._repo_path(repo_id)
        return (path / ".git").is_dir()

    def _resolve_ref(self, repo_id: str, ref: str | None) -> str:
        path = self._repo_path(repo_id)
        if not self._repo_exists(repo_id):
            raise RepoNotFoundError(repo_id)
        if ref:
            return self._ref(ref)
        return self._default_branch(path)

    def _default_branch(self, path: Path) -> str:
        """``main``, which every repository starts on (``init -b main``), else
        the checked-out branch. Not simply the checkout's HEAD: each write checks
        its branch out, so HEAD is the branch written last."""
        if self._run(
            "for-each-ref", "--format=%(refname)", "refs/heads/main", cwd=path
        ):
            return "main"
        return self._run("rev-parse", "--abbrev-ref", "HEAD", cwd=path)

    def _to_repo(self, repo_id: str) -> Repo:
        path = self._repo_path(repo_id)
        if not self._repo_exists(repo_id):
            raise RepoNotFoundError(repo_id)
        owner, _, name = repo_id.partition("/")
        default_branch = "main"
        try:
            default_branch = self._default_branch(path)
        except SourceControlError:
            default_branch = "main"
        return Repo(
            id=repo_id,
            name=name,
            owner=owner,
            default_branch=default_branch,
            clone_url=path.as_uri(),
            html_url=path.as_uri(),
            private=True,
            empty=not any(path.iterdir()),
        )

    def _checkout(self, repo_path: Path, branch: str, env: dict[str, str]) -> None:
        # No ``--end-of-options``: git 2.43 then counts ``--`` as a second ref
        # ("only one reference expected, 2 given"). ``_ref`` refuses a leading
        # ``-``, so the branch is never read as an option.
        # ``-f``: the index and the tree are the branch's commit, even when the
        # branch moved without the checkout (a conditional write swaps the ref
        # without touching the tree); a plain checkout of the current branch
        # would keep the old index, and the next commit would undo that write.
        self._run("checkout", "-f", self._ref(branch), "--", cwd=repo_path, env=env)

    @contextmanager
    def _on_branch(
        self, repo_path: Path, branch: str, env: dict[str, str]
    ) -> Iterator[None]:
        """Check ``branch`` out for a write, then put HEAD back where it was,
        also when the write fails: HEAD is the repository's default branch
        (``Repo.default_branch``, a read with no ref), and a branch checked
        out cannot be deleted. A failed write leaves nothing in the working
        tree: it holds only what the adapter commits."""
        try:
            previous = self._run(
                "symbolic-ref", "--quiet", "--short", "HEAD", cwd=repo_path
            )
        except SourceControlError:
            previous = ""  # a detached HEAD stays where the write leaves it
        self._checkout(repo_path, branch, env)
        failed = True
        try:
            yield
            failed = False
        finally:
            if failed:
                # Drop what the failed write left, so the checkout back works
                # and the next write starts clean; the write's own error is
                # the one the caller gets.
                with suppress(SourceControlError):
                    self._run(
                        "reset", "--quiet", "--hard", "HEAD", cwd=repo_path, env=env
                    )
                    self._run(
                        "clean", "-d", "--force", "--quiet", cwd=repo_path, env=env
                    )
            if previous and previous != branch:
                if failed:
                    with suppress(SourceControlError):
                        self._checkout(repo_path, previous, env)
                else:
                    self._checkout(repo_path, previous, env)

    def _unsupported(self, feature: str) -> NoReturn:
        raise NotImplementedError(
            f"{feature} is not supported by the local_git adapter"
        )

    def ensure_user(
        self,
        *,
        external_id: str,
        email: str,
        username: str,
        vouched_email: bool = False,
    ) -> str:
        del email, vouched_email
        bound = self._users.get(username)
        if bound is not None and external_id and bound != external_id:
            raise AccessDeniedError(
                f"Forge user {username} belongs to another principal"
            )
        if bound is None or external_id:
            self._users[username] = external_id or username
        return self._users[username]

    def find_user(self, *, external_id: str) -> str | None:
        found = [name for name, owner in self._users.items() if owner == external_id]
        return found[-1] if found else None

    def ensure_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        del private
        repo_id = f"{owner}/{name}"
        path = self._repo_path(repo_id)
        if not self._repo_exists(repo_id):
            path.mkdir(parents=True, exist_ok=True)
            self._run("init", "-b", "main", cwd=path)
            if auto_init:
                readme = path / "README.md"
                readme.write_text(f"# {name}\n", encoding="utf-8")
                env = _git_env("abi", "abi@local")
                self._run("add", "README.md", cwd=path, env=env)
                self._run("commit", "-m", "Initial commit", cwd=path, env=env)
        return self._to_repo(repo_id)

    def create_repo(
        self, *, owner: str, name: str, private: bool = True, auto_init: bool = True
    ) -> Repo:
        repo_id = f"{owner}/{name}"
        if self._repo_exists(repo_id) or any(
            f"{repo.owner}/{repo.name}".lower() == repo_id.lower()
            for repo in self.list_repos()
        ):
            raise RepoExistsError(f"Repository {repo_id} exists")
        return self.ensure_repo(
            owner=owner, name=name, private=private, auto_init=auto_init
        )

    def list_repos(self) -> list[Repo]:
        repos: list[Repo] = []
        if not self._root.is_dir():
            return repos
        for owner_dir in sorted(self._root.iterdir()):
            if not owner_dir.is_dir():
                continue
            for repo_dir in sorted(owner_dir.iterdir()):
                if not repo_dir.is_dir():
                    continue
                repo_id = f"{owner_dir.name}/{repo_dir.name}"
                if self._repo_exists(repo_id):
                    repos.append(self._to_repo(repo_id))
        return repos

    def delete_repo(self, *, repo_id: str) -> None:
        if not self._repo_exists(repo_id):
            raise RepoNotFoundError(repo_id)
        path = self._repo_path(repo_id)
        shutil.rmtree(path)
        owner_dir = path.parent
        if owner_dir != self._root and not any(owner_dir.iterdir()):
            owner_dir.rmdir()

    def add_collaborator(
        self, *, repo_id: str, username: str, permission: str = "write"
    ) -> None:
        del repo_id, username, permission

    # Every local repository is open to every local user: there is no list of
    # collaborators, and no token to revoke.
    _NO_ACCOUNTS = (
        "the local_git adapter has no forge accounts: its repositories are "
        "file:// clones, open to each user of this host"
    )

    def remove_collaborator(self, *, repo_id: str, username: str) -> None:
        del repo_id, username
        raise NotImplementedError(
            f"remove_collaborator is not supported: {self._NO_ACCOUNTS}"
        )

    def list_collaborators(self, *, repo_id: str) -> list[Collaborator]:
        del repo_id
        raise NotImplementedError(
            f"list_collaborators is not supported: {self._NO_ACCOUNTS}"
        )

    def list_forge_users(self) -> list[ForgeUser]:
        raise NotImplementedError(
            f"list_forge_users is not supported: {self._NO_ACCOUNTS}"
        )

    def list_contents(
        self, *, repo_id: str, path: str = "", ref: str | None = None
    ) -> list[ContentEntry]:
        repo_path = self._repo_path(repo_id)
        if not self._repo_exists(repo_id):
            raise RepoNotFoundError(repo_id)
        ref_name = self._resolve_ref(repo_id, ref)
        tree_path = path.strip("/")
        # A directory needs the trailing slash: git ls-tree reads a bare
        # directory name as the tree entry itself, so the caller gets the
        # folder back as its own only child instead of what is inside it. The
        # repo root is the exception, where "." is the way to say the top tree.
        if tree_path:
            tree_path = self._rel(tree_path)
        spec = f"{tree_path}/" if tree_path else "."
        # No ``--``: after ``--end-of-options`` ls-tree reads every argument
        # past the tree as a path, ``--`` included.
        output = self._run(
            "ls-tree", "-l", "--end-of-options", ref_name, spec, cwd=repo_path
        )
        entries: list[ContentEntry] = []
        for line in output.splitlines():
            if not line.strip():
                continue
            meta, entry_path = line.split("\t", 1)
            parts = meta.split()
            if len(parts) < 4:
                continue
            mode = parts[0]
            size = int(parts[3]) if parts[3].isdigit() else 0
            entry_type = {"040000": "dir", "160000": "submodule"}.get(mode, "file")
            name = entry_path.rsplit("/", 1)[-1]
            entries.append(
                ContentEntry(name=name, path=entry_path, type=entry_type, size=size)
            )
        return sorted(entries, key=lambda entry: entry.name.lower())

    def get_file(
        self, *, repo_id: str, path: str, ref: str | None = None
    ) -> FileContent:
        repo_path = self._repo_path(repo_id)
        if not self._repo_exists(repo_id):
            raise RepoNotFoundError(repo_id)
        ref_name = self._resolve_ref(repo_id, ref)
        spec = f"{ref_name}:{self._rel(path)}"
        try:
            raw = subprocess.check_output(
                ["git", *_SAFE_GIT, "show", "--end-of-options", spec],
                cwd=repo_path,
                stderr=subprocess.STDOUT,
            )
        except subprocess.CalledProcessError as exc:
            raise RepoNotFoundError(f"{repo_id}:{path}") from exc
        try:
            text = raw.decode("utf-8")
            is_binary = False
        except UnicodeDecodeError:
            text = None
            is_binary = True
        name = path.rsplit("/", 1)[-1]
        return FileContent(
            path=path,
            name=name,
            size=len(raw),
            text=text,
            is_binary=is_binary,
            data=raw,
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
        repo_path = self._repo_path(repo_id)
        if not self._repo_exists(repo_id):
            raise RepoNotFoundError(repo_id)
        env = _git_env(author_name or "abi", author_email or "abi@local")
        self._rel(path)  # refused before the working tree changes
        with self._on_branch(repo_path, branch, env):
            # Checked again on the branch's own tree, whose links may differ.
            rel, target = self._target(repo_path, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                target.write_bytes(content)
            else:
                target.write_text(content, encoding="utf-8")
            self._run("add", "--", rel, cwd=repo_path, env=env)
            self._run("commit", "-m", message, cwd=repo_path, env=env)
            sha = self._run("rev-parse", "HEAD", cwd=repo_path, env=env)
        return Commit(sha=sha, message=message, author=author_name or "abi")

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
        writes = [item for item in files if item.path]
        if not writes:
            raise SourceControlError("upsert_files requires at least one path")
        repo_path = self._repo_path(repo_id)
        if not self._repo_exists(repo_id):
            raise RepoNotFoundError(repo_id)
        env = _git_env(author_name or "abi", author_email or "abi@local")
        for item in writes:
            self._rel(item.path)  # refused before the working tree changes
        if expected_head is not None:
            sha = self._commit_on(
                repo_path, branch, writes, message=message, env=env, head=expected_head
            )
            return Commit(sha=sha, message=message, author=author_name or "abi")
        with self._on_branch(repo_path, branch, env):
            added: list[str] = []
            removed: list[str] = []
            for item in writes:
                rel, target = self._target(repo_path, item.path)
                if item.delete:
                    if target.is_file():
                        removed.append(rel)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                if isinstance(item.content, bytes):
                    target.write_bytes(item.content)
                else:
                    target.write_text(item.content, encoding="utf-8")
                added.append(rel)
            if removed:
                self._run("rm", "-q", "--", *removed, cwd=repo_path, env=env)
            if added:
                self._run("add", "--", *added, cwd=repo_path, env=env)
            self._run("commit", "-m", message, cwd=repo_path, env=env)
            sha = self._run("rev-parse", "HEAD", cwd=repo_path, env=env)
        return Commit(sha=sha, message=message, author=author_name or "abi")

    def _branch_head(self, repo_path: Path, ref: str) -> str | None:
        try:
            return self._run("rev-parse", "--verify", "--quiet", ref, cwd=repo_path)
        except SourceControlError:
            return None

    def _commit_on(
        self,
        repo_path: Path,
        branch: str,
        writes: Sequence[FileWrite],
        *,
        message: str,
        env: dict[str, str],
        head: str,
    ) -> str:
        """One commit of ``writes`` on ``branch``, only if it is still at ``head``.

        Built in an index of its own from ``head``'s tree, never in the checkout,
        then the ref is swapped with ``git update-ref <ref> <new> <head>``, which
        compares and writes under git's ref lock: of two writers on one head, in
        any processes, one lands and the other gets ``HeadMovedError``."""
        ref = f"refs/heads/{self._ref(branch)}"
        current = self._branch_head(repo_path, ref)
        if current is None:
            raise BranchNotFoundError(branch)
        if current != head:
            raise HeadMovedError(f"{branch} is at {current}, not {head}", head=current)
        with tempfile.TemporaryDirectory(prefix="abi-index-") as scratch:
            index = {
                **env,
                "GIT_INDEX_FILE": str(Path(scratch) / "index"),
                "GIT_LITERAL_PATHSPECS": "1",
            }
            self._run("read-tree", head, cwd=repo_path, env=index)
            for item in writes:
                rel = self._rel(item.path)
                if item.delete:
                    self._run(
                        "update-index",
                        "--force-remove",
                        "--",
                        rel,
                        cwd=repo_path,
                        env=index,
                    )
                    continue
                staged = self._run(
                    "ls-files", "-s", "--", rel, cwd=repo_path, env=index
                )
                mode = staged.split(" ", 1)[0] if staged else "100644"
                if mode not in ("100644", "100755"):  # a link or a submodule
                    raise ValidationError(f"Invalid path: {item.path!r}")
                content = item.content
                raw = content if isinstance(content, bytes) else content.encode("utf-8")
                blob = self._run(
                    "hash-object",
                    "-w",
                    "--no-filters",
                    "--stdin",
                    cwd=repo_path,
                    env=index,
                    data=raw,
                )
                try:
                    self._run(
                        "update-index",
                        "--add",
                        "--cacheinfo",
                        f"{mode},{blob},{rel}",
                        cwd=repo_path,
                        env=index,
                    )
                except SourceControlError:
                    # Under a file, or over a directory, of the tree.
                    raise ValidationError(f"Invalid path: {item.path!r}") from None
            tree = self._run("write-tree", cwd=repo_path, env=index)
        sha = self._run(
            "commit-tree", tree, "-p", head, "-m", message, cwd=repo_path, env=env
        )
        try:
            self._run(
                "update-ref", "-m", message, ref, sha, head, cwd=repo_path, env=env
            )
        except SourceControlError:
            current = self._branch_head(repo_path, ref)
            raise HeadMovedError(
                f"{branch} moved on from {head} (now {current})", head=current
            ) from None
        return sha

    def list_commits(
        self, *, repo_id: str, ref: str | None = None, limit: int = 20
    ) -> list[Commit]:
        repo_path = self._repo_path(repo_id)
        if not self._repo_exists(repo_id):
            raise RepoNotFoundError(repo_id)
        ref_name = self._resolve_ref(repo_id, ref)
        output = self._run(
            "log",
            f"-n{int(limit)}",
            "--pretty=format:%H%x09%s%x09%an%x09%ai",
            "--end-of-options",
            ref_name,
            # Slides branches (slides/<ws>/<slug>) shadow a real deck directory
            # of the same name; without this git treats the ref as ambiguous.
            "--",
            cwd=repo_path,
        )
        commits: list[Commit] = []
        for line in output.splitlines():
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            sha, message = parts[0], parts[1]
            author = parts[2] if len(parts) > 2 else ""
            date = parts[3] if len(parts) > 3 else None
            commits.append(
                Commit(sha=sha, message=message, author=author, date=date or None)
            )
        return commits

    def list_branches(self, *, repo_id: str) -> list[Branch]:
        repo_path = self._repo_path(repo_id)
        if not self._repo_exists(repo_id):
            raise RepoNotFoundError(repo_id)
        output = self._run(
            "for-each-ref",
            "--format=%(refname:short)\t%(objectname)",
            "refs/heads/",
            cwd=repo_path,
        )
        branches: list[Branch] = []
        for line in output.splitlines():
            if not line.strip():
                continue
            name, sha = line.split("\t", 1)
            branches.append(Branch(name=name, commit_sha=sha))
        return branches

    def create_branch(self, *, repo_id: str, name: str, from_ref: str) -> Branch:
        repo_path = self._repo_path(repo_id)
        if not self._repo_exists(repo_id):
            raise RepoNotFoundError(repo_id)
        name, from_ref = self._ref(name), self._ref(from_ref)
        existing = {branch.name for branch in self.list_branches(repo_id=repo_id)}
        if name in existing:
            raise BranchNameConflictError(name)
        self._run("branch", "--end-of-options", name, from_ref, cwd=repo_path)
        sha = self._run("rev-parse", "--verify", f"refs/heads/{name}", cwd=repo_path)
        return Branch(name=name, commit_sha=sha)

    def delete_branch(self, *, repo_id: str, name: str) -> None:
        repo_path = self._repo_path(repo_id)
        if not self._repo_exists(repo_id):
            raise RepoNotFoundError(repo_id)
        existing = {branch.name for branch in self.list_branches(repo_id=repo_id)}
        if name not in existing:
            raise BranchNotFoundError(name)
        self._run("branch", "-D", "--end-of-options", self._ref(name), cwd=repo_path)

    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff:
        """The files changed from ``base`` to ``head``, as Forgejo's compare
        (``base...head``: from their merge base), renames detected."""
        if not commit_ok(base) or not commit_ok(head):
            raise ValidationError("base and head are commit ids")
        repo_path = self._repo_path(repo_id)
        if not self._repo_exists(repo_id):
            raise RepoNotFoundError(repo_id)
        for commit in (base, head):
            try:
                self._run(
                    "rev-parse",
                    "--quiet",
                    "--verify",
                    "--end-of-options",
                    f"{commit}^{{commit}}",
                    cwd=repo_path,
                )
            except SourceControlError:
                raise ValidationError(
                    f"Unknown commit in {repo_id}: {commit}"
                ) from None
        span = f"{base}...{head}"
        options = ("diff", "-M", "--end-of-options", span)

        def fields(flag: str) -> list[str]:
            output = self._run(
                *options[:2], flag, "-z", *options[2:], "--", cwd=repo_path
            )
            return output.split("\0") if output else []

        counts: dict[str, tuple[int, int]] = {}
        numstat = fields("--numstat")
        i = 0
        while i < len(numstat):
            if not numstat[i]:
                i += 1
                continue
            added, deleted, path = numstat[i].split("\t", 2)
            if not path:  # a rename: the old path, then the new one
                path = numstat[i + 2]
                i += 2
            counts[path] = (_count(added), _count(deleted))
            i += 1
        files: list[DiffFile] = []
        status = fields("--name-status")
        i = 0
        while i < len(status):
            code = status[i]
            if not code:
                i += 1
                continue
            old_path = None
            if code[0] in "RC":
                old_path, path = status[i + 1], status[i + 2]
                i += 3
            else:
                path = status[i + 1]
                i += 2
            pathspec = (old_path, path) if old_path else (path,)
            patch = self._run(*options, "--", *pathspec, cwd=repo_path)
            additions, deletions = counts.get(path, (0, 0))
            files.append(
                DiffFile(
                    path=path,
                    status=_DIFF_STATUS.get(code[0], "modified"),
                    additions=additions,
                    deletions=deletions,
                    patch=patch or None,
                    old_path=old_path,
                )
            )
        return Diff(files=tuple(files))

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
        del repo_id, title, body, source_branch, target_branch, reviewers, as_user
        self._unsupported("create_proposal")

    def list_proposals(self, *, repo_id: str, state: str = "open") -> list[Proposal]:
        del repo_id, state
        self._unsupported("list_proposals")

    def get_proposal(self, *, repo_id: str, number: int) -> Proposal:
        del repo_id, number
        self._unsupported("get_proposal")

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
        del repo_id, number, state, target_branch, title, body
        self._unsupported("update_proposal")

    def get_proposal_diff(self, *, repo_id: str, number: int) -> Diff:
        del repo_id, number
        self._unsupported("get_proposal_diff")

    def list_proposal_commits(self, *, repo_id: str, number: int) -> list[Commit]:
        del repo_id, number
        self._unsupported("list_proposal_commits")

    def list_comments(self, *, repo_id: str, number: int) -> list[Comment]:
        del repo_id, number
        self._unsupported("list_comments")

    def list_reviews(self, *, repo_id: str, number: int) -> list[Review]:
        del repo_id, number
        self._unsupported("list_reviews")

    def add_comment(
        self,
        *,
        repo_id: str,
        number: int,
        body: str,
        path: str | None = None,
        line: int | None = None,
    ) -> Comment:
        del repo_id, number, body, path, line
        self._unsupported("add_comment")

    def submit_review(
        self, *, repo_id: str, number: int, event: str, body: str = ""
    ) -> Review:
        del repo_id, number, event, body
        self._unsupported("submit_review")

    def list_checks(self, *, repo_id: str, number: int) -> list[Check]:
        del repo_id, number
        self._unsupported("list_checks")

    def set_branch_protection(
        self,
        *,
        repo_id: str,
        branch: str,
        required_approvals: int | None = None,
        required_checks: list[str] | None = None,
        service_only: bool = False,
    ) -> None:
        del repo_id, branch, required_approvals, required_checks, service_only
        self._unsupported("set_branch_protection")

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
        del repo_id, number, method, head_sha, target_branch, as_user
        self._unsupported("merge")

    def list_workflow_runs(self, *, repo_id: str, limit: int = 20) -> list[WorkflowRun]:
        del repo_id, limit
        self._unsupported("list_workflow_runs")

    def mint_git_token(self, *, user_id: str, external_id: str | None = None) -> str:
        del user_id, external_id
        return "local"

    def mint_revocable_git_token(
        self, *, user_id: str, external_id: str | None = None
    ) -> GitToken:
        # Local repositories need no token: one fixed name, nothing to revoke.
        del user_id, external_id
        return GitToken(name="local", token="local")

    def revoke_git_token(
        self, *, user_id: str, name: str, external_id: str | None = None
    ) -> bool:
        del user_id, name, external_id
        return False  # it mints no token

    def list_git_tokens(
        self, *, user_id: str, external_id: str | None = None
    ) -> list[str]:
        del user_id, external_id
        return []  # it mints no token

    def mint_repo_token(
        self, *, repo_id: str, permission: str = "write", ttl_seconds: int = 3600
    ) -> RepoToken:
        del repo_id, permission, ttl_seconds
        raise NotImplementedError(
            "mint_repo_token is not supported by the local_git adapter: its "
            "repositories are file:// clones, which need no token"
        )

    def revoke_repo_token(self, *, repo_id: str, token: str) -> None:
        del repo_id, token
        raise NotImplementedError(
            "revoke_repo_token is not supported by the local_git adapter: it "
            "mints no repository token"
        )
