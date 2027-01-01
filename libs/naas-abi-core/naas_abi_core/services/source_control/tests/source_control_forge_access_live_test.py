"""The access on a real Forgejo ends with the right in IAM: a serving engine on a real
NATS broker, people who call it over NATS, and ``git`` with their tokens.

Runs only with ``nats-server`` and these variables (else it is skipped):

- ``SOURCE_CONTROL_LIVE_FORGEJO_URL``: a Forgejo made for tests. The sweep takes away
  every access of ABI's forge users there that IAM does not give: never a shared one;
- ``SOURCE_CONTROL_LIVE_FORGEJO_ADMIN_TOKEN``: a token of its administrator, with every
  scope.

The test of a mirror needs a forge that listens on port 3000 and has
``FORGEJO__migrations__ALLOW_LOCALNETWORKS=true`` (else that part is skipped).

It makes an organization, repositories and users of its own, and deletes them at the end.
On Forgejo 9.0.3 and 11.0.16 all pass.
"""

from __future__ import annotations

import base64
import os
import secrets
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import pytest
import requests
from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    service_account,
    use_call_context,
)
from naas_abi_core.engine.nats_credentials import issuer_source
from naas_abi_core.engine.nats_test_server import (
    native_nats_server,
    nats_server_binary,
)
from naas_abi_core.services.iam.IAMPorts import KeyRefusedError
from naas_abi_core.services.iam.names import PLATFORM, encode_segment
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement
from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
    ForgejoAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient import (
    SourceControlSecondaryAdapterNATSClient,
)
from naas_abi_core.services.source_control.forge_access import ForgeAccess
from naas_abi_core.services.source_control.repo_access import grant_repository_access
from naas_abi_core.services.source_control.SourceControlPorts import SourceControlError
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

pytestmark = pytest.mark.integration

_URL = "SOURCE_CONTROL_LIVE_FORGEJO_URL"
_TOKEN = "SOURCE_CONTROL_LIVE_FORGEJO_ADMIN_TOKEN"

# The address that a Forgejo container has for itself.
_SEEN_BY_ITSELF = "http://127.0.0.1:3000"

READS = ["source_control:List*", "source_control:Get*"]
WRITES = [*READS, "source_control:UpsertFile"]


class Uses:
    """The tokens that live sandboxes hold."""

    def __init__(self) -> None:
        self.names: set[str] = set()

    def ready(self) -> bool:
        return True

    def held_git_tokens(self) -> set[str]:
        return set(self.names)


class Person:
    def __init__(self, live: Live, name: str) -> None:
        self.live = live
        self.username = f"{name}-{live.run}"
        self.record = live.h.user(self.username)
        self.folder = live.tmp / self.username
        self.token = ""
        self.token_name = ""

    def on_nats(self):
        """A call of Nexus's for this person, over NATS."""
        return use_call_context(
            CallContext(
                principal=service_account("api"),
                on_behalf_of=Principal(id=self.record.id, kind="user"),
            )
        )

    def may(self, actions: list[str], *repos: str):
        names = [f"{PLATFORM}source_control:repo/{encode_segment(r)}" for r in repos]
        return self.live.h.grant(self.record.id, statement("Allow", actions, names))

    def loses(self, policy) -> None:
        self.live.h.admin("detach_policy", policy.id, self.record.id)

    def starts(self, *repos: str, in_use: bool = True) -> None:
        """What a first clone does: the forge user, its access and a token."""
        remote = self.live.remote
        with self.on_nats():
            remote.ensure_user(
                email=f"{self.username}@example.com", username=self.username
            )
            for repo in repos:
                grant_repository_access(
                    remote, self.live.engine.services.iam, repo, self.username
                )
            minted = remote.mint_revocable_git_token()
        self.token, self.token_name = minted.token, minted.name
        if in_use:
            self.live.uses.names.add(minted.name)

    def git(self, *args: str, cwd: Path | None = None) -> bool:
        done = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            check=False,
            timeout=60,
            env={
                **os.environ,
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_CONFIG_GLOBAL": "/dev/null",
            },
        )
        return done.returncode == 0

    def url(self, repo: str) -> str:
        at = urlsplit(self.live.url)
        return (
            f"{at.scheme}://{quote(self.username)}:{self.token}@{at.netloc}/{repo}.git"
        )

    def clones(self, repo: str) -> bool:
        return self.git("clone", "-q", self.url(repo), str(self.live.folder()))

    def checkout(self, repo: str) -> Path:
        folder = self.live.folder()
        assert self.git("clone", "-q", self.url(repo), str(folder))
        return folder

    def pushes(self, folder: Path) -> bool:
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        assert self.git(
            *who, "commit", "-q", "--allow-empty", "-m", "change", cwd=folder
        )
        return self.git(
            "push",
            "-q",
            "origin",
            f"HEAD:refs/heads/{secrets.token_hex(4)}",
            cwd=folder,
        )


