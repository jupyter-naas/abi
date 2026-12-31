"""Git-backed projects on the source control service (Forgejo, local git).

One branch per project, its files under ``key.root``, its settings at
``key.meta_path``. Nexus works in the repository as itself (``api``), after its
routes authorized the user for the project: users get no repository-wide grant.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import (
    K,
    ProjectAuthor,
    ProjectChange,
    ProjectCommit,
    ProjectConflictError,
    ProjectEntry,
    ProjectError,
    ProjectExistsError,
    ProjectFilesPort,
    ProjectNotFoundError,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.source_control.SourceControlPorts import (
    BranchNameConflictError,
    FileWrite,
    HeadMovedError,
    RepoNotFoundError,
    SourceControlError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)


class AsNexus:
    """The source control service, called as ``api`` for no user."""

    def __init__(self, source_control: SourceControlService) -> None:
        self._source_control = source_control

    def __getattr__(self, name: str) -> Any:
        target = getattr(self._source_control, name)
        if not callable(target):
            return target

        def call(*args: Any, **kwargs: Any) -> Any:
            with as_service_account("api"):
                return target(*args, **kwargs)

        return call


def _bytes(content: Any) -> bytes:
    data = content.data
    if data is None:
        data = (content.text or "").encode("utf-8")
    return bytes(data)


class GitProjectRepository(ProjectFilesPort[K]):
    """Projects of one repository whose branches start with ``branch_prefix``
    (of a workspace: ``branch_prefix(workspace_id)``)."""

    noun = "Project"
    exists_error: type[ProjectError] = ProjectExistsError
    not_found_error: type[ProjectError] = ProjectNotFoundError

    def __init__(
        self,
        source_control: SourceControlService,
        repo_id: str,
        *,
        branch_prefix: Callable[[str], str],
    ) -> None:
        self.sc = AsNexus(source_control)
        self.repo_id = repo_id
        self._branch_prefix = branch_prefix

    # -- the repository -------------------------------------------------------------

    def _branches(self) -> list[Any]:
        """The repository's branches; none while the repository does not exist."""
        try:
            return list(self.sc.list_branches(repo_id=self.repo_id))
        except RepoNotFoundError:
            return []

    def list_projects(self, workspace_id: str) -> list[tuple[str, str]]:
        prefix = self._branch_prefix(workspace_id)
        out: list[tuple[str, str]] = []
        for branch in self._branches():
            if not branch.name.startswith(prefix):
                continue
            slug = branch.name[len(prefix) :]
            if slug and "/" not in slug:
                out.append((slug, branch.commit_sha))
        return out

    def default_branch(self) -> str:
        existing = [b.name for b in self.sc.list_branches(repo_id=self.repo_id)]
        default = "main"
        try:
            for repo in self.sc.list_repos():
                if f"{repo.owner}/{repo.name}" == self.repo_id and repo.default_branch:
                    default = repo.default_branch
                    break
        except SourceControlError:
            pass
        if default not in existing and existing:
            default = existing[0]
        return default

    def create(self, key: K) -> None:
        if any(b.name == key.branch for b in self.sc.list_branches(repo_id=self.repo_id)):
            raise self.exists_error(f"{self.noun} {key.slug} already exists.")
        try:
            self.sc.create_branch(
                repo_id=self.repo_id, name=key.branch, from_ref=self.default_branch()
            )
        except BranchNameConflictError as exc:
            raise self.exists_error(f"{self.noun} {key.slug} already exists.") from exc

    def read_meta(self, key: K) -> dict[str, Any] | None:
        try:
            content = self.sc.get_file(repo_id=self.repo_id, path=key.meta_path, ref=key.branch)
        except RepoNotFoundError:
            return None
        try:
            data = json.loads(content.text or "")
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None

    def head(self, key: K) -> str | None:
        return self._head(key.branch)

    def _head(self, branch: str) -> str | None:
        for found in self._branches():
            if found.name == branch:
                return found.commit_sha
        return None

    def read_files(self, key: K) -> dict[str, bytes]:
        if self.head(key) is None:
            raise self.not_found_error(key.slug)
        return self._read_tree(key.root, key.branch, missing=key.slug)

    def _read_tree(self, root: str, ref: str, *, missing: str | None) -> dict[str, bytes]:
        """Every file under ``root`` on ``ref`` (no submodule), by path relative to ``root``;
        ``missing`` names the project when a missing root is an error."""
        files: dict[str, bytes] = {}
        prefix = f"{root}/"
        pending = [root]
        seen: set[str] = set()
        while pending:
            directory = pending.pop()
            if directory in seen:
                continue
            seen.add(directory)
            try:
                entries = self.sc.list_contents(repo_id=self.repo_id, path=directory, ref=ref)
            except RepoNotFoundError as exc:
                if directory == root and missing is not None:
                    raise self.not_found_error(missing) from exc
                continue
            for entry in entries:
                # Only the project directory: a listing never escapes the root.
                if not entry.path.startswith(prefix) or entry.path[len(prefix) :] in files:
                    continue
                if entry.type == "dir":
                    pending.append(entry.path)
                    continue
                if entry.type == "submodule":  # no file: its content is another repository's
                    continue
                content = self.sc.get_file(repo_id=self.repo_id, path=entry.path, ref=ref)
                files[entry.path[len(prefix) :]] = _bytes(content)
        return files

    def commit(
        self,
        key: K,
        *,
        writes: dict[str, bytes],
        deletes: list[str],
        meta: dict[str, Any] | None,
        message: str,
        author: ProjectAuthor,
        base: str | None = None,
    ) -> str:
        changes = [FileWrite(path=f"{key.root}/{p}", content=d) for p, d in writes.items()]
        changes += [FileWrite(path=f"{key.root}/{p}", content="", delete=True) for p in deletes]
        if meta is not None:
            changes.append(
                FileWrite(
                    path=key.meta_path,
                    content=json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
                )
            )
        conditional = {} if base is None else {"expected_head": base}
        try:
            commit = self.sc.upsert_files(
                repo_id=self.repo_id,
                files=changes,
                message=message,
                branch=key.branch,
                author_name=author.name or None,
                author_email=author.email or None,
                **conditional,
            )
        except HeadMovedError as exc:
            raise ProjectConflictError(base or "", exc.head) from exc
        return commit.sha

    def history(self, key: K, limit: int = 20) -> list[ProjectCommit]:
        return [
            ProjectCommit(sha=c.sha, message=c.message, author=c.author, date=c.date)
            for c in self.sc.list_commits(repo_id=self.repo_id, ref=key.branch, limit=limit)
        ]

    # -- files ------------------------------------------------------------------------

    def _path(self, key: K, path: str) -> str:
        path = path.strip("/")
        return f"{key.root}/{path}" if path else key.root

    def read_file(self, key: K, path: str) -> bytes | None:
        try:
            content = self.sc.get_file(
                repo_id=self.repo_id, path=self._path(key, path), ref=key.branch
            )
        except RepoNotFoundError:
            return None
        return _bytes(content)

    def read_version(self, key: K, path: str, ref: str) -> bytes | None:
        return self.read_file_at(self._path(key, path), ref)

    def list_dir(self, key: K, path: str = "") -> list[ProjectEntry]:
        directory = self._path(key, path)
        try:
            entries = self.sc.list_contents(repo_id=self.repo_id, path=directory, ref=key.branch)
        except RepoNotFoundError:
            return []
        prefix = f"{key.root}/"
        return [
            ProjectEntry(
                name=e.name,
                path=e.path[len(prefix) :],
                type=e.type,
                size=int(getattr(e, "size", 0) or 0),
            )
            for e in entries
            if e.path.startswith(prefix)
        ]

    def _owns(self, key: K, path: str | None) -> bool:
        return bool(path) and (str(path).startswith(f"{key.root}/") or path == key.meta_path)

    def diff(self, key: K, base: str, head: str) -> list[ProjectChange]:
        if base == head:
            return []
        diff = self.sc.get_diff(repo_id=self.repo_id, base=base, head=head)
        # base and head may be any commits of the repository: only this
        # project's own files are reported.
        return [
            ProjectChange(
                path=f.path,
                status=f.status,
                additions=f.additions,
                deletions=f.deletions,
                old_path=f.old_path,
            )
            for f in diff.files
            if self._owns(key, f.path) or self._owns(key, f.old_path)
        ]

    def publish(self, key: K, *, message: str, author: ProjectAuthor) -> str:
        target = self.default_branch()
        saved = self.read_files(key)
        published = self._read_tree(key.root, target, missing=None)
        changes = [
            FileWrite(path=f"{key.root}/{path}", content=data)
            for path, data in sorted(saved.items())
            if published.get(path) != data
        ]
        changes += [
            FileWrite(path=f"{key.root}/{path}", content="", delete=True)
            for path in sorted(set(published) - set(saved))
        ]
        if not key.meta_path.startswith(f"{key.root}/"):
            meta = self.read_file_at(key.meta_path, key.branch)
            if meta is not None and meta != self.read_file_at(key.meta_path, target):
                changes.append(FileWrite(path=key.meta_path, content=meta))
        if not changes:
            return self._head(target) or ""
        commit = self.sc.upsert_files(
            repo_id=self.repo_id,
            files=changes,
            message=message,
            branch=target,
            author_name=author.name or None,
            author_email=author.email or None,
        )
        return commit.sha

    def read_published(self, directories: Iterable[str]) -> dict[str, bytes]:
        target = self.default_branch()
        files: dict[str, bytes] = {}
        for directory in [d.strip("/") for d in directories if d.strip("/")]:
            tree = self._read_tree(directory, target, missing=None)
            files.update({f"{directory}/{path}": data for path, data in tree.items()})
        return files

    def read_file_at(self, path: str, ref: str) -> bytes | None:
        try:
            return _bytes(self.sc.get_file(repo_id=self.repo_id, path=path, ref=ref))
        except RepoNotFoundError:
            return None
