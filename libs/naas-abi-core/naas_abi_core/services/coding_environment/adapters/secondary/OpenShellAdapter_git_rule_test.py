"""What git opens in a sandbox: the repository of its clone at its forge, and no
other repository of its person, whatever gave the sandbox its credential. A
sandbox may do what its own rule or a provider profile allows, so ``World.opens``
reads both, as the gateway does."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import nullcontext
from typing import Any

import pytest
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    user,
)
from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyStoreInMemoryAdapter import (
    SandboxPolicyStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import SystemClock
from naas_abi_core.services.agent_session.iam_catalog import CATALOG
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    Placement,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyService import (
    SandboxPolicyService,
)
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
    ANNOTATION_GIT_REPOSITORIES,
    ANNOTATION_POLICY_HASH,
    FORGE_GIT_PROFILE_PREFIX,
    GIT_PROFILE,
    opened_repositories,
)
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter_test import (
    _adapter,
    _request,
)
from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellSandboxPolicyWriter_test import (
    ORG,
    PROJECT,
    WS_1,
    Setup,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    GIT_REPO_TOKEN,
    CodingEnvironmentError,
    GitCredential,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
    CodingEnvironmentService,
)
from naas_abi_core.services.coding_environment.tests.coding_environment_sandbox_test import (
    _for,
    _owner,
    _provision,
    world,  # noqa: F401 - a fixture
)
from naas_abi_core.services.iam.guard import ServiceGuard
from naas_abi_sdk.openshell.client import (
    GIT_CLOSED,
    GIT_ROUTES,
    EgressRule,
    OpenShellError,
    egress_rules,
    git_routes,
    load_profiles,
    network_rules,
    sandbox_policy,
)
from naas_abi_sdk.openshell.fake_gateway import FakeState, fake_gateway

FORGES = {
    "github": {"git_url": "https://github.test"},
    "gitlab": {"git_url": "https://gitlab.test:8443"},
}
FORGE, GITHUB, GITLAB = (
    ("forge.test", 3000),
    ("github.test", 443),
    ("gitlab.test", 8443),
)
SHOP, VAULT = "abi/shop", "abi/vault"


def _git(**fields: Any) -> GitCredential:
    return GitCredential(**{"name": "t", "username": "abi", "token": "v", **fields})


def _matches(pattern: str, path: str) -> bool:
    """A path of a rule, as OpenShell matches it: ``*`` in a segment, ``**`` any."""
    parts = (
        ".*" if part == "**" else "[^/]*" if part == "*" else re.escape(part)
        for part in re.split(r"(\*\*|\*)", pattern)
    )
    return re.fullmatch("".join(parts), path) is not None


def opens(
    state: FakeState, env: str, place: tuple[str, int], method: str, path: str
) -> bool:
    """Whether a request of git goes through in the sandbox."""
    workspace, sandbox = env.split(".")
    rules = list(
        state.sandboxes[(workspace, sandbox)].spec.policy.network_policies.values()
    )
    for provider in state.attached.get((workspace, sandbox), []):
        rules.append(
            state.profiles[(workspace, state.providers[(workspace, provider)].type)]
        )
    return any(
        endpoint.access != 0  # a preset opens each path
        or any(
            rule.allow.method == method and _matches(rule.allow.path, path)
            for rule in endpoint.rules
        )
        for rule in rules
        if "/usr/bin/git" in [b.path for b in rule.binaries]
        for endpoint in rule.endpoints
        if (endpoint.host, endpoint.port) == place
    )


def _open(state: FakeState, env: str, place: tuple[str, int], repository: str) -> bool:
    """Whether git clones, fetches and pushes ``repository``: all of it, or nothing."""
    answers = {
        opens(state, env, place, method, f"/{repository}{end}/{route}")
        for end in (".git", "")
        for method, route in (
            ("GET", "info/refs"),
            ("POST", "git-upload-pack"),
            ("POST", "git-receive-pack"),
            ("POST", "info/lfs/objects/batch"),
        )
    }
    assert len(answers) == 1, f"{repository} is open in part"
    return answers.pop()


@pytest.fixture
def setup() -> Iterator[Setup]:
    with fake_gateway() as (address, state):
        made = Setup(address, state)
        made.adapter.close()
        made.adapter = _adapter(address, forges=FORGES)
        made.writer = made.adapter.sandbox_policy_writer()
        made.policies.writer = made.writer
        made.writer.bind_source(made.policies)
        yield made
        made.adapter.close()


# -- the rule and the profile ------------------------------------------------------


def test_git_opens_the_repository_of_the_sandbox_and_no_other(setup):
    env = setup.provision("a", repository=SHOP, git=_git())
    assert _open(setup.state, env, FORGE, SHOP)
    assert not _open(setup.state, env, FORGE, VAULT)
    for path in (
        "/api/v1/user",
        "/api/v1/repos/abi/shop/pulls/1/merge",
        "/api/v1/repos/abi/shop/contents/info/lfs/a.txt",
        "/abi/shop",
        "/abi/shop/settings",
        "/abi/shop.git/../vault.git/info/refs",
        "/abi/shopping.git/info/refs",
        "/other/abi/shop.git/info/refs",
    ):
        for method in ("GET", "POST", "PUT", "DELETE"):
            assert not opens(setup.state, env, FORGE, method, path), path


def test_the_profile_that_a_workspace_shares_opens_nothing_of_use(setup):
    # Not empty: OpenShell withholds the token of a profile with no endpoint, and
    # refuses an endpoint with no rule (both seen on a real gateway).
    env = setup.provision("a", repository=SHOP, git=_git())
    workspace = env.split(".")[0]
    for name in (GIT_PROFILE, *(f"{FORGE_GIT_PROFILE_PREFIX}{f}" for f in FORGES)):
        (endpoint,) = setup.state.profiles[(workspace, name)].endpoints
        assert endpoint.access == 0 and endpoint.enforcement != 0
        assert [(r.allow.method, r.allow.path) for r in endpoint.rules] == [GIT_CLOSED]
    # An owner's name never starts with a dot: no repository is there.
    with pytest.raises(ValueError):
        git_routes(GIT_CLOSED[1].strip("/"))


def test_the_profile_file_and_the_constant_name_the_same_path():
    (profile,) = [p for p in load_profiles(FORGE) if p["id"] == GIT_PROFILE]
    (endpoint,) = profile["endpoints"]
    assert [tuple(r["allow"].values()) for r in endpoint["rules"]] == [GIT_CLOSED]


def test_a_sandbox_with_no_clone_opens_no_repository(setup):
    env = setup.provision("a")
    assert set(setup.rules(env)) == {"abi_egress_0"}
    # People still read in the effective policy that git goes to the forge.
    rules = {r.name: r for r in setup.policies.effective(WS_1).policy.rules}
    assert (rules["abi_git"].host, rules["abi_git"].access) == ("forge.test", "git")
    assert rules["abi_git"].repositories == () and rules["abi_git"].note


@pytest.mark.parametrize("container", [ORG, WS_1, PROJECT])
def test_two_sandboxes_of_one_place_open_their_own_repository(setup, container):
    project = {"project": "p-1"} if container == PROJECT else {}
    first = setup.provision("a", repository=SHOP, git=_git(), **project)
    second = setup.provision("b", repository=VAULT, git=_git(), **project)
    setup.save(container, allowed=())  # writes the policy of each of them
    for env, own, other in ((first, SHOP, VAULT), (second, VAULT, SHOP)):
        assert _open(setup.state, env, FORGE, own)
        assert not _open(setup.state, env, FORGE, other)


@pytest.mark.parametrize(
    "repository",
    ["", "shop", "abi/*", "abi/**", "*/shop", "abi/sh?p", "abi/{a,b}", "abi/[a-z]"]
    + ["abi/../vault", "abi/", "/abi/shop", "abi//shop", "abi/.git", "abi/a b"],
)
def test_a_repository_that_a_rule_would_read_as_a_pattern_is_refused(repository):
    with pytest.raises(ValueError, match="repository"):
        git_routes(repository)


def test_a_git_rule_of_the_sdk_opens_its_repositories_alone():
    closed = sandbox_policy([], git=FORGE)
    assert dict(closed.network_policies) == {}
    policy = sandbox_policy([], git=FORGE, repositories=[SHOP])
    (endpoint,) = policy.network_policies["abi_git"].endpoints
    assert endpoint.access == 0
    assert [(r.allow.method, r.allow.path) for r in endpoint.rules] == git_routes(SHOP)
    assert len(git_routes(SHOP)) == 2 * len(GIT_ROUTES)
    (rule,) = egress_rules(
        [
            {
                "host": "forge.test",
                "binaries": ["/usr/bin/git"],
                "access": "git",
                "repositories": [SHOP],
            }
        ]
    )
    assert rule.repositories == (SHOP,)
    for bad in (
        {},
        {"repositories": ["abi/*"]},
        {"repositories": [SHOP], "protocol": "tcp"},
    ):
        item = {"host": "f.test", "binaries": ["/usr/bin/git"], "access": "git", **bad}
        with pytest.raises(ValueError):
            egress_rules([item])
    with pytest.raises(ValueError, match="rest only"):
        network_rules(
            [EgressRule("f.test", access="git", protocol="tcp", repositories=(SHOP,))]
        )


# -- a named forge -------------------------------------------------------------------


def test_a_project_on_a_named_forge_opens_its_repository_at_that_forge(setup):
    env = setup.provision(
        "a", repository="github:acme/app", git=_git(kind=GIT_REPO_TOKEN)
    )
    assert _open(setup.state, env, GITHUB, "acme/app")
    assert not _open(setup.state, env, GITHUB, "acme/other")
    # The same path at another forge is another repository.
    for place in (FORGE, GITLAB):
        assert not _open(setup.state, env, place, "acme/app")


def test_a_repository_in_groups_in_groups_is_named_by_its_whole_path(setup):
    env = setup.provision(
        "a", repository="gitlab:group/sub/app", git=_git(kind=GIT_REPO_TOKEN)
    )
    assert _open(setup.state, env, GITLAB, "group/sub/app")
    for other in ("group/app", "sub/app", "group/sub", "group/sub/app/more"):
        assert not _open(setup.state, env, GITLAB, other)


def test_a_forge_that_left_the_configuration_opens_nothing(setup):
    assert [r.name for r in setup.adapter.policy_base(["gone:acme/app"]).rules] == [
        "abi_egress_0"
    ]


# -- a repository with another name now ------------------------------------------------


def _service(setup: Setup, names: dict[str, str]) -> CodingEnvironmentService:
    service = CodingEnvironmentService(setup.adapter)

    def present(repository: str) -> str:
        if repository not in names:
            raise ConnectionError("the forge is down")
        return names[repository]

    service.use_repository_names(present)
    return service


def _take(service: CodingEnvironmentService, setup: Setup, env: str) -> None:
    service._adopt_sandbox(setup.adapter.get_status(workspace_id=env))


def test_a_renamed_repository_opens_under_both_names_once_it_is_taken_again(setup):
    env = setup.provision("a", repository=SHOP, git=_git())
    assert not _open(setup.state, env, FORGE, "abi/store")
    _take(_service(setup, {SHOP: "abi/store"}), setup, env)
    # The clone keeps its old address: the forge sends git from it to the new one.
    assert _open(setup.state, env, FORGE, SHOP)
    assert _open(setup.state, env, FORGE, "abi/store")
    assert not _open(setup.state, env, FORGE, VAULT)
    # The reconcile keeps it, and so does a save.
    assert setup.policies.reconcile()["repaired"] == 0
    setup.save(WS_1, allowed=())
    assert _open(setup.state, env, FORGE, "abi/store")


def test_a_name_that_was_not_read_changes_nothing(setup):
    env = setup.provision("a", repository=SHOP, git=_git())
    _take(_service(setup, {SHOP: "abi/store"}), setup, env)
    _take(_service(setup, {}), setup, env)
    assert _open(setup.state, env, FORGE, SHOP)
    assert _open(setup.state, env, FORGE, "abi/store")
    # It has its first name again.
    _take(_service(setup, {SHOP: SHOP}), setup, env)
    assert not _open(setup.state, env, FORGE, "abi/store")


@pytest.mark.parametrize("answer", ["", "abi/*", "github:abi/store/../vault", "**"])
def test_an_answer_that_is_no_repository_opens_nothing_more(setup, answer):
    env = setup.provision("a", repository=SHOP, git=_git())
    _take(_service(setup, {SHOP: answer}), setup, env)
    assert opened_repositories(setup.sandbox(env).metadata.annotations) == (SHOP,)


def test_a_new_sandbox_of_a_renamed_repository_can_clone_it(world):  # noqa: F811
    alice = _owner(world, "alice")
    with _for(world, alice):
        world.ce.services.source_control.ensure_user(
            email="alice@example.com", username="alice"
        )
    world.ce.use_repository_names(lambda repository: "alice/new")
    env = _provision(world, alice, repository="alice/old")
    for name in ("alice/old", "alice/new"):
        assert _open(world.state, env, FORGE, name)


# -- a loan for one push, and a take-over ------------------------------------------------


def test_a_loan_for_the_repository_of_the_clone_changes_no_rule(setup):
    env = setup.provision("a", repository=SHOP, git=_git())
    setup.state.policy_updates.clear()
    setup.adapter.attach_git_credential(
        workspace_id=env, repository=SHOP, git=_git(principal="bob")
    )
    assert setup.state.policy_updates == []
    assert _open(setup.state, env, FORGE, SHOP)
    assert not _open(setup.state, env, FORGE, VAULT)


def test_a_loan_opens_the_repository_of_the_loan_alone_before_the_token_comes(
    setup, monkeypatch
):
    env = setup.provision("a", repository=SHOP, git=_git())
    create = setup.adapter.client.create_provider

    def made(*args: Any, **kwargs: Any) -> Any:
        assert setup.state.attached[tuple(env.split("."))] == []
        assert opens(setup.state, env, FORGE, "POST", f"/{VAULT}.git/git-receive-pack")
        return create(*args, **kwargs)

    monkeypatch.setattr(setup.adapter.client, "create_provider", made)
    setup.adapter.attach_git_credential(workspace_id=env, repository=VAULT, git=_git())
    assert _open(setup.state, env, FORGE, VAULT)
    assert not _open(setup.state, env, FORGE, SHOP)
    monkeypatch.undo()
    # Its owner takes it again: their token opens the repository of the clone.
    setup.adapter.attach_git_credential(
        workspace_id=env, repository=SHOP, git=_git(), repositories=(SHOP,)
    )
    assert _open(setup.state, env, FORGE, SHOP)
    assert not _open(setup.state, env, FORGE, VAULT)


def test_a_loan_whose_rule_is_not_written_gives_no_token(setup):
    env = setup.provision("a", repository=SHOP, git=_git())
    setup.state.failing_updates.add(env.split(".")[1])
    with pytest.raises(CodingEnvironmentError, match="not written"):
        setup.adapter.attach_git_credential(
            workspace_id=env, repository=VAULT, git=_git(name="lent")
        )
    assert setup.state.attached[tuple(env.split("."))] == []
    names = [
        p.metadata.annotations.get("abi.git-token")
        for p in setup.state.providers.values()
    ]
    assert "lent" not in names


def test_a_loan_works_with_no_policy_service_too():
    with fake_gateway() as (address, state):
        adapter = _adapter(address)
        env = adapter.provision_sandbox(_request(repository=SHOP, git=_git())).id
        assert adapter.sandbox_started(workspace_id=env)
        adapter.attach_git_credential(workspace_id=env, repository=VAULT, git=_git())
        assert _open(state, env, FORGE, VAULT) and not _open(state, env, FORGE, SHOP)
        state.failing_updates.add(env.split(".")[1])
        assert not adapter.sandbox_started(workspace_id=env, repositories=(SHOP,))
        adapter.close()


def test_a_take_over_pushes_to_the_repository_under_its_present_name(world):  # noqa: F811
    alice, bob = _owner(world, "alice"), _owner(world, "bob")
    for person in (alice, bob):
        with _for(world, person):
            world.ce.services.source_control.ensure_user(
                email=f"{person.id}@example.com", username=person.id
            )
    env = _provision(world, alice, repository="alice/old")
    world.ce.use_repository_names(lambda repository: "alice/new")
    lender = CallContext(principal=service_account("engine"), on_behalf_of=user(bob.id))
    with as_service_account("engine"):
        world.ce.revoke_git_credential(workspace_id=env)
        world.ce.hold(workspace_id=env)
        loan = world.ce.lend_git_credential(
            workspace_id=env, repository="alice/old", lender=lender
        )
    assert loan.url.endswith("/alice/old.git")
    for name in ("alice/old", "alice/new"):
        assert _open(world.state, env, FORGE, name)
    assert not _open(world.state, env, FORGE, "alice/vault")


# -- sandboxes that run already -------------------------------------------------------------


def _open_rule(endpoint: Any) -> None:
    """Git's routes of each repository, as the version before wrote them."""
    del endpoint.rules[:]
    for method, route in GIT_ROUTES:
        rule = endpoint.rules.add()
        rule.allow.method, rule.allow.path = method, f"/**/{route}"


