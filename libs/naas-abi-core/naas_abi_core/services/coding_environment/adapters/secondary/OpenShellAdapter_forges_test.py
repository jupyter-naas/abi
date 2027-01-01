"""The OpenShell adapter and the named forges of ``source_control``: a git
profile for each forge, the clone of a full repository id with its kind of
credential, the renewal of a repository token, and the clone script's branch
rules, run with real git on a local repository."""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404 - the tests run git and sh on local folders
from pathlib import Path
from typing import Any

import pytest
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
    _CLONE_SCRIPT,
    FORGE_GIT_PROFILE_PREFIX,
    GIT_TOKEN_ENV,
    OpenShellAdapter,
)
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter_test import (
    TOKEN_VALUE,
    _adapter,
    _request,
    gateway,  # noqa: F401 - the fixture
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    GIT_BOT_TOKEN,
    GIT_REPO_TOKEN,
    GitCredential,
    GitGrant,
    InvalidRequestError,
    WorkspaceNotFoundError,
)
from naas_abi_sdk.openshell.client import GIT_ROUTES
from naas_abi_sdk.openshell.fake_gateway import FakeState

FORGES = {
    "github": {"git_url": "https://github.test"},
    "gitlab": {"git_url": "https://gitlab.test:8443", "token_secret": "GITLAB_BOT"},
}


def _forged(address: str) -> OpenShellAdapter:
    return _adapter(address, forges=FORGES)


def _repo_token(token: str = TOKEN_VALUE) -> GitCredential:
    return GitCredential(
        name="",
        username="x-access-token",
        token=token,
        kind=GIT_REPO_TOKEN,
        expires_at="2030-01-01T00:00:00Z",
    )


def _providers(state: FakeState, workspace: str) -> list[Any]:
    return [p for (w, _n), p in state.providers.items() if w == workspace]


# -- configuration -----------------------------------------------------------------


@pytest.mark.parametrize(
    "forges",
    [
        {"GitHub": {"git_url": "https://github.test"}},  # not a forge's name
        {"github": {"git_url": ""}},
        {"github": {"git_url": "https://github.test/sub"}},
        {"github": {"git_url": "https://u:p@github.test"}},
        {"github": {"git_url": "https://github.test", "token_secret": "ghp value"}},
    ],
)
def test_a_wrong_forge_is_refused(forges):
    with pytest.raises(InvalidRequestError):
        _adapter("127.0.0.1:1", forges=forges)


def test_the_adapter_names_its_forges_and_their_token_secrets():
    adapter = _forged("127.0.0.1:1")
    assert adapter.git_forges() == ("github", "gitlab")
    assert adapter.forge_token_secret("gitlab") == "GITLAB_BOT"
    assert adapter.forge_token_secret("github") is None
    assert adapter.forge_token_secret("nope") is None


def test_each_named_forge_has_a_git_profile_at_its_host(gateway):  # noqa: F811
    address, state = gateway
    status = _forged(address).provision_sandbox(_request())
    workspace = status.id.split(".")[0]
    profile = state.profiles[(workspace, f"{FORGE_GIT_PROFILE_PREFIX}gitlab")]
    (endpoint,) = profile.endpoints
    assert (endpoint.host, endpoint.port) == ("gitlab.test", 8443)
    # Git's own routes alone: the forge's API is closed to what git starts.
    assert endpoint.access == 0
    assert {(r.allow.method, r.allow.path) for r in endpoint.rules} == set(GIT_ROUTES)
    assert [b.path for b in profile.binaries] == ["/usr/bin/git"]
    (credential,) = profile.credentials
    assert list(credential.env_vars) == [GIT_TOKEN_ENV]
    # A renewed token reaches a running git under the same placeholder.
    assert credential.stable_placeholder
    github = state.profiles[(workspace, f"{FORGE_GIT_PROFILE_PREFIX}github")]
    assert [(e.host, e.port) for e in github.endpoints] == [("github.test", 443)]


# -- the clone of a named forge's repository -------------------------------------------


