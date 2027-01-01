"""The default forge follows IAM when a right ends (``forge_access.py``), on a real IAM
and the in-memory forge. The rule of every read: an error decides nothing."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from typing import Any, cast

import pytest
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.iam.names import PLATFORM, encode_segment
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam
from naas_abi_core.services.iam.tests.iam_harness import (
    IAMHarness,
    statement,
    workspace,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.forge_access import (
    LOWER,
    NO_RIGHT,
    READ_ONLY,
    REMOVE,
    REMOVED,
    REVOKE,
    SUSPENDED,
    TAKE,
    UNUSED,
    ForgeAccess,
)
from naas_abi_core.services.source_control.forge_access_host import (
    ForgeAccessHost,
    ForgeAccessSettings,
)
from naas_abi_core.services.source_control.ontologies.modules.SourceControlEventOntology import (
    GitTokenRevoked,
    RepoChange,
)
from naas_abi_core.services.source_control.repo_access import (
    access_to_all,
    repository_access,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    Collaborator,
    ForgeUser,
    Repo,
    RepoNotFoundError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

APP, DOCS = "acme/app", "acme/docs"
READS = ["source_control:List*", "source_control:Get*"]
WRITES = [*READS, "source_control:UpsertFile"]


def repo_name(repo_id: str) -> str:
    return f"{PLATFORM}source_control:repo/{encode_segment(repo_id)}"


class Forge(InMemoryAdapter):
    """The in-memory forge, with teams, accounts that ABI did not make, accounts
    without a binding, and calls that fail (``broken``: method names)."""

    def __init__(self) -> None:
        super().__init__()
        self.teams: dict[str, dict[str, str]] = {}  # team -> repository -> access
        self.members: dict[str, set[str]] = {}  # team -> usernames
        # Where a team gives another access on the code than in another part.
        self.code: dict[str, dict[str, str]] = {}
        self.unbound: dict[str, str] = {}  # username -> email
        self.broken: set[str] = set()
        self.half: set[str] = set()  # the ids of what was taken and not closed
        self.calls: list[str] = []
        self.before: dict[str, Callable[[], None]] = {}

    def _call(self, method: str) -> None:
        self.calls.append(method)
        if method in self.before:
            self.before.pop(method)()
        if method in self.broken:
            raise ConnectionError("the forge does not answer")

    def list_repos(self):
        self._call("list_repos")
        return super().list_repos()

    def list_forge_users(self) -> list[ForgeUser]:
        self._call("list_forge_users")
        return super().list_forge_users() + [
            ForgeUser(name, email=email) for name, email in self.unbound.items()
        ]

    def list_collaborators(self, *, repo_id: str) -> list[Collaborator]:
        self._call("list_collaborators")
        self._call(f"list_collaborators {repo_id}")
        held = {c.username: c for c in super().list_collaborators(repo_id=repo_id)}
        for team, repos in self.teams.items():
            for name in self.members.get(team, ()) if repo_id in repos else ():
                own = held.get(
                    name,
                    Collaborator(
                        name, repos[repo_id], user_id=self._users.get(name, "")
                    ),
                )
                best = max(own.permission, repos[repo_id], key=["read", "write"].index)
                code = max(
                    # What a user has as a collaborator is on the code.
                    own.code if own.teams or name not in held else own.permission,
                    self.code.get(team, {}).get(repo_id, repos[repo_id]),
                    key=["", "read", "write"].index,
                )
                held[name] = replace(
                    own, permission=best, teams=(*own.teams, team), code=code
                )
        return list(held.values())

    def add_collaborator(self, **kwargs) -> None:
        self._call("add_collaborator")
        super().add_collaborator(**kwargs)

    def remove_collaborator(self, *, repo_id: str, username: str) -> None:
        self._call("remove_collaborator")
        super().remove_collaborator(repo_id=repo_id, username=username)

    def leave_teams(self, *, repo_id: str, username: str) -> None:
        self._call("leave_teams")
        for team, repos in self.teams.items():
            if repo_id in repos:
                self.members[team].discard(username)
        self._call("left_teams")

    def list_git_tokens(self, **kwargs) -> list[str]:
        self._call("list_git_tokens")
        return super().list_git_tokens(**kwargs)

    def revoke_git_token(self, **kwargs) -> bool:
        self._call("revoke_git_token")
        return super().revoke_git_token(**kwargs)

    def take_repo(self, *, repo: Repo) -> str:
        self._call("take_repo")
        return super().take_repo(repo=repo)

    def half_taken(self, *, repos: Sequence[Repo]) -> list[Repo]:
        self._call("half_taken")
        return [repo for repo in repos if repo.id in self.half]

    def rename(self, old: str, new: str) -> None:
        """The account ``old`` has the name ``new`` from now on, everywhere."""
        principal = self._owners.pop(old)
        self._owners[new], self._forge_users[principal] = principal, new
        self._users[new] = self._users.pop(old)
        self._git_tokens[new] = self._git_tokens.pop(old, {})
        for repo in self._repos.values():
            held = repo.get("collaborators", {})
            if old in held:
                held[new] = held.pop(old)

    @contextmanager
    def name_held(self, user: ForgeUser) -> Iterator[str]:
        self._call("name_held")
        names = {number: name for name, number in self._users.items()}
        yield names.get(user.id, user.username)

    def access(self, repo_id: str, username: str) -> str | None:
        """What the user may do on the forge now, however they have it."""
        broken, self.broken = self.broken, set()
        try:
            held = {
                c.username: c.permission
                for c in self.list_collaborators(repo_id=repo_id)
            }
        finally:
            self.broken = broken
        return held.get(username)


class Events:
    def __init__(self) -> None:
        self.published: list[Any] = []

    def emit(self, event: Any) -> None:
        self.published.append(event)


class Uses:
    def __init__(self, *names: str, ready: bool = True) -> None:
        self.names = set(names)
        self.is_ready = ready
        self.fails = False

    def ready(self) -> bool:
        return self.is_ready

    def held_git_tokens(self) -> Iterable[str]:
        if self.fails:
            raise ConnectionError("no answer")
        return set(self.names)


class World:
    def __init__(self) -> None:
        self.iam = contract_iam()
        self.h = IAMHarness(self.iam)
        self.forge = Forge()
        self.events = Events()
        self.service = SourceControlService(self.forge)
        self.service.set_services(
            IEngine.Services(iam=self.iam, events=cast(Any, self.events))
        )
        with as_service_account("api"):
            for repo_id in (APP, DOCS):
                owner, name = repo_id.split("/")
                self.service.ensure_repo(owner=owner, name=name)
        self.events.published.clear()
        self.now = 0.0
        self.uses = Uses()
        self.access = self.new_access()

    def new_access(self) -> ForgeAccess:
        access = ForgeAccess(
            self.service, self.iam, grace_seconds=900, clock=lambda: self.now
        )
        access.add_uses("sandboxes", self.uses)
        return access

    def person(self, name: str, *, nexus: bool = False, **profile):
        """A person with a forge user of their own, as a first clone makes it."""
        record = (
            self.h.nexus_user(f"user-{name}", **profile)
            if nexus
            else self.h.user(name, **profile)
        )
        self.forge.ensure_user(
            external_id=self.iam.user_name(record),
            email=f"{name}@example.com",
            username=name,
        )
        return record

    def may(self, record, actions: list[str], *repos: str):
        return self.h.grant(
            record.id, statement("Allow", actions, [repo_name(r) for r in repos])
        )

    def lose(self, policy, record) -> None:
        self.h.admin("detach_policy", policy.id, record.id)

    def gives(self, username: str, access: str, *repos: str) -> None:
        for repo_id in repos:
            InMemoryAdapter.add_collaborator(
                self.forge, repo_id=repo_id, username=username, permission=access
            )

    def token(self, username: str) -> str:
        return self.forge.mint_revocable_git_token(user_id=username).name

    def tokens(self, username: str) -> list[str]:
        return self.forge.git_token_names(username)


@pytest.fixture
def w() -> World:
    return World()


def kinds(report) -> list[tuple[str, str, str]]:
    return [(c.kind, c.username, c.reason) for c in report.changes]


# -- access -----------------------------------------------------------------------------


def test_what_iam_gives_stays(w: World) -> None:
    alice = w.person("alice")
    w.may(alice, WRITES, APP)
    w.may(alice, READS, DOCS)
    w.gives("alice", "write", APP)
    w.gives("alice", "read", DOCS)
    w.uses.names = {w.token("alice")}

    report = w.access.sweep()

    assert report.complete and not report.changes
    assert (w.forge.access(APP, "alice"), w.forge.access(DOCS, "alice")) == (
        "write",
        "read",
    )
    assert len(w.tokens("alice")) == 1


@pytest.mark.parametrize("nexus", [False, True])
def test_a_lost_right_ends_the_access_and_the_tokens(w: World, nexus: bool) -> None:
    alice = w.person("alice", nexus=nexus)
    policy = w.may(alice, WRITES, APP)
    w.gives("alice", "write", APP)
    name = w.token("alice")
    w.uses.names = {name}
    assert not w.access.sweep().changes

    w.lose(policy, alice)
    report = w.access.check()

    assert kinds(report) == [
        (REMOVE, "alice", NO_RIGHT),
        (REVOKE, "alice", NO_RIGHT),
    ]
    assert w.forge.access(APP, "alice") is None
    assert w.tokens("alice") == []
    change, revoked = w.events.published
    assert isinstance(change, RepoChange) and isinstance(revoked, GitTokenRevoked)
    person = w.iam.user_name(alice)
    assert (change.operation, change.repo_id, change.collaborator) == (
        "remove_collaborator",
        APP,
        "alice",
    )
    assert (change.person, change.reason) == (person, NO_RIGHT)
    assert (revoked.person, revoked.reason) == (person, NO_RIGHT)
    assert (revoked.repo_id, revoked.token_name) == (APP, name)


def test_write_that_becomes_read_is_read_only(w: World) -> None:
    alice = w.person("alice")
    policy = w.may(alice, WRITES, APP)
    w.gives("alice", "write", APP)
    w.uses.names = {w.token("alice")}
    w.access.sweep()

    w.may(alice, READS, APP)
    w.lose(policy, alice)
    report = w.access.check()

    assert kinds(report) == [(LOWER, "alice", READ_ONLY)]
    assert w.forge.access(APP, "alice") == "read"
    assert len(w.tokens("alice")) == 1
    (change,) = w.events.published
    assert (change.operation, change.permission) == ("add_collaborator", "read")


def test_a_right_on_another_repository_keeps_the_tokens(w: World) -> None:
    alice = w.person("alice")
    policy = w.may(alice, WRITES, APP)
    w.may(alice, READS, DOCS)
    w.gives("alice", "write", APP)
    w.gives("alice", "read", DOCS)
    w.uses.names = {w.token("alice")}
    w.access.sweep()

    w.lose(policy, alice)

    assert kinds(w.access.check()) == [(REMOVE, "alice", NO_RIGHT)]
    assert w.forge.access(DOCS, "alice") == "read"
    assert len(w.tokens("alice")) == 1


@pytest.mark.parametrize(
    ("call", "reason"),
    [("suspend_principal", SUSPENDED), ("delete_principal", REMOVED)],
)
def test_a_person_who_is_suspended_or_removed_loses_all(
    w: World, call: str, reason: str
) -> None:
    alice = w.person("alice")
    w.may(alice, WRITES, APP, DOCS)
    w.gives("alice", "write", APP, DOCS)
    w.uses.names = {w.token("alice"), w.token("alice")}
    w.access.sweep()

    w.h.admin(call, alice.id)
    report = w.access.check()

    assert report.counts() == {REMOVE: 2, LOWER: 0, REVOKE: 2, TAKE: 0}
    assert {c.reason for c in report.changes} == {reason}
    assert w.forge.access(APP, "alice") is w.forge.access(DOCS, "alice") is None
    assert w.tokens("alice") == []


def test_access_given_by_hand_ends_and_an_account_made_by_hand_stays(w: World) -> None:
    w.person("alice")
    w.gives("alice", "admin", APP)
    w.gives("human", "write", APP)  # not in ``list_forge_users``
    kept = w.token("human")

    report = w.access.sweep()

    assert kinds(report) == [(REMOVE, "alice", NO_RIGHT)]
    assert w.forge.access(APP, "human") == "write"
    assert w.tokens("human") == [kept]


def test_admin_on_the_forge_becomes_what_iam_gives(w: World) -> None:
    w.may(w.person("alice"), WRITES, APP)
    w.gives("alice", "admin", APP)

    (change,) = w.access.sweep().changes

    assert (change.kind, change.before, change.after) == (LOWER, "admin", "write")
    assert w.forge.access(APP, "alice") == "write"


def test_access_through_a_team_ends_and_the_other_repositories_stay_open(
    w: World,
) -> None:
    w.may(w.person("alice"), WRITES, DOCS)
    w.forge.teams = {"devs": {APP: "write", DOCS: "write"}}
    w.forge.members = {"devs": {"alice", "human"}}

    report = w.access.sweep()

    assert kinds(report) == [(REMOVE, "alice", NO_RIGHT)]
    assert w.forge.access(APP, "alice") is None
    assert w.forge.access(DOCS, "alice") == "write"
    assert w.forge.members["devs"] == {"human"}


def test_a_team_that_lets_a_reader_write_is_left(w: World) -> None:
    """The clone gave ``read``, and a team gives more."""
    w.may(w.person("alice"), READS, APP)
    w.gives("alice", "read", APP)
    w.forge.teams = {"devs": {APP: "write"}}
    w.forge.members = {"devs": {"alice"}}

    assert kinds(w.access.sweep()) == [(LOWER, "alice", READ_ONLY)]
    assert w.forge.access(APP, "alice") == "read"
    assert w.forge.members["devs"] == set()


def test_each_access_that_ends_with_a_team_is_recorded(w: World) -> None:
    alice = w.person("alice")
    web = "acme/web"
    with as_service_account("api"):
        w.service.ensure_repo(owner="acme", name="web")
    w.may(alice, READS, web)
    # The teams open more: DOCS too, and one team is left only because of the other.
    w.forge.teams = {
        "devs": {APP: "write", DOCS: "write"},
        "docs": {DOCS: "read", web: "write"},
    }
    w.forge.members = {"devs": {"alice"}, "docs": {"alice"}}
    w.events.published.clear()

    report = w.access.sweep()

    found = {(c.kind, c.repo_id, c.reason) for c in report.changes}
    assert found == {
        (REMOVE, APP, NO_RIGHT),
        (REMOVE, DOCS, NO_RIGHT),
        (LOWER, web, READ_ONLY),
    }
    assert len(report.changes) == 3
    recorded = [e for e in w.events.published if e.reason]
    assert {(e.repo_id, e.permission) for e in recorded} == {
        (APP, None),
        (DOCS, None),
        (web, "read"),
    }
    assert len(recorded) == 3
    assert w.forge.access(web, "alice") == "read"
    assert w.forge.access(DOCS, "alice") is None


@pytest.mark.parametrize("access", ["read", None])
@pytest.mark.parametrize(
    "broken", ["add_collaborator", "remove_collaborator", "leave_teams", "left_teams"]
)
def test_a_change_that_fails_in_the_middle_is_finished_and_recorded_once(
    w: World, access: str | None, broken: str
) -> None:
    """Never less than what IAM gives, and one record of what was taken, also when the
    forge did it and its answer was lost (``left_teams``)."""
    alice = w.person("alice")
    if access:
        w.may(alice, READS, APP)
    w.gives("alice", "write", APP)
    w.forge.teams = {"devs": {APP: "write"}}
    w.forge.members = {"devs": {"alice"}}
    w.uses.names = {w.token("alice")}
    w.forge.broken = {broken}

    first = w.access.sweep()

    if access:
        assert w.forge.access(APP, "alice") in ("read", "write")
    w.forge.broken = set()
    second = w.access.check()
    assert w.forge.access(APP, "alice") == access
    made = [c for c in first.changes + second.changes if c.repo_id == APP]
    made = [c for c in made if c.kind != REVOKE]
    assert [(c.before, c.after) for c in made] == [("write", access or "")]
    recorded = [e for e in w.events.published if isinstance(e, RepoChange)]
    assert [(e.repo_id, e.permission) for e in recorded] == [(APP, access)]
    assert not [c for c in w.access.sweep().changes if c.kind != REVOKE]


def test_a_removal_that_failed_is_not_recorded_when_the_right_is_back(w: World) -> None:
    alice = w.person("alice")
    w.gives("alice", "write", APP)
    w.uses.names = {w.token("alice")}
    w.forge.broken = {"remove_collaborator", "revoke_git_token"}
    w.access.sweep()
    w.may(alice, WRITES, APP)
    w.forge.broken = set()

    assert not w.access.sweep().changes
    assert not w.events.published
    assert w.forge.access(APP, "alice") == "write"


def test_a_team_that_is_left_keeps_what_a_provider_group_may_give(w: World) -> None:
    w.person("alice")
    sales = w.h.group("sales")
    w.may(sales, WRITES, DOCS)
    w.h.admin("map_idp_group", "https://idp.example", "sales-team", sales.id)
    w.forge.teams = {"devs": {APP: "write", DOCS: "write"}}
    w.forge.members = {"devs": {"alice"}}

    report = w.access.sweep()

    assert kinds(report) == [(REMOVE, "alice", NO_RIGHT)]
    assert report.undecided == [f"alice on {DOCS}"]
    assert w.forge.access(APP, "alice") is None
    assert w.forge.access(DOCS, "alice") == "write"


@pytest.mark.parametrize("on_code", ["", "read"])
@pytest.mark.parametrize("iam_gives", [None, "read"])
def test_a_right_that_is_only_possible_gives_nothing_new(
    w: World, on_code: str, iam_gives: str | None
) -> None:
    """The team gives ``write`` on the issues, and less on the code."""
    alice = w.person("alice")
    sales = w.h.group("sales")
    w.may(sales, WRITES, DOCS)
    w.h.admin("map_idp_group", "https://idp.example", "sales-team", sales.id)
    if iam_gives:
        w.may(alice, READS, DOCS)
    w.forge.teams = {"devs": {APP: "write", DOCS: "write"}}
    w.forge.code = {"devs": {DOCS: on_code}}
    w.forge.members = {"devs": {"alice"}}

    report = w.access.sweep()

    assert not report.failures
    assert w.forge.access(APP, "alice") is None
    assert (w.forge.access(DOCS, "alice") or "") == (iam_gives or on_code)


def test_a_right_that_comes_back_while_the_organization_is_read_stays(w: World) -> None:
    alice = w.person("alice")
    w.may(alice, READS, DOCS)
    w.forge.teams = {"devs": {APP: "write", DOCS: "write"}}
    w.forge.members = {"devs": {"alice"}}
    w.access.sweep(dry_run=True)

    def read_again() -> None:  # the second read of DOCS is for the team
        w.forge.before[f"list_collaborators {DOCS}"] = lambda: w.may(alice, WRITES, APP)

    w.forge.before[f"list_collaborators {APP}"] = read_again
    report = w.access.sweep()

    assert [c.repo_id for c in report.changes if c.repo_id == APP] == []
    assert any("IAM changed" in failure for failure in report.failures)
    assert w.forge.access(APP, "alice") == "write"


@pytest.mark.parametrize("rights", [READS, None])
def test_a_repository_name_that_no_caller_may_use_is_swept_too(
    w: World, rights: list[str] | None
) -> None:
    """``.profile`` is a repository of the forge that ABI's own calls refuse."""
    alice, profile = w.person("alice"), "acme/.profile"
    InMemoryAdapter.ensure_repo(w.forge, owner="acme", name=".profile")
    if rights:
        w.may(alice, rights, profile)
    w.gives("alice", "write", profile)

    report = w.access.sweep()

    assert report.complete
    assert [(c.repo_id, c.after) for c in report.changes] == [
        (profile, "read" if rights else "")
    ]
    assert w.forge.access(profile, "alice") == ("read" if rights else None)


