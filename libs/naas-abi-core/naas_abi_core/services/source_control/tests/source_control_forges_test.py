"""One service, several forges: the default forge (``acme/app``) and named
forges (``other:acme/app``). The service removes the forge from a full id and
calls that forge's adapter; IAM names the repository by its full id."""

from __future__ import annotations

import importlib

import pytest
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
)
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.names import PLATFORM
from naas_abi_core.services.iam.tests.authorization_contract import (
    JWT_SECRET,
    PrimaryServer,
    contract_iam,
    nats_server,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement
from naas_abi_core.services.source_control.adapters.primary.source_control__primary_adapter__NATS import (
    SourceControlPrimaryAdapterNATS,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient import (
    SourceControlSecondaryAdapterNATSClient,
)
from naas_abi_core.services.source_control.names import full_repo_id
from naas_abi_core.services.source_control.ontologies.modules.SourceControlEventOntology import (
    ProposalMerged,
    ProposalOpened,
    ReviewSubmitted,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    FileWrite,
    RepoNotFoundError,
    ValidationError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    ALL_FORGES,
    SourceControlService,
)
from naas_abi_core.services.source_control.tests.source_control__secondary_adapter__generic_test import (
    GenericSourceControlSecondaryAdapterTest,
)

NAMED = "other"


class _NestedInMemoryAdapter(InMemoryAdapter):
    """An in-memory forge whose owners can nest, as GitLab's subgroups."""

    nested_owners = True


def _two_forges() -> tuple[SourceControlService, InMemoryAdapter, InMemoryAdapter]:
    default, named = InMemoryAdapter(), InMemoryAdapter()
    return SourceControlService(default, forges={NAMED: named}), default, named


# -- the landing scenario on each forge -------------------------------------------


class TestLandingOnTheDefaultForgeBesideANamedOne(
    GenericSourceControlSecondaryAdapterTest
):
    @pytest.fixture
    def adapter_class(self):
        return InMemoryAdapter

    @pytest.fixture
    def adapter(self):
        return InMemoryAdapter()

    @pytest.fixture
    def scratch_repo(self, adapter):
        adapter.ensure_repo(owner="landing", name="scratch")
        return "landing/scratch"

    def landing_service(self, adapter) -> SourceControlService:
        return SourceControlService(adapter, forges={NAMED: InMemoryAdapter()})


class TestLandingOnANamedForgeBesideTheDefaultOne(
    GenericSourceControlSecondaryAdapterTest
):
    @pytest.fixture
    def adapter_class(self):
        return InMemoryAdapter

    @pytest.fixture
    def adapter(self):
        return InMemoryAdapter()

    @pytest.fixture
    def scratch_repo(self, adapter):
        adapter.ensure_repo(owner="landing", name="scratch")
        return f"{NAMED}:landing/scratch"

    def landing_service(self, adapter) -> SourceControlService:
        return SourceControlService(InMemoryAdapter(), forges={NAMED: adapter})


# -- routing ---------------------------------------------------------------------


def test_the_same_owner_and_name_on_two_forges_are_two_repositories():
    sc, default, named = _two_forges()
    sc.ensure_repo(owner="acme", name="app")
    sc.ensure_repo(owner="acme", name="app", forge=NAMED)
    sc.upsert_file(
        repo_id="acme/app", path="a.txt", content="default", message="m", branch="main"
    )
    sc.upsert_file(
        repo_id=f"{NAMED}:acme/app",
        path="a.txt",
        content="named",
        message="m",
        branch="main",
    )
    assert sc.get_file(repo_id="acme/app", path="a.txt").text == "default"
    assert sc.get_file(repo_id=f"{NAMED}:acme/app", path="a.txt").text == "named"
    # Each adapter got <owner>/<name>, never the forge.
    assert default.get_file(repo_id="acme/app", path="a.txt").text == "default"
    assert named.get_file(repo_id="acme/app", path="a.txt").text == "named"

    sc.create_branch(repo_id=f"{NAMED}:acme/app", name="feature", from_ref="main")
    assert "feature" not in {b.name for b in sc.list_branches(repo_id="acme/app")}
    assert "feature" in {b.name for b in sc.list_branches(repo_id=f"{NAMED}:acme/app")}


def test_a_repo_returned_by_the_service_carries_its_forge():
    sc, _, _ = _two_forges()
    on_default = sc.ensure_repo(owner="acme", name="a")
    on_named = sc.create_repo(owner="acme", name="b", forge=NAMED)
    assert (on_default.forge, full_repo_id(on_default)) == ("", "acme/a")
    assert (on_named.forge, full_repo_id(on_named)) == (NAMED, f"{NAMED}:acme/b")
    assert sc.ensure_repo(owner="acme", name="b", forge=NAMED).forge == NAMED


def test_lists_read_the_default_forge_a_named_one_or_all():
    sc, _, _ = _two_forges()
    sc.ensure_repo(owner="acme", name="a")
    sc.ensure_repo(owner="acme", name="b", forge=NAMED)
    assert [full_repo_id(r) for r in sc.list_repos()] == ["acme/a"]
    assert [full_repo_id(r) for r in sc.list_repos(forge=NAMED)] == [f"{NAMED}:acme/b"]
    assert [(r.forge, full_repo_id(r)) for r in sc.list_repos(forge=ALL_FORGES)] == [
        ("", "acme/a"),
        (NAMED, f"{NAMED}:acme/b"),
    ]


@pytest.mark.parametrize(
    "repo_id",
    [
        "unknown:acme/app",  # a forge the service does not have
        "Other:acme/app",  # forge names are lowercase
        ":acme/app",
        "1x:acme/app",
        f"{NAMED}:acme",
        f"{NAMED}:acme/sub/app",  # a nested owner on a forge without them
        f"{NAMED}:acme/app:x",
        "acme/sub/app",
    ],
)
def test_an_id_on_no_forge_of_the_service_is_not_found(repo_id):
    sc, _, _ = _two_forges()
    sc.ensure_repo(owner="acme", name="app")
    sc.ensure_repo(owner="acme", name="app", forge=NAMED)
    with pytest.raises(RepoNotFoundError):
        sc.list_branches(repo_id=repo_id)
    with pytest.raises(RepoNotFoundError):
        sc.get_file(repo_id=repo_id, path="README.md")


@pytest.mark.parametrize("forge", ["unknown", "Other", "*", "a b"])
def test_a_create_or_a_list_on_an_unknown_forge_is_invalid(forge):
    sc, default, named = _two_forges()
    for call in (sc.ensure_repo, sc.create_repo):
        with pytest.raises(ValidationError):
            call(owner="acme", name="app", forge=forge)
    if forge != ALL_FORGES:
        with pytest.raises(ValidationError):
            sc.list_repos(forge=forge)
    assert default.list_repos() == [] and named.list_repos() == []


def test_nested_owners_only_on_a_forge_whose_adapter_has_them():
    nested = _NestedInMemoryAdapter()
    sc = SourceControlService(
        InMemoryAdapter(), forges={"gitlab": nested, NAMED: InMemoryAdapter()}
    )
    repo = sc.create_repo(owner="group/sub", name="app", forge="gitlab")
    assert full_repo_id(repo) == "gitlab:group/sub/app"
    assert sc.list_branches(repo_id="gitlab:group/sub/app")
    assert nested.list_branches(repo_id="group/sub/app")
    deep = "/".join(f"g{i}" for i in range(20))
    sc.create_repo(owner=deep, name="app", forge="gitlab")
    with pytest.raises(ValidationError):
        sc.create_repo(owner=f"{deep}/g20", name="app", forge="gitlab")
    for forge in (None, NAMED):
        with pytest.raises(ValidationError):
            sc.create_repo(owner="group/sub", name="app", forge=forge)
        with pytest.raises(ValidationError):
            sc.ensure_repo(owner="group/sub", name="app", forge=forge)
    with pytest.raises(RepoNotFoundError):
        sc.list_branches(repo_id=f"{NAMED}:group/sub/app")


def test_forge_users_stay_on_the_default_forge():
    default, named = InMemoryAdapter(), InMemoryAdapter()
    sc = SourceControlService(default, forges={NAMED: named})
    sc.ensure_user(email="alice@example.com", username="alice", external_id="a-1")
    assert default.find_user(external_id="a-1") == "alice"
    assert named.find_user(external_id="a-1") is None


def test_repo_tokens_and_a_pinned_merge_go_to_the_forge_of_the_id():
    sc, default, named = _two_forges()
    sc.ensure_repo(owner="acme", name="app", forge=NAMED)
    token = sc.mint_repo_token(repo_id=f"{NAMED}:acme/app", permission="read")
    assert named.repo_token_active(repo_id="acme/app", token=token.token)
    assert default._repo_tokens == {}
    sc.revoke_repo_token(repo_id=f"{NAMED}:acme/app", token=token.token)
    assert not named.repo_token_active(repo_id="acme/app", token=token.token)

    sc.create_branch(repo_id=f"{NAMED}:acme/app", name="f", from_ref="main")
    commit = sc.upsert_files(
        repo_id=f"{NAMED}:acme/app",
        files=[FileWrite(path="x.txt", content="x")],
        message="m",
        branch="f",
    )
    proposal = sc.create_proposal(
        repo_id=f"{NAMED}:acme/app",
        title="t",
        body="b",
        source_branch="f",
        target_branch="main",
    )
    result = sc.merge(
        repo_id=f"{NAMED}:acme/app", number=proposal.number, head_sha=commit.sha
    )
    assert result.merged


def test_events_carry_the_full_repository_id():
    class _Events:
        def __init__(self) -> None:
            self.published: list = []

        def emit(self, event) -> None:
            self.published.append(event)

    class _Services:
        def __init__(self, events) -> None:
            self._events = events

        def iam_available(self) -> bool:
            return False

        def events_available(self) -> bool:
            return True

        @property
        def events(self):
            return self._events

    sc, _, _ = _two_forges()
    events = _Events()
    sc.set_services(_Services(events))  # type: ignore[arg-type]
    repo_id = f"{NAMED}:acme/app"
    sc.ensure_repo(owner="acme", name="app", forge=NAMED)
    sc.create_branch(repo_id=repo_id, name="f", from_ref="main")
    sc.upsert_file(repo_id=repo_id, path="x", content="x", message="m", branch="f")
    proposal = sc.create_proposal(
        repo_id=repo_id, title="t", body="", source_branch="f", target_branch="main"
    )
    sc.submit_review(repo_id=repo_id, number=proposal.number, event="comment")
    sc.merge(repo_id=repo_id, number=proposal.number)
    kinds = [
        type(e)
        for e in events.published
        if isinstance(e, ProposalOpened | ReviewSubmitted | ProposalMerged)
    ]
    assert kinds == [ProposalOpened, ReviewSubmitted, ProposalMerged]
    assert {e.repo_id for e in events.published} == {repo_id}


def test_the_service_refuses_a_bad_forge_name_and_forges_on_a_facade():
    with pytest.raises(ValueError, match="forge name"):
        SourceControlService(InMemoryAdapter(), forges={"GitHub": InMemoryAdapter()})
    client = SourceControlSecondaryAdapterNATSClient.__new__(
        SourceControlSecondaryAdapterNATSClient
    )
    with pytest.raises(ValueError, match="nats_rpc"):
        SourceControlService(client, forges={NAMED: InMemoryAdapter()})
    with pytest.raises(ValueError, match="nats_rpc"):
        SourceControlService(InMemoryAdapter(), forges={NAMED: client})
    sc = SourceControlService(InMemoryAdapter(), forges={NAMED: InMemoryAdapter()})
    assert list(sc.forges) == [NAMED]
    with pytest.raises(TypeError):
        sc.forges["x"] = InMemoryAdapter()  # type: ignore[index]


def test_iam_listers_list_every_forge_and_skip_one_that_fails():
    class _Down(InMemoryAdapter):
        def list_repos(self):
            raise ConnectionError("down")

    named = _Down()
    sc = SourceControlService(
        InMemoryAdapter(), forges={"down": named, NAMED: InMemoryAdapter()}
    )
    sc.ensure_repo(owner="acme", name="a")
    sc.ensure_repo(owner="acme", name="b", forge=NAMED)
    assert [full_repo_id(r) for r in sc._all_repos()] == [
        "acme/a",
        f"{NAMED}:acme/b",
    ]
    with pytest.raises(ConnectionError):
        sc.list_repos(forge=ALL_FORGES)
    assert [full_repo_id(r) for r in sc.list_repos()] == ["acme/a"]


def test_iam_listers_on_a_facade_keep_the_default_forge_when_a_forge_fails(
    monkeypatch,
):
    """The remote engine raises when one of its forges fails ("*"): the facade's
    listers then list the remote default forge only, with a warning."""
    module = importlib.import_module(
        "naas_abi_core.services.source_control.SourceControlService"
    )

    class _Down(InMemoryAdapter):
        def list_repos(self):
            raise ConnectionError("down")

    class _Facade(InMemoryAdapter):
        """Stands in for the NATS client: forwards ids and forges unchanged."""

        forwards_forges = True

        def __init__(self, remote: SourceControlService) -> None:
            super().__init__()
            self.remote = remote

        def list_repos(self, *, forge=None):  # type: ignore[override]
            return self.remote.list_repos(forge=forge)

    remote = SourceControlService(InMemoryAdapter(), forges={"down": _Down()})
    remote.ensure_repo(owner="acme", name="a")
    warnings: list[str] = []
    monkeypatch.setattr(module.logger, "warning", warnings.append)

    facade = SourceControlService(_Facade(remote))
    assert [full_repo_id(r) for r in facade._all_repos()] == ["acme/a"]
    assert len(warnings) == 1 and "default forge only" in warnings[0]
    with pytest.raises(ConnectionError):
        facade.list_repos(forge=ALL_FORGES)


# -- authorization ---------------------------------------------------------------


def _wired() -> tuple[SourceControlService, IAMHarness, InMemoryAdapter]:
    iam = contract_iam()
    iam._register_catalog(NEXUS)
    named = InMemoryAdapter()
    sc = SourceControlService(InMemoryAdapter(), forges={NAMED: named})
    return wire(sc, iam), IAMHarness(iam), named


def _member_of(h: IAMHarness, ws: str, name: str):
    member = h.user(name)
    h.grant(member.id, statement("Allow", ["source_control:*"], [f"{ws}/*"]))
    return member


def test_iam_names_a_repository_by_its_full_id():
    sc, _, _ = _wired()
    assert sc._guard.canonical_id("repo", f"{NAMED}:acme/app") == (
        f"{NAMED}%3Aacme%2Fapp"
    )
    assert sc._guard.canonical_id("repo", "acme/app") == "acme%2Fapp"


def test_a_placement_in_a_workspace_covers_one_forges_repository_only():
    sc, h, named = _wired()
    ws_1 = h.register("ws-1")
    named.ensure_repo(owner="acme", name="app")  # the outside one exists already
    with use_call_context(
        CallContext(principal=service_account("engine"), container=ws_1)
    ):
        sc.ensure_repo(owner="acme", name="app")  # created on the default forge
    assert h.iam.resolve_placement("source_control", "acme%2Fapp") == ws_1
    assert (
        h.iam.resolve_placement("source_control", f"{NAMED}%3Aacme%2Fapp") == PLATFORM
    )
    bob = _member_of(h, ws_1, "bob")
    with h.as_(actor="api", on_behalf_of=bob):
        assert sc.list_branches(repo_id="acme/app")
        with pytest.raises(RepoNotFoundError):
            sc.list_branches(repo_id=f"{NAMED}:acme/app")
        with pytest.raises(RepoNotFoundError):
            sc.get_file(repo_id=f"{NAMED}:acme/app", path="README.md")


def test_an_admin_places_an_outside_repository_in_a_workspace():
    sc, h, named = _wired()
    ws_1, ws_2 = h.register("ws-1"), h.register("ws-2")
    named.ensure_repo(owner="acme", name="app")
    repo_id = f"{NAMED}:acme/app"
    bob, carol = _member_of(h, ws_1, "bob"), _member_of(h, ws_2, "carol")

    # Before: on no workspace, so not found for a member.
    with h.as_(actor="api", on_behalf_of=bob), pytest.raises(RepoNotFoundError):
        sc.get_file(repo_id=repo_id, path="README.md")
    # A member cannot claim it with ensure_repo either: it exists, so it goes
    # on the platform.
    with (
        use_call_context(
            CallContext(
                principal=service_account("api"),
                on_behalf_of=h.context(bob).principal,
                container=ws_1,
            )
        ),
        pytest.raises(RepoNotFoundError),
    ):
        sc.ensure_repo(owner="acme", name="app", forge=NAMED)

    # A platform admin places it with iam:PutPlacement: the canonical name, and
    # the same name with /*.
    admin = h.user("admin")
    h.grant(admin.id, statement("Allow", ["iam:PutPlacement"], ["*"]))
    canonical = sc._guard.canonical_id("repo", repo_id)
    with h.as_(admin):
        h.iam.put_placement("source_control", canonical, ws_1)
        h.iam.put_placement("source_control", f"{canonical}/*", ws_1)

    with h.as_(actor="api", on_behalf_of=bob):
        assert sc.get_file(repo_id=repo_id, path="README.md").text is not None
        sc.create_branch(repo_id=repo_id, name="feature", from_ref="main")
        assert [full_repo_id(r) for r in sc.list_repos(forge=ALL_FORGES)] == [repo_id]
    assert "feature" in {b.name for b in named.list_branches(repo_id="acme/app")}
    with h.as_(actor="api", on_behalf_of=carol):
        with pytest.raises(RepoNotFoundError):
            sc.get_file(repo_id=repo_id, path="README.md")
        assert sc.list_repos(forge=ALL_FORGES) == []
    # A member may not place it themselves.
    ws_2_canonical = f"{canonical}/*"
    with (
        h.as_(actor="api", on_behalf_of=carol),
        pytest.raises((PermissionDeniedError, ResourceNotFoundError)),
    ):
        h.iam.put_placement("source_control", ws_2_canonical, ws_2)
    assert h.iam.resolve_placement("source_control", f"{canonical}/main") == ws_1


def test_lists_on_two_forges_keep_what_the_caller_may_list():
    sc, h, _ = _wired()
    with as_service_account("engine"):
        sc.ensure_repo(owner="acme", name="a")
        sc.ensure_repo(owner="acme", name="a", forge=NAMED)
        sc.ensure_repo(owner="acme", name="b", forge=NAMED)
    bob = h.user("bob")
    h.grant(
        bob.id,
        statement(
            "Allow",
            ["source_control:ListRepos"],
            [f"abi:source_control:repo/{NAMED}%3Aacme%2Fa"],
        ),
    )
    with h.as_(actor="api", on_behalf_of=bob):
        assert sc.list_repos() == []
        assert [full_repo_id(r) for r in sc.list_repos(forge=ALL_FORGES)] == [
            f"{NAMED}:acme/a"
        ]
        assert [full_repo_id(r) for r in sc.list_repos(forge=NAMED)] == [
            f"{NAMED}:acme/a"
        ]


# -- the present name of a repository ----------------------------------------------


def test_the_present_name_is_a_full_id_of_the_same_forge(monkeypatch):
    sc, default, named = _two_forges()
    monkeypatch.setattr(default, "present_name", lambda *, repo_id: "Acme/App")
    monkeypatch.setattr(named, "present_name", lambda *, repo_id: "acme/now")
    # A forge has no case in its names: this is no other name.
    assert sc.present_name(repo_id="acme/app") == "acme/app"
    assert sc.present_name(repo_id=f"{NAMED}:acme/app") == f"{NAMED}:acme/now"
    with pytest.raises(RepoNotFoundError):
        sc.present_name(repo_id="unknown:acme/app")


def test_only_the_engine_that_serves_the_forges_says_a_present_name():
    facade = SourceControlService(
        SourceControlSecondaryAdapterNATSClient(
            "nats://127.0.0.1:1", TEST_TOKENS.source("engine")
        )
    )
    with pytest.raises(NotImplementedError):
        facade.present_name(repo_id="acme/app")


# -- over NATS -------------------------------------------------------------------


def test_the_full_id_and_the_forge_cross_nats_to_the_engine_that_routes():
    sc, default, named = _two_forges()
    with nats_server() as url:
        server = PrimaryServer(url, SourceControlPrimaryAdapterNATS(sc, JWT_SECRET))
        server.start()
        facade = SourceControlService(
            SourceControlSecondaryAdapterNATSClient(url, TEST_TOKENS.source("engine"))
        )
        try:
            made = facade.create_repo(owner="acme", name="app", forge=NAMED)
            assert (made.forge, full_repo_id(made)) == (NAMED, f"{NAMED}:acme/app")
            facade.ensure_repo(owner="acme", name="app")
            facade.upsert_file(
                repo_id=f"{NAMED}:acme/app",
                path="a.txt",
                content="named",
                message="m",
                branch="main",
            )
            assert named.get_file(repo_id="acme/app", path="a.txt").text == "named"
            with pytest.raises(RepoNotFoundError):
                default.get_file(repo_id="acme/app", path="a.txt")
            assert [full_repo_id(r) for r in facade.list_repos()] == ["acme/app"]
            assert [full_repo_id(r) for r in facade.list_repos(forge=NAMED)] == [
                f"{NAMED}:acme/app"
            ]
            assert [full_repo_id(r) for r in facade.list_repos(forge=ALL_FORGES)] == [
                "acme/app",
                f"{NAMED}:acme/app",
            ]
            with pytest.raises(RepoNotFoundError):
                facade.list_branches(repo_id="unknown:acme/app")
            with pytest.raises(ValidationError):
                facade.create_repo(owner="acme", name="x", forge="unknown")
        finally:
            facade.adapter.close()
            server.stop()