class Live:
    def __init__(self, url: str, token: str, broker: str, tmp: Path) -> None:
        from naas_abi_core.engine.Engine import Engine

        self.url, self.tmp, self.run = url, tmp, secrets.token_hex(3)
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"token {token}"
        self.org = f"org-{self.run}"
        self.app, self.docs = f"{self.org}/app", f"{self.org}/docs"
        self.uses = Uses()
        self._folders = 0
        self.engine = Engine(
            "api: {}\n"
            "global_config: {ai_mode: cloud, skip_ontology_loading: true}\n"
            "modules: []\n"
            "services:\n"
            "  secret: {secret_adapters: []}\n"
            "  source_control:\n"
            "    source_control_adapter:\n"
            "      adapter: forgejo\n"
            f"      config: {{base_url: '{url}', admin_token: '{token}'}}\n"
            "    forge_access: {first_sweep_seconds: 0, token_grace_seconds: 60}\n"
            f"nats: {{nats_url: '{broker}'}}\n"
        )
        self.engine.register_git_token_uses("test", self.uses)
        self.engine.load()
        iam: Any = self.engine.services.iam
        self.h = IAMHarness(iam)
        self.broker = broker
        self.remote = self.over_nats()
        made = self.api(
            "POST", "/orgs", json={"username": self.org, "visibility": "private"}
        )
        assert made.status_code == 201, made.text
        with as_service_account("api"):
            for repo in (self.app, self.docs):
                owner, name = repo.split("/")
                self.remote.ensure_repo(owner=owner, name=name)

    def over_nats(self) -> SourceControlService:
        """The client of another process, which holds no service token yet."""
        iam: Any = self.engine.services.iam
        source = issuer_source(iam, "api")
        return SourceControlService(
            SourceControlSecondaryAdapterNATSClient(self.broker, source)
        )

    @property
    def access(self) -> ForgeAccess:
        """The engine's own, which works by itself."""
        return self.engine._Engine__forge_access.access  # type: ignore[attr-defined]

    def by_request(self) -> ForgeAccess:
        """The engine's own passes stop: each pass is one that the test asks for."""
        own = self.access
        self.engine._Engine__forge_access.stop(60)  # type: ignore[attr-defined]
        access = ForgeAccess(own._service, own._iam, grace_seconds=60)
        access.add_uses("test", self.uses)
        return access

    def api(self, method: str, path: str, **sent: Any) -> requests.Response:
        found = self.session.request(
            method, f"{self.url}/api/v1{path}", timeout=30, **sent
        )
        assert found.status_code < 500, found.text
        return found

    def folder(self) -> Path:
        self._folders += 1
        return self.tmp / f"clone-{self._folders}"

    def close(self) -> None:
        self.engine.shutdown()
        for repo in (self.app, self.docs):
            self.api("DELETE", f"/repos/{repo}")
        self.api("DELETE", f"/orgs/{self.org}")
        for name in self.users:
            self.api("DELETE", f"/admin/users/{name}?purge=true")

    @property
    def users(self) -> list[str]:
        """The forge users of this run, on every page."""
        found: list[str] = []
        for page in range(1, 1000):
            users = self.api("GET", f"/admin/users?limit=50&page={page}").json()
            if not users:
                break
            found += [u["login"] for u in users if u["login"].endswith(f"-{self.run}")]
        return found

    def team(self, name: str, *members: str, **access: Any) -> int:
        made = self.api(
            "POST",
            f"/orgs/{self.org}/teams",
            json={"name": name, "includes_all_repositories": True, **access},
        )
        assert made.status_code == 201, made.text
        for member in members:
            assert self.api("PUT", f"/teams/{made.json()['id']}/members/{member}").ok
        return int(made.json()["id"])