def _as_before(setup: Setup, env: str, *profiles: str) -> None:
    """The sandbox and its workspace as the version before left them: one rule and
    the profiles with git's routes of each repository."""
    sandbox = setup.sandbox(env)
    policies = sandbox.spec.policy.network_policies
    for name in [n for n in policies if n.startswith("abi_git")]:
        del policies[name]
    policies["abi_git"].binaries.add(path="/usr/bin/git")
    own = policies["abi_git"].endpoints.add(host=FORGE[0], port=FORGE[1])
    held = [own]
    for name in profiles:
        held.append(setup.state.profiles[(env.split(".")[0], name)].endpoints[0])
    for endpoint in held:
        _open_rule(endpoint)
    sandbox.metadata.annotations[ANNOTATION_POLICY_HASH] = "before"
    sandbox.metadata.annotations.pop(ANNOTATION_GIT_REPOSITORIES, None)


@pytest.mark.parametrize(
    ("repository", "place", "other", "profile"),
    [
        (SHOP, FORGE, VAULT, GIT_PROFILE),
        (
            "github:acme/app",
            GITHUB,
            "acme/other",
            f"{FORGE_GIT_PROFILE_PREFIX}github",
        ),
    ],
)
@pytest.mark.parametrize("named", [True, False])
def test_a_loan_limits_a_sandbox_of_the_version_before(
    setup, monkeypatch, repository, place, other, profile, named
):
    """The usual loan: for the repository of the clone, before any reconcile."""
    kind = {"kind": GIT_REPO_TOKEN} if ":" in repository else {}
    own = repository.partition(":")[2] or repository
    env = setup.provision("a", repository=repository, git=_git(**kind))
    _as_before(setup, env, GIT_PROFILE, profile)
    assert _open(setup.state, env, place, other)
    create = setup.adapter.client.create_provider

    def made(*args: Any, **kwargs: Any) -> Any:
        # No provider is attached now: the profile itself, and the sandbox's rule.
        (endpoint,) = setup.state.profiles[(env.split(".")[0], profile)].endpoints
        assert [(r.allow.method, r.allow.path) for r in endpoint.rules] == [GIT_CLOSED]
        assert not _open(setup.state, env, place, other)
        return create(*args, **kwargs)

    monkeypatch.setattr(setup.adapter.client, "create_provider", made)
    setup.adapter.attach_git_credential(
        workspace_id=env,
        repository=repository,
        git=_git(principal="bob", **kind),
        repositories=(repository,) if named else (),
    )
    assert _open(setup.state, env, place, own)
    assert not _open(setup.state, env, place, other)