def test_an_account_without_a_binding_is_the_person_with_its_email(w: World) -> None:
    alice = w.h.user("alice", email="Alice@Example.com")
    policy = w.may(alice, WRITES, APP)
    w.forge.unbound = {"alice": "alice@example.com", "old": "gone@example.com"}
    w.gives("alice", "write", APP)
    w.gives("old", "write", APP)

    assert kinds(w.access.sweep()) == [(REMOVE, "old", NO_RIGHT)]
    assert w.forge.access(APP, "alice") == "write"

    w.lose(policy, alice)
    assert kinds(w.access.check()) == [(REMOVE, "alice", NO_RIGHT)]


@pytest.mark.parametrize("nexus", [False, True])
def test_an_account_named_as_its_principal_is_not_found_by_its_email(
    w: World, nexus: bool
) -> None:
    """The forge does not tell a binding to ``usr_1`` from the name ``usr_1``. The email
    is a colleague's, who has the right."""
    carol = w.h.user("carol", email="carol@example.com")
    w.may(carol, WRITES, APP)
    alice = w.h.nexus_user("user-alice") if nexus else w.h.user("alice")
    w.may(alice, WRITES, APP)
    name = w.iam.user_name(alice)
    w.forge.unbound = {name: "carol@example.com"}
    w.gives(name, "write", APP)
    w.uses.names = {w.token(name)}
    assert not w.access.sweep().changes

    w.h.admin("suspend_principal", alice.id)

    assert kinds(w.access.check()) == [
        (REMOVE, name, SUSPENDED),
        (REVOKE, name, SUSPENDED),
    ]
    assert w.forge.access(APP, name) is None and w.tokens(name) == []