def test_a_named_forge_repository_is_cloned_with_its_repository_token(gateway):  # noqa: F811
    address, state = gateway
    adapter = _forged(address)
    status = adapter.provision_sandbox(
        _request(repository="github:acme/app", git=_repo_token(), branch="feat/one")
    )
    workspace, sandbox = status.id.split(".")
    (provider,) = _providers(state, workspace)
    assert provider.type == f"{FORGE_GIT_PROFILE_PREFIX}github"
    assert dict(provider.credentials) == {GIT_TOKEN_ENV: TOKEN_VALUE}
    assert provider.metadata.annotations["abi.git-kind"] == GIT_REPO_TOKEN
    assert state.attached[(workspace, sandbox)] == [provider.metadata.name]
    (clone,) = state.clones
    assert clone[4] == "https://github.test"  # the credential helper's scope
    assert clone[6:9] == [
        "https://github.test/acme/app.git",
        "/sandbox/app",
        "feat/one",
    ]
    assert "username=x-access-token" in clone[5]
    assert TOKEN_VALUE not in " ".join(clone)
    # A repository token is revoked by its value, never by a name.
    assert adapter.git_token_names(workspace_id=status.id) == []
    assert adapter.git_grant(workspace_id=status.id) == GitGrant(
        repository="github:acme/app",
        kind=GIT_REPO_TOKEN,
        provider=provider.metadata.name,
    )


def test_a_subgroup_repository_is_cloned_by_its_path_into_its_name(gateway):  # noqa: F811
    address, state = gateway
    _forged(address).provision_sandbox(
        _request(repository="gitlab:group/sub/app", git=_repo_token())
    )
    (clone,) = state.clones
    assert clone[6:8] == ["https://gitlab.test:8443/group/sub/app.git", "/sandbox/app"]


def test_a_bot_token_names_its_secret_and_no_token_to_revoke(gateway):  # noqa: F811
    address, state = gateway
    adapter = _forged(address)
    bot = GitCredential(
        name="GITLAB_BOT", username="abi", token=TOKEN_VALUE, kind=GIT_BOT_TOKEN
    )
    status = adapter.provision_sandbox(_request(repository="gitlab:g/app", git=bot))
    workspace = status.id.split(".")[0]
    (provider,) = _providers(state, workspace)
    annotations = dict(provider.metadata.annotations)
    assert annotations == {"abi.git-kind": GIT_BOT_TOKEN, "abi.secret": "GITLAB_BOT"}
    assert adapter.git_token_names(workspace_id=status.id) == []
    assert adapter.git_grant(workspace_id=status.id).kind == GIT_BOT_TOKEN  # type: ignore[union-attr]


@pytest.mark.parametrize("repository", ["nope:acme/app", "github:acme/app"])
def test_a_forge_the_adapter_does_not_reach_is_refused_before_anything_is_made(
    gateway,  # noqa: F811
    repository,
):
    address, state = gateway
    adapter = _adapter(address)  # no named forge
    if repository.startswith("github:"):
        adapter = _adapter(address, forges={"gitlab": FORGES["gitlab"]})
    with pytest.raises(InvalidRequestError, match="no forge"):
        adapter.provision_sandbox(_request(repository=repository, git=_repo_token()))
    assert state.sandboxes == {} and state.providers == {}


def test_the_branches_to_cut_from_follow_the_branch(gateway):  # noqa: F811
    address, state = gateway
    _forged(address).provision_sandbox(
        _request(
            repository="github:acme/app",
            git=_repo_token(),
            branch="t/7",
            cut_from=("family/1", "main"),
        )
    )
    (clone,) = state.clones
    assert clone[8:] == ["t/7", "family/1", "main"]


@pytest.mark.parametrize(
    "fields",
    [
        {"cut_from": ("main",)},  # no branch
        {"branch": "t/7", "cut_from": ("-x",)},
        {"branch": "t/7", "cut_from": ("a..b",)},
    ],
)
def test_bad_branches_to_cut_from_are_refused(gateway, fields):  # noqa: F811
    address, state = gateway
    with pytest.raises(InvalidRequestError):
        _forged(address).provision_sandbox(
            _request(repository="github:acme/app", git=_repo_token(), **fields)
        )
    assert state.sandboxes == {}


# -- renewal -----------------------------------------------------------------------


def test_a_renewed_repository_token_replaces_the_value_of_the_same_provider(gateway):  # noqa: F811
    address, state = gateway
    adapter = _forged(address)
    status = adapter.provision_sandbox(
        _request(repository="github:acme/app", git=_repo_token())
    )
    workspace = status.id.split(".")[0]
    (before,) = _providers(state, workspace)
    adapter.update_git_credential(workspace_id=status.id, token="renewed-value")
    (after,) = _providers(state, workspace)
    assert after.metadata.name == before.metadata.name
    assert dict(after.credentials) == {GIT_TOKEN_ENV: "renewed-value"}