@pytest.fixture
def live(tmp_path, monkeypatch) -> Iterator[Live]:
    from naas_abi_core.engine.Engine import Engine

    url, token = (os.environ.get(name, "").strip() for name in (_URL, _TOKEN))
    if not (url and token):
        pytest.skip(f"set {_URL} and {_TOKEN} to run the live forge access tests")
    if nats_server_binary() is None:
        pytest.skip("nats-server is not installed")
    work = tmp_path / "engine"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setattr(Engine, "on_initialized", lambda self: None)
    with native_nats_server(tmp_path, jetstream=True) as broker:
        world = Live(url.rstrip("/"), token, broker, tmp_path)
        try:
            yield world
        finally:
            world.close()


def until(true: Callable[[], bool], seconds: float = 60.0) -> None:
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "not in time"
        time.sleep(0.2)


def test_an_old_token_ends_with_the_right(live: Live) -> None:
    """Removed, suspended, deleted, or read instead of write: the engine follows each
    change of IAM by itself, seconds after it."""
    people = {n: Person(live, n) for n in ("removed", "suspended", "deleted", "reader")}
    policies, folders = {}, {}
    for name, person in people.items():
        policies[name] = person.may(WRITES, live.app)
        person.starts(live.app)
        folders[name] = person.checkout(live.app)
        assert person.pushes(folders[name]), name

    people["removed"].loses(policies["removed"])
    live.h.admin("suspend_principal", people["suspended"].record.id)
    live.h.admin("delete_principal", people["deleted"].record.id)
    reader = people["reader"]
    reader.may(READS, live.app)
    reader.loses(policies["reader"])

    # Over NATS nobody can act for them any more: IAM gives no service token for a
    # person who is suspended or deleted. The engine needs none.
    for name in ("suspended", "deleted"):
        fresh = live.over_nats()
        with people[name].on_nats(), pytest.raises(KeyRefusedError):
            fresh.revoke_git_token(name=people[name].token_name)

    ended = ("removed", "suspended", "deleted")
    until(lambda: not any(people[name].clones(live.app) for name in ended))
    for name in ended:
        assert not people[name].pushes(folders[name]), name
    until(lambda: not reader.pushes(folders["reader"]))
    assert reader.clones(live.app)


def test_an_access_given_by_hand_ends_and_a_hand_made_user_keeps_theirs(
    live: Live,
) -> None:
    access = live.by_request()
    alice = Person(live, "alice")
    alice.may(WRITES, live.docs)
    alice.starts(live.docs)
    docs = alice.checkout(live.docs)

    human, password = f"human-{live.run}", secrets.token_urlsafe(18)
    made = live.api(
        "POST",
        "/admin/users",
        json={
            "username": human,
            "email": f"{human}@example.com",
            "password": password,
            "must_change_password": False,
        },
    )
    assert made.status_code == 201, made.text
    token = requests.post(
        f"{live.url}/api/v1/users/{human}/tokens",
        auth=(human, password),
        json={"name": "abi-looks-like-one", "scopes": ["write:repository"]},
        timeout=30,
    ).json()["sha1"]
    # By hand: alice as a collaborator of one repository, and in a team that opens both.
    live.team("devs", alice.username, human, permission="write", units=["repo.code"])
    for name in (alice.username, human):
        assert live.api(
            "PUT",
            f"/repos/{live.app}/collaborators/{name}",
            json={"permission": "write"},
        ).ok
    by_hand = Person(live, "x")
    by_hand.username, by_hand.token = human, token
    kept = by_hand.checkout(live.app)
    assert alice.clones(live.app)

    planned = access.sweep(dry_run=True)
    assert [(c.username, c.repo_id) for c in planned.changes] == [
        (alice.username, live.app)
    ]
    assert alice.clones(live.app)  # a dry run changes nothing

    assert access.sweep().counts()["remove_access"] == 1

    assert not alice.clones(live.app)
    assert alice.clones(live.docs) and alice.pushes(docs)
    assert by_hand.clones(live.app) and by_hand.pushes(kept)