def test_a_right_that_a_provider_group_may_give_is_kept(w: World) -> None:
    w.person("alice")
    sales = w.h.group("sales")
    w.may(sales, WRITES, APP)
    w.h.admin("map_idp_group", "https://idp.example", "sales-team", sales.id)
    w.gives("alice", "write", APP, DOCS)
    name = w.token("alice")
    w.uses.names = {name}

    report = w.access.sweep()

    # The group opens APP, not DOCS.
    assert kinds(report) == [(REMOVE, "alice", NO_RIGHT)]
    assert report.undecided == [f"alice on {APP}"]
    assert w.forge.access(APP, "alice") == "write"
    assert w.tokens("alice") == [name]


def test_one_question_gives_the_access_that_each_clone_gives(w: World) -> None:
    alice = w.h.user("alice")
    w.may(alice, WRITES, APP)
    w.may(alice, ["source_control:ListContents"], DOCS)
    with w.h.as_(alice):
        found = access_to_all(w.iam, [APP, DOCS, "acme/none"])
        assert found == {APP: "write", DOCS: "read"}
        for repo_id in (APP, DOCS, "acme/none"):
            assert repository_access(w.iam, repo_id) == found.get(repo_id)


@pytest.mark.parametrize("name", ["acme", "usr"])
def test_an_account_of_abi_with_a_persons_name_is_not_that_person(
    w: World, name: str
) -> None:
    """Who may make a service account gives and takes nothing by the name of it: the
    account on the forge without a binding stays the person's with its email."""
    dana = w.h.user("dana", email="dana@example.com")
    w.may(dana, WRITES, APP)
    w.forge.unbound = {name: "dana@example.com", f"{name}-2": "gone@example.com"}
    w.gives(name, "write", APP)
    w.gives(f"{name}-2", "write", APP)
    for account in (name, f"{name}-2"):
        made = w.h.admin("create_service_account", account)
        w.may(made, WRITES, DOCS)
    w.may(made, WRITES, APP)

    assert kinds(w.access.sweep()) == [(REMOVE, f"{name}-2", NO_RIGHT)]
    assert w.forge.access(APP, name) == "write"