def _nothing_lent(setup: Setup, env: str) -> None:
    with pytest.raises(CodingEnvironmentError):
        setup.adapter.attach_git_credential(
            workspace_id=env,
            repository=SHOP,
            git=_git(name="lent"),
            repositories=(SHOP,),
        )
    assert setup.state.attached[setup.adapter.parse_environment(env)] == []
    assert "lent" not in [
        p.metadata.annotations.get("abi.git-token")
        for p in setup.state.providers.values()
    ]


def test_a_loan_into_a_sandbox_whose_old_rule_stays_gives_no_token(setup):
    env = setup.provision("a", repository=SHOP, git=_git())
    _as_before(setup, env, GIT_PROFILE)
    setup.state.failing_updates.add(env.split(".")[1])
    _nothing_lent(setup, env)


def test_a_loan_whose_profile_is_not_put_right_gives_no_token(setup, monkeypatch):
    env = setup.provision("a", repository=SHOP, git=_git())
    _as_before(setup, env, GIT_PROFILE)

    def down(*_a: Any, **_kw: Any) -> None:
        raise OpenShellError("the gateway is down", code="UNAVAILABLE")

    monkeypatch.setattr(setup.adapter.client, "import_profiles", down)
    _nothing_lent(setup, env)


@pytest.mark.parametrize("write_fails", [False, True])
def test_a_take_over_of_a_sandbox_of_the_version_before(world, write_fails):  # noqa: F811
    """With the policy service: the start of the hold writes the policy, and goes on
    when that fails. The loan does not."""
    writer = world.ce.sandbox_policy_writer()
    policies = SandboxPolicyService(
        store=SandboxPolicyStoreInMemoryAdapter(),
        writer=writer,
        guard=ServiceGuard(CATALOG, lambda: None),
        clock=SystemClock(),
        record=lambda *_: None,
    )
    writer.bind_source(policies)
    alice, bob = _owner(world, "alice"), _owner(world, "bob")
    for person in (alice, bob):
        with _for(world, person):
            world.ce.services.source_control.ensure_user(
                email=f"{person.id}@example.com", username=person.id
            )
    env = _provision(world, alice, repository="alice/app")
    sandbox = world.state.sandboxes[tuple(env.split("."))]
    _open_rule(sandbox.spec.policy.network_policies["abi_git"].endpoints[0])
    sandbox.metadata.annotations[ANNOTATION_POLICY_HASH] = "before"
    assert _open(world.state, env, FORGE, "alice/vault")
    if write_fails:
        world.state.failing_updates.add(env.split(".")[1])
    lender = CallContext(principal=service_account("engine"), on_behalf_of=user(bob.id))
    with as_service_account("engine"):
        world.ce.revoke_git_credential(workspace_id=env)
        world.ce.hold(workspace_id=env)
        with (
            pytest.raises(CodingEnvironmentError, match="not written")
            if write_fails
            else nullcontext()
        ):
            world.ce.lend_git_credential(
                workspace_id=env, repository="alice/app", lender=lender
            )
    lent = world.forge.git_token_names(bob.id)
    assert len(lent) == (0 if write_fails else 1)
    assert _open(world.state, env, FORGE, "alice/vault") is write_fails