@pytest.mark.parametrize(
    "gives",
    [
        {"permission": "write", "units": ["repo.code"]},
        {
            "permission": "read",
            "units_map": {"repo.code": "write", "repo.issues": "read"},
        },
    ],
    ids=["a team that writes", "a team that writes the code and reads the issues"],
)
def test_a_reader_cannot_push_through_a_team(live: Live, gives: dict) -> None:
    """The clone gives ``read``, and the forge's permission call says ``read``."""
    access = live.by_request()
    alice = Person(live, "alice")
    alice.may(READS, live.app, live.docs)
    alice.starts(live.app)
    live.team("devs", alice.username, **gives)
    alice.starts(live.app)  # a clone after that
    folder = alice.checkout(live.app)
    assert alice.pushes(folder)

    changes = access.sweep().changes

    assert {(c.repo_id, c.after) for c in changes} == {
        (live.app, "read"),
        (live.docs, "read"),
    }
    assert not alice.pushes(folder)
    assert alice.clones(live.app) and alice.clones(live.docs)
    assert not access.sweep().changes


def test_an_account_named_as_its_principal_ends_with_its_person(live: Live) -> None:
    """A module can make a person's account with a colleague's email, then rename it to
    the person's id: the forge then does not tell that it is bound."""
    access = live.by_request()
    email = f"carol-{live.run}@example.com"
    carol = live.h.user(f"carol-{live.run}", email=email)
    names = [f"{PLATFORM}source_control:repo/{encode_segment(live.app)}"]
    live.h.grant(carol.id, statement("Allow", WRITES, names))
    alice = Person(live, "alice")
    alice.may(WRITES, live.app)
    with alice.on_nats():
        live.remote.ensure_user(email=email, username=alice.username)
    alice.username = alice.record.id
    try:
        alice.starts(live.app)
        account = live.api("GET", f"/users/{alice.username}").json()
        assert (account["login_name"], account["email"]) == (alice.username, email)
        folder = alice.checkout(live.app)
        assert alice.pushes(folder) and not access.sweep().changes

        live.h.admin("suspend_principal", alice.record.id)
        changes = access.sweep().changes

        assert {c.reason for c in changes} == {"suspended"} and len(changes) == 2
        assert not alice.pushes(folder) and not alice.clones(live.app)
    finally:
        live.api("DELETE", f"/admin/users/{alice.username}?purge=true")


def test_a_right_on_the_last_repository_keeps_the_token(live: Live) -> None:
    """More repositories than one page: with ``MAX_RESPONSE_ITEMS=2`` on the server this
    is a page that is shorter than the one that was asked for. ``.profile`` is a name
    that ABI's own calls refuse."""
    access = live.by_request()
    for name in (".profile", "zoo"):
        made = live.api(
            "POST",
            f"/orgs/{live.org}/repos",
            json={"name": name, "private": True, "auto_init": True},
        )
        assert made.status_code == 201, made.text
    zoo, profile = f"{live.org}/zoo", f"{live.org}/.profile"
    alice = Person(live, "alice")
    alice.may(WRITES, zoo)
    alice.starts(zoo)
    by_hand = f"/repos/{profile}/collaborators/{alice.username}"
    assert live.api("PUT", by_hand, json={"permission": "write"}).ok
    folder = alice.checkout(zoo)
    assert alice.clones(profile)

    report = access.sweep()

    assert report.complete
    assert [(c.repo_id, c.after) for c in report.changes] == [(profile, "")]
    assert not alice.clones(profile)
    assert alice.pushes(folder)
    for name in (".profile", "zoo"):
        live.api("DELETE", f"/repos/{live.org}/{name}")


def test_a_live_clone_works_during_and_after_the_sweeps(live: Live) -> None:
    access = live.by_request()
    alice = Person(live, "alice")
    alice.may(WRITES, live.app)
    alice.starts(live.app)
    folder = alice.checkout(live.app)
    old = Person(live, "alice")  # the same person, with a token that nothing uses
    old.starts(live.app, in_use=False)
    assert old.clones(live.app)

    ended, results = threading.Event(), []

    def work() -> None:
        while not ended.is_set():
            results.append(alice.pushes(folder) and alice.git("fetch", cwd=folder))

    worker = threading.Thread(target=work)
    worker.start()
    try:
        clock = time.monotonic()
        access._clock = lambda: clock
        assert not access.sweep().changes
        clock += 61
        (change,) = access.sweep().changes
        for _ in range(3):
            assert not access.sweep().changes
    finally:
        ended.set()
        worker.join(90)
    assert (change.token_name, change.reason) == (old.token_name, "unused")
    assert len(results) > 3 and all(results)
    assert not old.clones(live.app)
    assert alice.clones(live.app)