# -- a person who changes the name of their account -------------------------------------


@pytest.mark.parametrize("when", [f"list_collaborators {APP}", "name_held"])
def test_a_person_who_renames_their_account_during_the_pass_loses_the_access(
    w: World, when: str
) -> None:
    alice = w.person("alice")
    policy = w.may(alice, WRITES, APP)
    w.gives("alice", "write", APP)
    w.uses.names = {w.token("alice")}
    w.access.sweep()
    w.lose(policy, alice)
    w.forge.before[when] = lambda: w.forge.rename("alice", "alice2")

    report = w.access.check()

    assert report.complete
    assert [(c.kind, c.reason) for c in report.changes] == [
        (REMOVE, NO_RIGHT),
        (REVOKE, NO_RIGHT),
    ]
    assert w.forge.access(APP, "alice2") is None
    assert w.tokens("alice2") == []


def test_a_name_that_another_person_has_now_takes_nothing_from_them(w: World) -> None:
    """Alice lost her right and frees her name, and Bob takes it."""
    alice, bob = w.person("alice"), w.person("bob")
    policy = w.may(alice, WRITES, APP)
    w.may(bob, WRITES, APP)
    w.gives("alice", "write", APP)
    w.gives("bob", "write", APP)
    w.uses.names = {w.token("alice"), w.token("bob")}
    w.access.sweep()
    w.lose(policy, alice)

    def swap() -> None:
        w.forge.rename("alice", "alice2")
        w.forge.rename("bob", "alice")

    w.forge.before["name_held"] = swap
    w.access.check()

    assert w.forge.access(APP, "alice2") is None and w.tokens("alice2") == []
    assert w.forge.access(APP, "alice") == "write" and len(w.tokens("alice")) == 1