def test_only_a_repository_token_is_renewed(gateway):  # noqa: F811
    address, _state = gateway
    adapter = _forged(address)
    user = GitCredential(name="abi-alice-1", username="abi", token=TOKEN_VALUE)
    status = adapter.provision_sandbox(_request(repository="acme/proj", git=user))
    with pytest.raises(WorkspaceNotFoundError):
        adapter.update_git_credential(workspace_id=status.id, token="other")
    plain = adapter.provision_sandbox(_request(name="plain"))
    assert adapter.git_grant(workspace_id=plain.id) is None
    with pytest.raises(WorkspaceNotFoundError):
        adapter.update_git_credential(workspace_id=plain.id, token="other")


# -- the clone script, with real git -----------------------------------------------

GIT = shutil.which("git")


def _git(cwd: Path, *args: str, env: dict[str, str]) -> str:
    done = subprocess.run(  # nosec B603 - fixed git arguments, local folders
        [GIT or "git", *args],
        cwd=cwd,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


@pytest.fixture
def remote(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A bare repository with the branches main, family/1 and t/old, each with
    a commit of its own; a HOME of the test's own (the script writes its
    ``~/.gitconfig``)."""
    if GIT is None:
        pytest.skip("git is not installed")
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "HOME": str(home),
        "PATH": os.environ.get("PATH", ""),
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "--quiet", "-b", "main", env=env)
    for branch in ("main", "family/1", "t/old"):
        if branch != "main":
            _git(work, "checkout", "--quiet", "-b", branch, "main", env=env)
        (work / "f").write_text(branch)
        _git(work, "add", "f", env=env)
        _git(work, "commit", "--quiet", "-m", branch, env=env)
    _git(work, "checkout", "--quiet", "main", env=env)
    bare = tmp_path / "remote.git"
    _git(tmp_path, "clone", "--quiet", "--bare", str(work), str(bare), env=env)
    return bare, env


def _run_clone(
    remote: tuple[Path, dict[str, str]], branch: str, *cut_from: str
) -> tuple[int, Path, str]:
    bare, env = remote
    target = bare.parent / "clone"
    done = subprocess.run(  # nosec B603 - the adapter's fixed script, local folders
        [
            "sh",
            "-c",
            _CLONE_SCRIPT,
            "abi-clone",
            "file://" + str(bare.parent),
            "!true",
            "file://" + str(bare),
            str(target),
            branch,
            *cut_from,
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode, target, done.stderr


def _on(target: Path, env: dict[str, str]) -> tuple[str, str]:
    """The branch checked out, and the content of ``f`` (the branch it came from)."""
    return _git(target, "branch", "--show-current", env=env), (target / "f").read_text()


def test_the_clone_script_checks_out_the_remote_branch(remote):
    code, target, _err = _run_clone(remote, "t/old", "family/1")
    assert code == 0
    assert _on(target, remote[1]) == ("t/old", "t/old")
    upstream = _git(
        target, "rev-parse", "--abbrev-ref", "t/old@{upstream}", env=remote[1]
    )
    assert upstream == "origin/t/old"


def test_the_clone_script_cuts_a_new_branch_from_the_first_branch_the_remote_has(
    remote,
):
    code, target, _err = _run_clone(remote, "t/new", "family/2", "family/1", "main")
    assert code == 0
    assert _on(target, remote[1]) == ("t/new", "family/1")
    # A new branch tracks nothing: the agent pushes it with -u.
    with pytest.raises(subprocess.CalledProcessError):
        _git(target, "rev-parse", "--abbrev-ref", "t/new@{upstream}", env=remote[1])


def test_the_clone_script_cuts_from_the_default_branch_when_none_is_given(remote):
    code, target, _err = _run_clone(remote, "t/new")
    assert code == 0
    assert _on(target, remote[1]) == ("t/new", "main")


def test_the_clone_script_fails_when_the_remote_has_none_of_the_branches(remote):
    code, _target, err = _run_clone(remote, "t/new", "family/2", "nope")
    assert code == 3
    assert "none of the branches" in err