def test_a_person_who_goes_on_renaming_their_account_loses_the_access(
    live: Live,
) -> None:
    access = live.by_request()
    alice, bob = Person(live, "alice"), Person(live, "bob")
    policy = alice.may(WRITES, live.app)
    bobs = bob.may(WRITES, live.app)
    alice.starts(live.app)
    bob.starts(live.app)
    alice.may(READS, live.docs)
    assert access.sweep().complete and alice.clones(live.app)
    done = threading.Event()
    names: list[str] = []

    def rename() -> None:
        while not done.is_set():
            names.append(f"a{len(names)}-{live.run}")
            with alice.on_nats():
                live.remote.ensure_user(
                    email=f"{alice.username}@example.com", username=names[-1]
                )

    other = threading.Thread(target=rename)
    other.start()
    try:
        until(lambda: len(names) > 3)
        alice.loses(policy)
        bob.loses(bobs)
        report = access.sweep()
    finally:
        done.set()
        other.join(60)
    alice.username = names[-1]

    assert report.complete, report.failures
    assert not alice.clones(live.app)
    assert not bob.clones(live.app)  # nobody else keeps theirs for it either


def _key() -> str:
    """A public key that no other repository of the forge has."""
    head = b"\0\0\0\x0bssh-ed25519\0\0\0 "
    return f"ssh-ed25519 {base64.b64encode(head + secrets.token_bytes(32)).decode()}"


class Fork:
    """A person's fork of ``app`` with all that its owner can open, and an open proposal
    that follows ``main`` of ``app``."""

    def __init__(self, live: Live, alice: Person, access: ForgeAccess) -> None:
        self.live, self.alice, self.access = live, alice, access
        made = self.ask("POST", f"/repos/{live.app}/forks", json={})
        if made.status_code == 404:
            pytest.skip("this forge has no forks (DISABLE_FORKS)")
        assert made.status_code == 202, made.text
        self.first, self.number = made.json()["full_name"], made.json()["id"]
        until(lambda: alice.clones(self.first))
        proposal = {"title": "follow", "head": f"{live.org}:main", "base": "main"}
        until(lambda: self.owner("POST", "/pulls", json=proposal).ok)
        assert self.owner("PATCH", "", json={"has_actions": True}).ok
        assert self.webhook().ok
        friend = f"friend-{live.run}"
        email = f"{friend}@example.com"
        other = {"username": friend, "email": email, "password": secrets.token_hex(12)}
        assert live.api("POST", "/admin/users", json=other).status_code in (201, 422)
        may = {"permission": "admin"}
        assert self.owner("PUT", f"/collaborators/{friend}", json=may).ok
        assert self.owner("POST", "/keys", json={"title": "k", "key": _key()}).ok
        mirror = {"remote_address": "https://example.com/x.git", "interval": "0"}
        assert self.owner("POST", "/push_mirrors", json=mirror).ok
        for path, sent in (
            ("/actions/secrets/S1", {"json": {"data": "x"}}),
            ("/actions/variables/V1", {"json": {"value": "x"}}),
        ):
            method = "PUT" if "secrets" in path else "POST"
            assert self.owner(method, path, **sent).ok

    def ask(self, method: str, path: str, **sent: Any) -> requests.Response:
        """As the person, with their git token."""
        return requests.request(
            method,
            f"{self.live.url}/api/v1{path}",
            headers={"Authorization": f"token {self.alice.token}"},
            timeout=30,
            **sent,
        )

    def owner(self, method: str, path: str, **sent: Any) -> requests.Response:
        return self.ask(method, f"/repos/{self.first}{path}", **sent)

    def webhook(self) -> requests.Response:
        config = {"url": "http://127.0.0.1:1/", "content_type": "json"}
        return self.owner("POST", "/hooks", json={"type": "gitea", "config": config})

    @property
    def now(self) -> dict:
        return self.live.api("GET", f"/repositories/{self.number}").json()

    @property
    def name(self) -> str:
        return self.now["full_name"]

    def follows(self) -> bool:
        """Whether a new commit of ``app`` comes to the fork."""
        pushed = self.live.api(
            "POST",
            f"/repos/{self.live.app}/contents/{secrets.token_hex(4)}.txt",
            json={"content": "bGF0ZXI=", "message": "later", "branch": "main"},
        )
        commit = pushed.json()["commit"]["sha"]
        end = time.monotonic() + 8
        while time.monotonic() < end:
            found = self.live.api("GET", f"/repos/{self.name}/git/refs/pull/1/head")
            if commit in found.text:
                return True
            time.sleep(0.5)
        return False

    def transfers_to(self, kind: str) -> str:
        """Begin a transfer that waits for another person, or for their organization."""
        other = f"friend-{self.live.run}"
        to = other
        if kind == "organization":
            to = f"group-{self.live.run}"
            made = self.live.api(
                "POST", "/orgs", json={"username": to}, headers={"Sudo": other}
            )
            assert made.status_code == 201, made.text
        assert (
            self.owner("POST", "/transfer", json={"new_owner": to}).status_code == 201
        )
        if kind == "inactive":
            path = f"/admin/users/{other}"
            assert self.live.api("PATCH", path, json={"active": False}).ok
        if kind == "deleted":
            path = f"/admin/users/{other}?purge=true"
            assert self.live.api("DELETE", path).status_code == 204
        return to

    def assert_closed(self, but: str = "") -> None:
        """``but``: an organization that Forgejo cannot remove. It opens nothing."""
        name = self.name
        assert name.partition("/")[0] != self.alice.username
        assert name.endswith(f"-{self.number}")
        assert not self.alice.clones(self.first) and not self.alice.clones(name)
        for what in (
            "collaborators",
            "keys",
            "hooks",
            "push_mirrors",
            "actions/secrets",
            "actions/variables",
            "pulls?state=open",
        ):
            found = self.live.api("GET", f"/repos/{name}/{what}").json()
            assert [one for one in found if one.get("login") != (but or None)] == [], (
                what
            )
        now = self.now
        assert not now["has_actions"] and now["private"] and not now["archived"]
        assert not self.follows()