# -- a repository that a person owns ----------------------------------------------------


def _fork(w: World, owner: str = "alice") -> str:
    InMemoryAdapter.ensure_repo(w.forge, owner=owner, name="app")
    return f"{owner}/app"


@pytest.mark.parametrize("right", [True, False])
def test_a_fork_is_taken_from_its_owner(w: World, right: bool) -> None:
    """Also while the person has the right to the repository it came from: IAM gives them
    none to the fork, which goes on receiving the commits after that right ended."""
    alice = w.person("alice")
    if right:
        w.may(alice, READS, APP)
    fork = _fork(w)
    w.person("bob")
    w.gives("bob", "write", fork)

    report = w.access.sweep()

    (change,) = report.changes
    assert report.complete
    assert (change.kind, change.username, change.repo_id) == (TAKE, "alice", fork)
    assert (change.before, change.after, change.reason) == ("owner", "", NO_RIGHT)
    assert {r.owner for r in w.forge.list_repos()} == {"acme", "in-memory"}
    (event,) = w.events.published
    assert (event.operation, event.repo_id, event.collaborator) == (
        "take_repository",
        fork,
        "alice",
    )
    assert (event.person, event.reason) == (w.iam.user_name(alice), NO_RIGHT)
    assert not w.access.sweep().changes


def test_a_repository_that_iam_gives_its_owner_stays(w: World) -> None:
    alice = w.person("alice")
    fork = _fork(w)
    policy = w.may(alice, WRITES, fork)
    assert not w.access.sweep().changes
    w.lose(policy, alice)
    assert [c.kind for c in w.access.sweep().changes] == [TAKE]


def test_a_repository_of_a_person_that_a_container_holds_is_reported(w: World) -> None:
    """Other people use it by its name, so an administrator decides."""
    w.person("alice")
    fork = _fork(w)
    with as_service_account("api"):
        w.iam.put_placement("source_control", encode_segment(fork), workspace())

    report = w.access.sweep()

    assert report.complete and not report.changes
    assert report.owned == [f"alice owns {fork}"]
    assert "take_repo" not in w.forge.calls


def test_a_repository_of_an_account_that_abi_did_not_make_stays(w: World) -> None:
    _fork(w, "human")
    assert not w.access.sweep().changes


def test_a_repository_that_could_not_be_taken_is_tried_again(w: World) -> None:
    w.person("alice")
    _fork(w)
    w.forge.broken = {"take_repo"}
    first = w.access.sweep()
    assert not first.complete and not first.changes
    w.forge.broken = set()
    assert [c.kind for c in w.access.sweep().changes] == [TAKE]


