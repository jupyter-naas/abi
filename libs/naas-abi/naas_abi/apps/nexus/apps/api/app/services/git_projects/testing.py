"""A GitHub test double for the review publisher: one repository in memory.

It answers the calls ``GitHubRepoPublisher`` makes (the repository, refs,
commits, trees, blobs, pull requests) as GitHub's REST API does, keeps the
branches and pull requests it is sent, and refuses a request without the token.
Pass it as the publisher's ``opener``. Never the real API in tests.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import urllib.error
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from naas_abi.apps.nexus.apps.api.app.services.git_projects.adapters.secondary.github import (
    git_blob_sha,
)


class _Response:
    def __init__(self, payload: Any) -> None:
        self.payload = payload

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload).encode()


def _sha(*parts: object) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True).encode()).hexdigest()


class FakeGitHub:
    def __init__(
        self,
        repo: str = "acme/project",
        token: str = "ghp_test_token_0123456789",
        *,
        default_branch: str = "main",
        files: dict[str, bytes] | None = None,
        api_base: str = "https://api.github.com",
    ) -> None:
        self.repo, self.token, self.default_branch = repo, token, default_branch
        self.prefix = f"{api_base}/repos/{repo}"
        self.blobs: dict[str, bytes] = {}
        self.trees: dict[str, dict[str, str]] = {}  # sha -> {path: blob sha}, flat
        self.commits: dict[str, dict[str, Any]] = {}
        self.refs: dict[str, str] = {}
        self.pulls: list[dict[str, Any]] = []
        self.calls: list[tuple[str, str, Any]] = []
        tree = self._tree({path: self._blob(data) for path, data in (files or {}).items()})
        self.refs[default_branch] = self._commit(tree, [], "Initial commit", None)

    # -- the repository's state ---------------------------------------------------

    def _blob(self, data: bytes) -> str:
        sha = git_blob_sha(data)
        self.blobs[sha] = data
        return sha

    def _tree(self, flat: dict[str, str]) -> str:
        sha = _sha("tree", sorted(flat.items()))
        self.trees[sha] = dict(flat)
        return sha

    def _commit(self, tree: str, parents: list[str], message: str, author: Any) -> str:
        sha = _sha("commit", tree, parents, message, len(self.commits))
        self.commits[sha] = {"tree": tree, "parents": parents, "message": message, "author": author}
        return sha

    def files(self, branch: str) -> dict[str, bytes]:
        """Every file of ``branch``, by path."""
        tree = self.trees[self.commits[self.refs[branch]]["tree"]]
        return {path: self.blobs[sha] for path, sha in tree.items()}

    def history(self, branch: str) -> list[str]:
        """Commit messages of ``branch``, newest first."""
        out, sha = [], self.refs.get(branch)
        while sha:
            out.append(self.commits[sha]["message"])
            parents = self.commits[sha]["parents"]
            sha = parents[0] if parents else None
        return out

    # -- the API ------------------------------------------------------------------

    def __call__(self, request: Any, timeout: int = 0) -> Any:
        method = request.get_method()
        if not request.full_url.startswith((f"{self.prefix}/", f"{self.prefix}?")) and (
            request.full_url != self.prefix
        ):
            # Another repository: GitHub answers 404 to a token that cannot see it.
            raise self._error(request, 404, "Not Found")
        url = urlsplit(request.full_url[len(self.prefix) :])
        path, query = unquote(url.path), parse_qs(url.query)
        body = json.loads(request.data) if request.data else None
        self.calls.append((method, request.full_url[len(self.prefix) :], body))
        if request.headers.get("Authorization") != f"Bearer {self.token}":
            raise self._error(request, 401, "Bad credentials")
        payload = self._route(method, path, query, body)
        if isinstance(payload, int):
            raise self._error(request, payload, "Not Found" if payload == 404 else "Invalid")
        return _Response(payload)

    @staticmethod
    def _error(request: Any, code: int, message: str) -> urllib.error.HTTPError:
        data = io.BytesIO(json.dumps({"message": message}).encode())
        return urllib.error.HTTPError(request.full_url, code, message, {}, data)  # type: ignore[arg-type]

    def _route(self, method: str, path: str, query: dict[str, list[str]], body: Any) -> Any:
        if (method, path) == ("GET", ""):
            return {"full_name": self.repo, "default_branch": self.default_branch}
        if method == "GET" and path.startswith("/git/ref/heads/"):
            sha = self.refs.get(path[len("/git/ref/heads/") :])
            return {"object": {"sha": sha}} if sha else 404
        if method == "GET" and path.startswith("/git/commits/"):
            commit = self.commits.get(path[len("/git/commits/") :])
            return (
                {"sha": path.rsplit("/", 1)[1], "tree": {"sha": commit["tree"]}} if commit else 404
            )
        if method == "GET" and path.startswith("/git/trees/"):
            return self._read_tree(path[len("/git/trees/") :], recursive="recursive" in query)
        if (method, path) == ("POST", "/git/blobs"):
            return {"sha": self._blob(base64.b64decode(body["content"]))}
        if (method, path) == ("POST", "/git/trees"):
            flat = dict(self.trees.get(body.get("base_tree") or "", {}))
            for entry in body["tree"]:
                if entry["sha"] is None:
                    flat.pop(entry["path"], None)
                else:
                    flat[entry["path"]] = entry["sha"]
            return {"sha": self._tree(flat)}
        if (method, path) == ("POST", "/git/commits"):
            sha = self._commit(body["tree"], body["parents"], body["message"], body.get("author"))
            return {"sha": sha}
        if (method, path) == ("POST", "/git/refs"):
            branch = body["ref"][len("refs/heads/") :]
            if branch in self.refs:
                return 422
            self.refs[branch] = body["sha"]
            return {"ref": body["ref"]}
        if method == "PATCH" and path.startswith("/git/refs/heads/"):
            branch = path[len("/git/refs/heads/") :]
            if branch not in self.refs:
                return 422
            self.refs[branch] = body["sha"]
            return {"ref": f"refs/heads/{branch}"}
        if (method, path) == ("GET", "/pulls"):
            head = (query.get("head") or [""])[0]
            owner = self.repo.split("/", 1)[0]
            return [
                p for p in self.pulls if p["state"] == "open" and f"{owner}:{p['head']}" == head
            ]
        if (method, path) == ("POST", "/pulls"):
            number = len(self.pulls) + 1
            pull = {
                "number": number,
                "state": "open",
                "html_url": f"https://github.com/{self.repo}/pull/{number}",
                **{k: body[k] for k in ("title", "head", "base", "body", "draft")},
            }
            self.pulls.append(pull)
            return pull
        raise AssertionError(f"unrouted {method} {path}")

    def _read_tree(self, sha: str, *, recursive: bool) -> Any:
        flat = self.trees.get(sha)
        if flat is None:
            return 404
        if recursive:
            return {"tree": [{"path": p, "type": "blob", "sha": s} for p, s in flat.items()]}
        entries: dict[str, dict[str, Any]] = {}
        for path, blob in flat.items():
            head, _, rest = path.partition("/")
            if not rest:
                entries[head] = {"path": head, "type": "blob", "sha": blob}
                continue
            sub = {p.partition("/")[2]: s for p, s in flat.items() if p.startswith(f"{head}/")}
            entries[head] = {"path": head, "type": "tree", "sha": self._tree(sub)}
        return {"tree": list(entries.values())}