@pytest.fixture
def fork(live: Live) -> Iterator[Fork]:
    """Its maker has no right to ``app`` any more, and nothing was swept since."""
    access = live.by_request()
    alice = Person(live, "alice")
    policy = alice.may(READS, live.app)
    alice.may(READS, live.docs)  # so that the token stays
    alice.starts(live.app, live.docs)
    made = Fork(live, alice, access)
    alice.loses(policy)
    yield made
    live.api("DELETE", f"/repos/{made.name}")
    live.api("DELETE", f"/orgs/group-{live.run}")
    live.api("DELETE", f"/admin/users/friend-{live.run}?purge=true")


@pytest.mark.parametrize(
    "hides", [{}, {"has_pull_requests": False}, {"archived": True}]
)
def test_a_fork_does_not_bring_the_commits_after_the_right_ended(
    live: Live, fork: Fork, hides: dict
) -> None:
    """Whatever its owner did to keep the proposal: Forgejo does not list the open ones
    when proposals are turned off, and they still follow."""
    assert fork.follows()
    assert not hides or fork.owner("PATCH", "", json=hides).ok

    report = fork.access.sweep()

    assert report.complete, report.failures
    assert {(c.kind, c.repo_id) for c in report.changes} == {
        ("remove_access", live.app),
        ("take_repository", fork.first),
    }
    fork.assert_closed()
    assert fork.alice.clones(live.docs)
    assert not fork.access.sweep().changes


@pytest.mark.parametrize("kind", ["inactive", "organization"])
def test_a_transfer_that_waits_does_not_keep_the_fork(
    live: Live, fork: Fork, kind: str
) -> None:
    """For an account that cannot act, and for an organization that the forge's own
    account is no owner of. Both are as they were after it."""
    to = fork.transfers_to(kind)
    path = f"/orgs/{to}/members" if kind == "organization" else f"/users/{to}"
    before = live.api("GET", path).json()

    report = fork.access.sweep()

    assert report.complete, report.failures
    assert fork.first in [c.repo_id for c in report.changes]
    fork.assert_closed(but=to if kind == "organization" else "")
    assert live.api("GET", path).json() == before