def test_a_repository_that_was_taken_but_not_closed_is_finished(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new owner is there, then the forge stops: the pass does not find it by its
    owner any more."""
    w.person("alice")
    _fork(w)
    calls: list[str] = []

    def take(*, repo: Repo) -> str:
        calls.append(repo.id)
        if len(calls) == 1:
            InMemoryAdapter.take_repo(w.forge, repo=repo)
            raise ConnectionError("no answer")
        return "in-memory/app"

    monkeypatch.setattr(w.forge, "take_repo", take)
    assert not w.access.sweep().complete
    assert [c.kind for c in w.access.sweep().changes] == [TAKE]
    assert len(set(calls)) == 1 and len(calls) == 2
    assert not w.access.sweep().changes and len(calls) == 2


def test_a_fork_is_taken_as_soon_as_a_right_ends(w: World) -> None:
    """Not only at the next sweep of each repository."""
    alice = w.person("alice")
    policy = w.may(alice, READS, APP)
    w.may(alice, READS, DOCS)
    w.access.sweep()
    fork = _fork(w)
    w.lose(policy, alice)
    assert (TAKE, fork) in [(c.kind, c.repo_id) for c in w.access.check().changes]


def test_a_take_that_took_nothing_is_a_failure(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An adapter that calls the repository gone, while the forge still shows it."""
    w.person("alice")
    fork = _fork(w)

    def gone(*, repo: Repo) -> str:
        raise RepoNotFoundError("not found")

    with monkeypatch.context() as patch:
        patch.setattr(w.forge, "take_repo", gone)
        report = w.access.sweep()
    assert not report.complete and not report.changes
    assert [c.repo_id for c in w.access.sweep().changes] == [fork]


def test_a_repository_that_was_deleted_meanwhile_is_no_failure(w: World) -> None:
    w.person("alice")
    fork = _fork(w)

    def deleted() -> None:
        del w.forge._repos[fork]
        raise RepoNotFoundError("not found")

    w.forge.before["take_repo"] = deleted
    report = w.access.sweep()
    assert report.complete and not report.changes


def test_an_engine_that_starts_finishes_a_take_that_was_cut_off(w: World) -> None:
    """It does not know whose it was: the record names no person."""
    w.person("alice")
    _fork(w)
    (repo,) = [r for r in w.forge.list_repos() if r.owner == "alice"]
    InMemoryAdapter.take_repo(w.forge, repo=repo)
    w.forge.half = {repo.id}
    w.forge.broken = {"half_taken"}
    assert not w.access.sweep().complete
    w.forge.broken = {"take_repo"}
    assert not w.access.sweep().complete
    w.forge.broken = set()

    (change,) = w.access.sweep().changes

    assert (change.kind, change.username, change.person) == (TAKE, "in-memory", "")
    event = w.events.published[-1]
    assert (event.person, event.collaborator) == (None, None)


def test_a_take_that_moved_and_did_not_close_is_a_failure(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The adapter calls the repository gone, and the forge lists it as taken."""
    alice = w.person("alice")
    _fork(w)

    def moved(*, repo: Repo) -> str:
        InMemoryAdapter.take_repo(w.forge, repo=repo)
        w.forge.half = {repo.id}
        raise RepoNotFoundError("not found")

    with monkeypatch.context() as patch:
        patch.setattr(w.forge, "take_repo", moved)
        report = w.access.sweep()
    assert not report.complete and not report.changes

    monkeypatch.setattr(w.forge, "take_repo", lambda *, repo: "in-memory/app")
    (change,) = w.access.sweep().changes
    assert (change.kind, change.person) == (TAKE, w.iam.user_name(alice))


def test_a_take_of_what_was_deleted_ends_when_iam_gives_its_name(w: World) -> None:
    """The take failed, the repository was deleted, and the person has a right to its
    name now: nothing is left to do, and no pass fails for it."""
    alice = w.person("alice")
    fork = _fork(w)
    w.forge.broken = {"take_repo"}
    assert not w.access.sweep().complete
    w.forge.broken = set()
    del w.forge._repos[fork]
    w.may(alice, WRITES, fork)

    first, second = w.access.sweep(), w.access.sweep()

    assert first.complete and second.complete, first.failures
    assert not w.access._taking


@pytest.mark.parametrize("then", ["placed", "possible"])
def test_a_take_that_moved_nothing_is_forgotten(
    w: World, monkeypatch: pytest.MonkeyPatch, then: str
) -> None:
    """It failed, and in the next pass IAM does not say to take the repository. When an
    administrator gives it to the forge's own account later, nobody closes it."""
    w.person("alice")
    fork = _fork(w)
    w.forge.broken = {"take_repo"}
    assert not w.access.sweep().complete
    w.forge.broken = set()
    w.forge.calls.clear()
    real = w.access._rights

    def rights(*args: Any, **kwargs: Any) -> Any:
        return replace(real(*args, **kwargs), possible={fork: "read"})

    with monkeypatch.context() as patch:
        if then == "placed":
            patch.setattr(w.access, "_placed", lambda repo_id: True)
        else:
            patch.setattr(w.access, "_rights", rights)
        w.access.sweep()
    (repo,) = [r for r in w.forge.list_repos() if r.owner == "alice"]
    InMemoryAdapter.take_repo(w.forge, repo=repo)  # by hand

    report = w.access.sweep()

    assert report.complete and not report.changes
    assert "take_repo" not in w.forge.calls


@pytest.mark.parametrize("between", ["dry run", "not read"])
def test_a_take_that_the_forge_ends_late_names_the_person(
    w: World, monkeypatch: pytest.MonkeyPatch, between: str
) -> None:
    """The call was cut off, and the forge moved the repository after the next pass. That
    one decided nothing, so it forgets nothing."""
    alice = w.person("alice")
    fork = _fork(w)
    w.forge.broken = {"take_repo"}
    assert not w.access.sweep().complete
    w.forge.broken = set()

    def fails(*_args: Any, **_kwargs: Any) -> Any:
        raise ConnectionError("no database")

    if between == "dry run":
        policy = w.may(alice, WRITES, fork)
        w.access.sweep(dry_run=True)
        w.lose(policy, alice)
    else:
        with monkeypatch.context() as patch:
            patch.setattr(w.access, "_rights", fails)
            w.access.sweep()
    (repo,) = [r for r in w.forge.list_repos() if r.owner == "alice"]
    InMemoryAdapter.take_repo(w.forge, repo=repo)  # the late end
    monkeypatch.setattr(w.forge, "take_repo", lambda *, repo: "in-memory/app")

    (change,) = w.access.sweep().changes

    assert (change.kind, change.person) == (TAKE, w.iam.user_name(alice))


def test_a_take_that_moved_is_not_forgotten_when_the_list_misses_it(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IAM gives the old name to the person meanwhile. The forge is asked by the id, and
    the record still names the person."""
    alice = w.person("alice")
    fork = _fork(w)

    def moved(*, repo: Repo) -> str:
        InMemoryAdapter.take_repo(w.forge, repo=repo)
        raise ConnectionError("cut off")

    with monkeypatch.context() as patch:
        patch.setattr(w.forge, "take_repo", moved)
        assert not w.access.sweep().complete
    w.may(alice, WRITES, fork)
    every = InMemoryAdapter.list_repos(w.forge)
    (taken,) = [r for r in every if r.owner == "in-memory" and "app" in r.name]
    short = [r for r in every if r.id != taken.id]

    def fails(*, repo: Repo) -> Repo:
        raise ConnectionError("no answer")

    with monkeypatch.context() as patch:
        patch.setattr(w.forge, "list_repos", lambda: short)
        patch.setattr(w.forge, "find_repo", fails)
        assert not w.access.sweep().complete
        patch.setattr(w.forge, "find_repo", lambda *, repo: taken)
        patch.setattr(w.forge, "take_repo", lambda *, repo: "in-memory/app")
        (change,) = w.access.sweep().changes
    assert (change.kind, change.person) == (TAKE, w.iam.user_name(alice))


def test_a_take_is_not_repeated_without_iam_when_the_list_misses_it(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The take failed, the person got the right, and one list of the forge is short."""
    alice = w.person("alice")
    fork = _fork(w)
    w.forge.broken = {"take_repo"}
    assert not w.access.sweep().complete
    w.forge.broken = set()
    w.forge.calls.clear()
    w.may(alice, WRITES, fork)
    every = InMemoryAdapter.list_repos(w.forge)
    (hers,) = [r for r in every if r.owner == "alice"]
    with monkeypatch.context() as patch:
        patch.setattr(w.forge, "list_repos", lambda: [r for r in every if r != hers])
        patch.setattr(w.forge, "find_repo", lambda *, repo: hers)
        assert not w.access.sweep().complete
    w.access.sweep()
    assert "take_repo" not in w.forge.calls
    assert fork in [f"{r.owner}/{r.name}" for r in w.forge.list_repos()]


def test_a_take_that_failed_goes_on_only_when_iam_says_so_again(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It failed before the owner changed: the repository is the person's still, and
    their rights are not read in the next pass."""
    alice = w.person("alice")
    fork = _fork(w)
    w.forge.broken = {"take_repo"}
    assert not w.access.sweep().complete
    w.forge.broken = set()
    w.forge.calls.clear()

    def fails(*_args, **_kwargs):
        raise ConnectionError("no database")

    with monkeypatch.context() as patch:
        patch.setattr(w.access, "_rights", fails)
        assert not w.access.sweep().complete
    with monkeypatch.context() as patch:
        patch.setattr(w.iam, "placement_of", fails)
        assert not w.access.sweep().complete
    assert "take_repo" not in w.forge.calls

    w.may(alice, WRITES, fork)
    assert w.access.sweep().complete
    assert "take_repo" not in w.forge.calls


def test_an_iam_that_does_not_answer_takes_no_repository(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    w.person("alice")
    _fork(w)

    def fails(*_args, **_kwargs):
        raise ConnectionError("no database")

    monkeypatch.setattr(w.iam, "filter", fails)
    assert not w.access.sweep().complete
    assert "take_repo" not in w.forge.calls


# -- tokens -----------------------------------------------------------------------------


def test_an_unused_token_ends_after_the_grace_time(w: World) -> None:
    w.may(w.person("alice"), WRITES, APP)
    used, unused = w.token("alice"), w.token("alice")
    w.uses.names = {used}

    assert not w.access.sweep().changes
    w.now = 899
    assert not w.access.sweep().changes
    w.now = 900
    (change,) = w.access.sweep().changes

    assert (change.kind, change.token_name, change.reason) == (REVOKE, unused, UNUSED)
    assert w.tokens("alice") == [used]
    (event,) = w.events.published
    assert (event.reason, event.repo_id) == (UNUSED, None)


def test_a_sandbox_that_starts_keeps_its_token(w: World) -> None:
    """Minted, seen by a sweep, and named by its sandbox only after that."""
    w.may(w.person("alice"), WRITES, APP)
    name = w.token("alice")
    w.access.sweep()
    w.now = 600
    w.uses.names = {name}
    w.access.sweep()
    # The sandbox ended: the time starts again.
    w.now = 1000
    w.uses.names = set()
    assert not w.access.sweep().changes
    w.now = 1899
    assert not w.access.sweep().changes
    assert w.tokens("alice") == [name]
    w.now = 1900
    assert len(w.access.sweep().changes) == 1


def test_a_token_minted_while_the_sweep_reads_is_not_revoked(w: World) -> None:
    w.may(w.person("alice"), WRITES, APP)
    minted: list[str] = []
    w.forge.before["list_git_tokens"] = lambda: minted.append(w.token("alice"))
    assert not w.access.sweep().changes
    assert w.tokens("alice") == minted


def test_a_sweep_without_tokens_reads_none(w: World) -> None:
    w.may(w.person("alice"), WRITES, APP)
    w.access.sweep(tokens=False)
    assert "list_git_tokens" not in w.forge.calls


def test_a_person_without_rights_is_not_read_again_at_each_change(w: World) -> None:
    w.person("alice")
    w.token("alice")
    assert len(w.access.sweep().changes) == 1
    w.forge.calls.clear()
    assert not w.access.check().changes
    assert "list_git_tokens" not in w.forge.calls
    # A later token (a race with the end of the right) goes at the next sweep.
    w.token("alice")
    assert kinds(w.access.sweep()) == [(REVOKE, "alice", NO_RIGHT)]


# -- a read error decides nothing -------------------------------------------------------


def _lost(w: World) -> None:
    """Alice lost everything, and has an access and a token still."""
    alice = w.person("alice")
    policy = w.may(alice, WRITES, APP)
    w.gives("alice", "write", APP)
    w.token("alice")
    w.lose(policy, alice)


def _untouched(w: World) -> bool:
    return w.forge.access(APP, "alice") == "write" and len(w.tokens("alice")) == 1


@pytest.mark.parametrize("method", ["list_repos", "list_forge_users"])
def test_a_forge_that_does_not_answer_decides_nothing(w: World, method: str) -> None:
    _lost(w)
    w.forge.broken = {method}
    for report in (w.access.sweep(), w.access.check()):
        assert not report.complete and not report.changes
    assert _untouched(w)
    w.forge.broken = set()
    assert len(w.access.check().changes) == 2


def test_a_repository_that_does_not_answer_stays_as_it_is(w: World) -> None:
    _lost(w)
    w.gives("alice", "write", DOCS)
    w.forge.broken = {f"list_collaborators {APP}"}

    report = w.access.sweep()

    assert not report.complete
    assert w.forge.access(APP, "alice") == "write"
    assert w.forge.access(DOCS, "alice") is None


@pytest.mark.parametrize(
    "method",
    [
        "authorization_revision",
        "filter",
        "resolve_principal",
        "store.list_idp_group_mappings",
    ],
)
def test_an_iam_that_does_not_answer_decides_nothing(
    w: World, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    _lost(w)

    def fails(*_args, **_kwargs):
        raise ConnectionError("no database")

    with monkeypatch.context() as patch:
        target: Any = w.iam
        *path, name = method.split(".")
        for part in path:
            target = getattr(target, part)
        patch.setattr(target, name, fails)
        for report in (w.access.sweep(), w.access.check()):
            assert not report.complete and not report.changes
        assert _untouched(w)
    assert len(w.access.check().changes) == 2


def test_iam_that_stops_during_the_pass_ends_nothing_more(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rights were read, then IAM's store stops: each act asks it again."""
    _lost(w)

    def fails(*_args, **_kwargs):
        raise ConnectionError("no database")

    w.forge.before["list_collaborators"] = lambda: monkeypatch.setattr(
        w.iam, "authorization_revision", fails
    )
    report = w.access.sweep()
    assert not report.complete and not report.changes
    assert _untouched(w)


def test_a_right_that_comes_back_during_the_pass_stays(w: World) -> None:
    _lost(w)
    alice = w.h.user("alice")
    w.forge.before["list_collaborators"] = lambda: w.may(alice, WRITES, APP) and None
    report = w.access.sweep()
    assert not report.complete and not report.changes
    assert _untouched(w)
    assert w.access.sweep().complete


def test_rights_that_are_not_whole_decide_nothing(w: World) -> None:
    _lost(w)
    w.uses.is_ready = False
    assert not w.access.sweep().complete
    assert _untouched(w)


def test_uses_that_do_not_answer_revoke_nothing_as_unused(w: World) -> None:
    w.may(w.person("alice"), WRITES, APP)
    name = w.token("alice")
    w.access.sweep()
    w.now = 10_000
    w.uses.fails = True
    report = w.access.sweep()
    assert not report.complete and not report.changes
    assert w.tokens("alice") == [name]


def test_nobody_who_says_what_is_in_use_revokes_nothing_as_unused(w: World) -> None:
    w.may(w.person("alice"), WRITES, APP)
    w.token("alice")
    access = ForgeAccess(w.service, w.iam, grace_seconds=0)
    assert not access.sweep().complete
    assert len(w.tokens("alice")) == 1


def test_a_removal_that_fails_is_tried_again(w: World) -> None:
    _lost(w)
    w.forge.broken = {"remove_collaborator", "revoke_git_token"}
    report = w.access.sweep()
    assert len(report.failures) == 2 and not report.changes
    w.forge.broken = set()
    assert len(w.access.check().changes) == 2
    assert not w.access.check().changes


def test_a_stop_ends_the_pass(w: World) -> None:
    _lost(w)
    w.forge.before["list_collaborators"] = w.access.stopped.set
    assert not w.access.sweep().changes
    assert _untouched(w)


# -- the dry run ------------------------------------------------------------------------


def test_a_dry_run_names_what_the_sweep_takes_and_takes_nothing(w: World) -> None:
    _lost(w)
    w.may(w.person("bob"), WRITES, APP)
    w.token("bob")

    report = w.access.sweep(dry_run=True)

    assert report.complete
    assert report.counts() == {REMOVE: 1, LOWER: 0, REVOKE: 2, TAKE: 0}
    assert _untouched(w) and len(w.tokens("bob")) == 1
    assert not w.events.published
    # Nothing is remembered either: the next real sweep does it.
    assert w.access.sweep().counts() == {REMOVE: 1, LOWER: 0, REVOKE: 1, TAKE: 0}


# -- the host ---------------------------------------------------------------------------


def _until(true: Callable[[], bool], seconds: float = 10.0) -> None:
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "not in time"
        time.sleep(0.01)


FAST = ForgeAccessSettings(
    first_sweep_seconds=0, revision_check_seconds=0.02, settle_seconds=0
)


@pytest.fixture
def host(w: World):
    made: list[ForgeAccessHost] = []

    def make(settings: ForgeAccessSettings = FAST) -> ForgeAccessHost:
        host = ForgeAccessHost(w.service, w.iam, settings, {"test": w.uses})
        made.append(host)
        host.start()
        return host

    yield make
    for one in made:
        one.stop()


def test_the_host_follows_a_change_of_iam(w: World, host) -> None:
    alice = w.person("alice")
    policy = w.may(alice, WRITES, APP)
    w.gives("alice", "write", APP)
    w.uses.names = {w.token("alice")}
    running = host()
    _until(lambda: w.forge._users["alice"] in running.access._settled)

    w.lose(policy, alice)

    _until(lambda: not w.tokens("alice"))
    assert w.forge.access(APP, "alice") is None


def test_the_host_sees_a_change_that_another_process_made(w: World, host) -> None:
    alice = w.person("alice")
    policy = w.may(alice, WRITES, APP)
    w.gives("alice", "write", APP)
    running = host()
    _until(lambda: w.forge._users["alice"] in running.access._settled)
    w.iam.remove_change_listener(running._on_change)

    w.lose(policy, alice)

    _until(lambda: w.forge.access(APP, "alice") is None)


def test_the_host_tries_again_soon_after_an_error(
    w: World, host, monkeypatch: pytest.MonkeyPatch
) -> None:
    from naas_abi_core.services.source_control import forge_access_host

    monkeypatch.setattr(forge_access_host, "RETRY_SECONDS", (0.05,))
    _lost(w)
    w.forge.broken = {"list_forge_users"}
    host()
    _until(lambda: w.forge.calls.count("list_forge_users") > 2)
    assert _untouched(w)
    w.forge.broken = set()
    _until(lambda: not w.tokens("alice"))


def test_the_host_reports_only(w: World, host) -> None:
    _lost(w)
    running = host(replace(FAST, mode="report"))
    _until(lambda: "list_git_tokens" in w.forge.calls)
    w.h.user("someone")
    time.sleep(0.2)
    running.stop()
    assert _untouched(w)


def test_the_host_off_starts_nothing(w: World, host) -> None:
    _lost(w)
    running = host(replace(FAST, mode="off"))
    assert running._thread is None
    assert _untouched(w)


def test_the_host_ends_on_a_forge_without_accounts(w: World, host, monkeypatch) -> None:
    def no_accounts():
        raise NotImplementedError("no accounts")

    monkeypatch.setattr(w.forge, "list_forge_users", no_accounts)
    running = host()
    _until(lambda: not running._thread.is_alive())


def test_nothing_is_taken_once_the_host_stopped(w: World, host) -> None:
    inside, go = threading.Event(), threading.Event()

    def wait() -> None:
        inside.set()
        go.wait(10)

    _lost(w)
    w.forge.before["list_collaborators"] = wait
    running = host()
    assert inside.wait(10)
    running.access.stopped.set()
    go.set()
    running.stop()
    assert _untouched(w)


def test_a_repository_deleted_during_the_pass_is_no_harm(w: World) -> None:
    _lost(w)
    w.forge.before[f"list_collaborators {APP}"] = lambda: w.forge.delete_repo(
        repo_id=APP
    )
    assert not w.access.sweep().complete
    with pytest.raises(RepoNotFoundError):
        w.forge.access(APP, "alice")
    assert w.access.sweep().complete