def test_the_reconcile_limits_the_sandboxes_that_run_already(setup):
    env = setup.provision("a", repository=SHOP, git=_git())
    named = setup.provision(
        "b", repository="github:acme/app", git=_git(kind=GIT_REPO_TOKEN)
    )
    bare = setup.provision("c")
    github = f"{FORGE_GIT_PROFILE_PREFIX}github"
    for made in (env, named, bare):
        _as_before(setup, made, GIT_PROFILE, github)
    assert _open(setup.state, env, FORGE, VAULT)
    assert _open(setup.state, named, GITHUB, "acme/other")
    counts = setup.policies.reconcile()
    assert (counts["repaired"], counts["failed"], counts["backend_failed"]) == (3, 0, 0)
    assert _open(setup.state, env, FORGE, SHOP)
    assert not _open(setup.state, env, FORGE, VAULT)
    assert _open(setup.state, named, GITHUB, "acme/app")
    assert not _open(setup.state, named, GITHUB, "acme/other")
    assert not _open(setup.state, named, FORGE, SHOP)
    assert not _open(setup.state, bare, FORGE, SHOP)
    assert setup.policies.reconcile()["repaired"] == 0


def test_a_policy_that_met_another_writer_keeps_the_new_repositories(setup):
    env = setup.provision("a", repository=SHOP, git=_git())
    setup.state.conflicts[env.split(".")[1]] = 1
    assert setup.adapter.sandbox_started(
        workspace_id=env, repositories=(SHOP, "abi/store")
    )
    assert _open(setup.state, env, FORGE, "abi/store")


def test_the_hash_says_which_repositories_are_open(setup):
    hashes = {
        setup.policies.policy_for(Placement("org-1", "ws-1"), repositories).hash
        for repositories in ((), (SHOP,), (VAULT,), (SHOP, VAULT))
    }
    assert len(hashes) == 4