def test_a_fork_that_cannot_be_taken_receives_nothing_new(
    live: Live, fork: Fork
) -> None:
    """Its transfer waits for an account that was deleted: Forgejo has no call to end
    it, and refuses another one. The pass says so each time."""
    assert fork.follows()
    fork.transfers_to("deleted")

    for _ in range(2):
        report = fork.access.sweep()
        assert not report.complete
        assert fork.name.partition("/")[0] == fork.alice.username
        assert not fork.follows()
        fork.first = fork.name
        opened = fork.owner("PATCH", "/pulls/1", json={"state": "open"})
        proposal = {"title": "again", "head": f"{live.org}:main", "base": "main"}
        assert not opened.ok and not fork.owner("POST", "/pulls", json=proposal).ok


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(requests.ReadTimeout("no answer in time"), id="no answer"),
        pytest.param(SourceControlError("error", status=500), id="refused"),
    ],
)
def test_a_take_that_fails_once_shuts_the_way_in_and_deletes_nothing(
    live: Live, fork: Fork, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    """The person is still the owner: the proposal is closed, not deleted, and the next
    pass takes the repository."""
    assert fork.follows()

    def fails(repo_id: str, to: str) -> None:
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(fork.access.adapter, "_transfer", fails)
        assert not fork.access.sweep().complete
    assert fork.name.partition("/")[0] == fork.alice.username
    assert live.api("GET", f"/repos/{fork.name}/pulls/1").json()["state"] == "closed"
    assert not fork.follows()

    report = fork.access.sweep()

    assert report.complete, report.failures
    fork.assert_closed()
    assert live.api("GET", f"/repos/{fork.name}/pulls/1").ok


def test_a_take_that_fails_closes_the_proposal_of_an_author_who_is_gone(
    live: Live, fork: Fork, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner blocked the forge's own account: Forgejo 11 closes no proposal for it
    then. One has an author who was deleted, and one call gets no answer."""
    friend, adapter = f"friend-{live.run}", fork.access.adapter
    assert isinstance(adapter, ForgejoAdapter)
    own = live.api("GET", "/user").json()["login"]
    as_friend = {"headers": {"Sudo": friend}}
    reads = f"/repos/{live.app}/collaborators/{friend}"
    assert live.api("PUT", reads, json={"permission": "read"}).ok
    branch = {"new_branch_name": "second", "old_branch_name": "main"}
    assert fork.owner("POST", "/branches", json=branch).ok
    proposal = {"title": "2", "head": f"{live.org}:main", "base": "second"}
    path = f"/repos/{fork.first}/pulls"
    assert live.api("POST", path, json=proposal, **as_friend).status_code == 201
    assert live.api("DELETE", reads).ok
    assert live.api("DELETE", f"/admin/users/{friend}").status_code == 204
    as_alice = {"headers": {"Sudo": fork.alice.username}}
    assert live.api("PUT", f"/user/block/{own}", **as_alice).ok
    real = adapter._request
    lost: list[str] = []

    def request(method: str, path: str, **sent: Any) -> Any:
        if method == "POST" and path.endswith("/transfer"):
            raise SourceControlError("error", status=500)
        if method == "PATCH" and "/pulls/" in path and not lost:
            lost.append(path)
            raise requests.ReadTimeout("no answer in time")
        return real(method, path, **sent)

    with monkeypatch.context() as patch:
        patch.setattr(adapter, "_request", request)
        assert not fork.access.sweep().complete

    assert lost and fork.name.partition("/")[0] == fork.alice.username
    for number in (1, 2):
        found = live.api("GET", f"/repos/{fork.name}/pulls/{number}").json()
        assert found["state"] == "closed"
    assert live.api("GET", "/user/list_blocked", **as_alice).json()
    assert not fork.follows()
    report = fork.access.sweep()
    assert report.complete, report.failures
    fork.assert_closed()


def test_an_empty_repository_and_a_mirror_are_taken(live: Live) -> None:
    """A person has them from a time when they could make them. Forgejo has no list of
    proposals for these (404). Some have the names of parts of its API."""
    access = live.by_request()
    alice = Person(live, "alice")
    alice.may(READS, live.docs)
    alice.starts(live.docs)
    own = alice.username
    names: dict[str, int] = {}
    for name in ("empty", "branches", "pulls", "merge"):
        made = live.api("POST", f"/admin/users/{own}/repos", json={"name": name})
        assert made.status_code == 201, made.text
        names[f"{own}/{name}"] = made.json()["id"]
    source = {
        "clone_addr": f"{_SEEN_BY_ITSELF}/{live.docs}.git",
        "auth_token": live.session.headers["Authorization"].split()[1],
        "service": "git",
        "repo_owner": own,
        "repo_name": "branches-mirror",
        "mirror": True,
        "private": True,
    }
    mirror = live.api("POST", "/repos/migrate", json=source)
    if mirror.status_code == 422 and "disallowed" in mirror.text:
        source = {}  # a forge without FORGEJO__migrations__ALLOW_LOCALNETWORKS
    else:
        assert mirror.status_code == 201, mirror.text
        names[f"{own}/branches-mirror"] = mirror.json()["id"]
    try:
        report = access.sweep()

        assert report.complete, report.failures
        taken = {(c.kind, c.repo_id, c.username) for c in report.changes}
        assert taken == {("take_repository", name, own) for name in names}
        for number in names.values():
            now = live.api("GET", f"/repositories/{number}").json()
            assert now["owner"]["login"] != own
            assert now["name"].endswith(f"-{number}")
            assert not now["mirror"] or now["mirror_interval"] == "0s"
        again = access.sweep()
        assert again.complete and not again.changes, again.failures
        if not source:
            pytest.skip("this forge makes no mirror of itself (ALLOW_LOCALNETWORKS)")
    finally:
        for number in names.values():
            now = live.api("GET", f"/repositories/{number}").json()
            live.api("DELETE", f"/repos/{now['full_name']}")


def test_a_fork_that_its_owner_changes_all_the_time_is_taken(
    live: Live, fork: Fork
) -> None:
    """Webhooks that come and go, and a new name again and again: each one is a 404 for
    a call of the sweep."""
    done, turns = threading.Event(), [0, 0]

    def hooks() -> None:
        while not done.is_set():
            made = fork.webhook()
            if made.ok:
                fork.owner("DELETE", f"/hooks/{made.json()['id']}")
                turns[0] += 1

    def names() -> None:
        while not done.is_set():
            found = fork.ask("GET", f"/repositories/{fork.number}")
            if found.ok:
                part = ("n", "branches", "pulls")[turns[1] % 3]
                new = {"name": f"{part}{turns[1]}"}
                fork.ask("PATCH", f"/repos/{found.json()['full_name']}", json=new)
                turns[1] += 1

    others = [threading.Thread(target=one) for one in (hooks, hooks, names)]
    for one in others:
        one.start()
    try:
        until(lambda: min(turns) > 2)
        report = fork.access.sweep()
    finally:
        done.set()
        for one in others:
            one.join(60)
    # Taken, or said not to be: never a pass that is complete without it.
    taken = [c.repo_id for c in report.changes if c.kind == "take_repository"]
    assert bool(taken) == report.complete, report.failures
    if not taken:
        assert fork.access.sweep().complete
    fork.assert_closed()


def test_an_engine_that_starts_finishes_what_another_one_took(
    live: Live, fork: Fork, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = fork.access.adapter

    def stops(repo_id: str) -> bool:
        raise ConnectionError("the engine stopped")

    with monkeypatch.context() as patch:
        patch.setattr(adapter, "_close", stops)
        assert not fork.access.sweep().complete
    assert fork.name.endswith(f"-{fork.number}-taking")
    assert live.api("GET", f"/repos/{fork.name}/hooks").json()

    other = live.by_request()  # it knows nothing of the first one
    report = other.sweep()

    assert report.complete, report.failures
    assert [c.kind for c in report.changes] == ["take_repository"]
    fork.assert_closed()


def test_a_forge_or_an_iam_that_does_not_answer_takes_nothing(
    live: Live, monkeypatch
) -> None:
    alice = Person(live, "alice")
    policy = alice.may(WRITES, live.app)
    alice.starts(live.app)
    account = str(live.api("GET", f"/users/{alice.username}").json()["id"])
    until(lambda: account in live.access._settled)

    def fails(*_args: Any, **_kwargs: Any) -> Any:
        raise ConnectionError("no answer")

    with monkeypatch.context() as patch:
        patch.setattr(live.engine.services.iam, "authorization_revision", fails)
        alice.loses(policy)
        time.sleep(4)
        assert not live.access.sweep().complete
        assert alice.clones(live.app)
    with monkeypatch.context() as patch:
        patch.setattr(live.access.adapter, "_base_url", "http://127.0.0.1:9")
        assert not live.access.sweep().complete
    until(lambda: not alice.clones(live.app))
