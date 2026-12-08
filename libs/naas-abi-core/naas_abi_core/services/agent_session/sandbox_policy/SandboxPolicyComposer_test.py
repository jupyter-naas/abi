"""The composer: a pure function of the base, the documents and the grants."""

from __future__ import annotations

from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyComposer import (
    BLOCKED,
    HOST,
    OUTSIDE_BOUNDARY,
    compose,
    policy_hash,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    ANY_BINARY,
    SOURCE_ABI,
    SOURCE_PLATFORM,
    AllowedHost,
    HostPattern,
    PolicyBase,
    PolicyRule,
    SandboxPolicyDocument,
)

ORG = "abi:nexus:organization/org-1"
WS = ORG + "/nexus:workspace/ws-1"
PROJECT = WS + "/work:project/p-1"

BASE = PolicyBase(
    rules=(
        PolicyRule(
            name="abi_egress_0",
            host="pypi.org",
            port=443,
            binaries=("/usr/bin/python3",),
            source=SOURCE_PLATFORM,
        ),
        PolicyRule(
            name="abi_mcp",
            host="api.example.org",
            port=443,
            binaries=("/usr/local/bin/claude",),
            source=SOURCE_ABI,
        ),
        PolicyRule(
            name="abi_git",
            host="forge.example.org",
            port=443,
            binaries=("/usr/bin/git",),
            source=SOURCE_ABI,
        ),
    )
)


def hosts(policy) -> set[tuple[str, int]]:
    return {(r.host, r.port) for r in policy.rules}


def doc(container: str, **fields) -> SandboxPolicyDocument:
    return SandboxPolicyDocument(container=container, **fields)


def test_no_document_gives_the_base():
    policy = compose(BASE)
    assert policy.rules == tuple(sorted(BASE.rules, key=lambda r: r.name))
    assert policy.inactive == ()
    assert policy.hash == policy_hash(BASE.rules)
    # Empty documents change nothing either.
    empty = compose(BASE, [doc(ORG), doc(WS), doc(PROJECT)])
    assert empty.rules == policy.rules and empty.hash == policy.hash


def test_allowed_entries_of_each_level_are_added():
    policy = compose(
        BASE,
        [
            doc(ORG, allowed=(AllowedHost("a.example.com"),)),
            doc(WS, allowed=(AllowedHost("b.example.com", port=8443),)),
            doc(PROJECT, allowed=(AllowedHost("c.example.com"),)),
        ],
    )
    assert {
        ("a.example.com", 443),
        ("b.example.com", 8443),
        ("c.example.com", 443),
    } <= hosts(policy)
    sources = {r.host: r.source for r in policy.rules}
    assert sources["a.example.com"] == "organization"
    assert sources["b.example.com"] == "workspace"
    assert sources["c.example.com"] == "project"
    names = {r.host: r.name for r in policy.rules}
    assert names["a.example.com"].startswith("abi_org_")
    assert names["b.example.com"].startswith("abi_ws_")
    assert names["c.example.com"].startswith("abi_project_")


def test_an_entry_with_no_binaries_gets_the_default_list():
    policy = compose(BASE, [doc(WS, allowed=(AllowedHost("a.example.com"),))])
    rule = next(r for r in policy.rules if r.host == "a.example.com")
    assert rule.binaries == (ANY_BINARY,)
    narrow = PolicyBase(rules=(), default_binaries=("/usr/bin/curl",))
    rule = compose(narrow, [doc(WS, allowed=(AllowedHost("a.example.com"),))]).rules[0]
    assert rule.binaries == ("/usr/bin/curl",)


def test_a_block_wins_at_each_level():
    for level in (ORG, WS, PROJECT):
        documents = [
            doc(ORG, allowed=(AllowedHost("a.example.com"),)),
            doc(WS, allowed=(AllowedHost("b.example.com"),)),
            doc(PROJECT, allowed=(AllowedHost("c.example.com"),)),
        ]
        documents = [
            d.but(blocked=(HostPattern("*.example.com"),))
            if d.container == level
            else d
            for d in documents
        ]
        policy = compose(BASE, documents)
        assert not {"a.example.com", "b.example.com", "c.example.com"} & {
            h for h, _ in hosts(policy)
        }, level
        reasons = {i.rule.host: (i.reason, i.detail) for i in policy.inactive}
        owner = {ORG: "organization", WS: "workspace", PROJECT: "project"}[level]
        assert reasons["a.example.com"] == (
            BLOCKED,
            f"Blocked by the {owner} (*.example.com)",
        )


def test_a_block_removes_a_platform_rule_but_never_abi_own():
    policy = compose(
        BASE,
        [
            doc(
                WS,
                blocked=(
                    HostPattern("pypi.org"),
                    HostPattern("forge.example.org"),
                    HostPattern("*.example.org"),
                ),
            )
        ],
    )
    assert ("pypi.org", 443) not in hosts(policy)
    assert ("forge.example.org", 443) in hosts(policy)
    assert ("api.example.org", 443) in hosts(policy)
    assert [i.rule.name for i in policy.inactive] == ["abi_egress_0"]


def test_a_block_matches_a_platform_host_with_capital_letters():
    base = PolicyBase(
        rules=(
            PolicyRule(
                name="abi_egress_0",
                host="API.GitHub.com",
                port=443,
                binaries=("/usr/bin/curl",),
                source=SOURCE_PLATFORM,
            ),
            PolicyRule(
                name="abi_egress_1",
                host="Files.Example.Net",
                port=443,
                binaries=("/usr/bin/curl",),
                source=SOURCE_PLATFORM,
            ),
        )
    )
    policy = compose(
        base,
        [
            doc(
                ORG,
                blocked=(HostPattern("api.github.com"), HostPattern("*.example.net")),
            )
        ],
    )
    assert policy.rules == ()
    assert sorted(i.rule.name for i in policy.inactive) == [
        "abi_egress_0",
        "abi_egress_1",
    ]
    assert all(i.reason == BLOCKED for i in policy.inactive)


def test_port_matching():
    documents = [
        doc(
            WS,
            allowed=(
                AllowedHost("a.example.com", port=443),
                AllowedHost("a.example.com", port=8443),
                AllowedHost("b.example.com", port=443),
            ),
            blocked=(HostPattern("a.example.com", 8443), HostPattern("b.example.com")),
        )
    ]
    policy = compose(BASE, documents)
    assert ("a.example.com", 443) in hosts(policy)
    assert ("a.example.com", 8443) not in hosts(policy)
    assert ("b.example.com", 443) not in hosts(policy)


def test_star_patterns():
    allowed = (
        AllowedHost("deep.api.example.com"),
        AllowedHost("example.com"),
        AllowedHost("*.example.net"),
        AllowedHost("*.other.com"),
    )
    policy = compose(
        BASE,
        [
            doc(
                WS,
                allowed=allowed,
                # Any depth under example.com, not example.com itself; one host
                # under example.net, which the allowed *.example.net lets through.
                blocked=(HostPattern("*.example.com"), HostPattern("x.example.net")),
            )
        ],
    )
    got = {h for h, _ in hosts(policy)}
    assert "deep.api.example.com" not in got
    assert "example.com" in got
    assert "*.example.net" not in got
    assert "*.other.com" in got


def test_the_boundary_leaves_out_what_is_outside():
    floor = doc(
        ORG,
        may_allow=(HostPattern("*.example.com"),),
        allowed=(AllowedHost("a.example.com"),),
    )
    policy = compose(
        BASE,
        [floor, doc(WS, allowed=(AllowedHost("b.example.com"), AllowedHost("x.test")))],
        grants=[AllowedHost("grant.test")],
    )
    got = {h for h, _ in hosts(policy)}
    assert {"a.example.com", "b.example.com"} <= got
    assert "x.test" not in got and "grant.test" not in got
    # The base is not bounded.
    assert "pypi.org" in got
    outside = {i.rule.host: i for i in policy.inactive}
    assert outside["x.test"].reason == OUTSIDE_BOUNDARY
    assert "may_allow: *.example.com" in outside["x.test"].detail


def test_the_boundary_holds_a_grant_with_capital_letters():
    floor = doc(ORG, may_allow=(HostPattern("*.example.com"),))
    policy = compose(BASE, [floor], grants=[AllowedHost("Docs.Example.com")])
    assert policy.inactive == ()


def test_an_empty_boundary_holds_everything():
    policy = compose(BASE, [doc(ORG), doc(WS, allowed=(AllowedHost("x.test"),))])
    assert ("x.test", 443) in hosts(policy)


def test_grants_are_added_and_blocked_like_entries():
    policy = compose(
        BASE,
        [doc(PROJECT, blocked=(HostPattern("no.example.com"),))],
        grants=[AllowedHost("yes.example.com"), AllowedHost("no.example.com")],
    )
    got = {r.host: r for r in policy.rules}
    assert got["yes.example.com"].source == "grant"
    assert got["yes.example.com"].name.startswith("abi_grant_")
    assert "no.example.com" not in got


def test_deterministic_with_its_hash():
    documents = [
        doc(ORG, allowed=(AllowedHost("b.example.com"), AllowedHost("a.example.com"))),
        doc(WS, allowed=(AllowedHost("c.example.com"),)),
    ]
    first = compose(BASE, documents)
    again = compose(BASE, list(documents))
    assert first == again
    assert [r.name for r in first.rules] == sorted(r.name for r in first.rules)
    changed = compose(
        BASE, [documents[0], doc(WS, allowed=(AllowedHost("d.example.com"),))]
    )
    assert changed.hash != first.hash
    # A note is not enforced: it does not change the hash.
    noted = compose(
        BASE,
        [documents[0], doc(WS, allowed=(AllowedHost("c.example.com", note="Why"),))],
    )
    assert noted.hash == first.hash


def test_the_same_entry_at_two_levels_is_one_rule():
    entry = AllowedHost("a.example.com")
    policy = compose(BASE, [doc(ORG, allowed=(entry,)), doc(WS, allowed=(entry,))])
    assert [r.host for r in policy.rules].count("a.example.com") == 1


def test_an_entry_or_a_grant_for_the_host_is_left_out():
    """Stored before ABI refused them: no level's entry and no grant reaches
    the host that the sandbox runs on. ABI's own rules and the platform's
    configured ones are not entries: they stay."""
    base = PolicyBase(
        rules=(
            *BASE.rules,
            PolicyRule(
                name="abi_git_local",
                host="host.openshell.internal",
                port=23000,
                binaries=("/usr/bin/git",),
                source=SOURCE_ABI,
            ),
            PolicyRule(
                name="abi_egress_1",
                host="localhost",
                port=8080,
                binaries=("/usr/bin/python3",),
                source=SOURCE_PLATFORM,
            ),
        )
    )
    tcp = {"protocol": "tcp", "access": "full"}
    policy = compose(
        base,
        [
            doc(ORG, allowed=(AllowedHost("localhost", port=6379, **tcp),)),
            doc(
                WS,
                allowed=(
                    AllowedHost("host.openshell.internal", port=5432, **tcp),
                    AllowedHost("api.example.com"),
                ),
            ),
            doc(PROJECT, allowed=(AllowedHost("*.docker.internal", port=80),)),
        ],
        grants=[
            AllowedHost(
                "metadata.google.internal", port=80, binaries=("/usr/bin/curl",)
            )
        ],
    )
    assert hosts(policy) == {
        ("pypi.org", 443),
        ("api.example.org", 443),
        ("forge.example.org", 443),
        ("host.openshell.internal", 23000),
        ("localhost", 8080),
        ("api.example.com", 443),
    }
    left_out = {(i.rule.host, i.rule.port): i for i in policy.inactive}
    assert set(left_out) == {
        ("localhost", 6379),
        ("host.openshell.internal", 5432),
        ("*.docker.internal", 80),
        ("metadata.google.internal", 80),
    }
    assert {i.reason for i in left_out.values()} == {HOST}
    assert ".docker.internal)" in left_out[("*.docker.internal", 80)].detail


def test_a_platform_block_removes_every_rule_but_abi_own():
    base = PolicyBase(
        rules=BASE.rules,
        blocked=(
            HostPattern("pypi.org"),
            HostPattern("*.example.org"),
            HostPattern("x.test", 8080),
        ),
    )
    policy = compose(
        base,
        [doc(ORG, allowed=(AllowedHost("x.test", port=8080), AllowedHost("x.test")))],
        grants=[AllowedHost("a.example.org", binaries=("/usr/bin/curl",))],
    )
    assert hosts(policy) == {
        ("api.example.org", 443),
        ("forge.example.org", 443),
        ("x.test", 443),
    }
    details = {
        (i.rule.host, i.rule.port): (i.reason, i.detail) for i in policy.inactive
    }
    assert details == {
        ("pypi.org", 443): (BLOCKED, "Blocked by the platform (pypi.org)"),
        ("x.test", 8080): (BLOCKED, "Blocked by the platform (x.test:8080)"),
        ("a.example.org", 443): (BLOCKED, "Blocked by the platform (*.example.org)"),
    }


# -- public addresses only ------------------------------------------------------------


def test_the_rules_of_entries_and_grants_are_public_only():
    """Any name may resolve to a private address: each rule of a person (an
    entry at any level, a grant) is limited to the public addresses; the
    operator's rules (the platform's egress, ABI's own) are not."""
    policy = compose(
        BASE,
        [
            doc(ORG, allowed=(AllowedHost("org.example.com"),)),
            doc(
                WS,
                allowed=(
                    AllowedHost(
                        "10-0-0-1.nip.io", port=5432, protocol="tcp", access="full"
                    ),
                ),
            ),
            doc(PROJECT, allowed=(AllowedHost("project.example.com"),)),
        ],
        grants=[AllowedHost("granted.example.com", binaries=("/usr/bin/curl",))],
    )
    limited = {r.host: r.public_only for r in policy.rules}
    assert limited == {
        "pypi.org": False,
        "api.example.org": False,
        "forge.example.org": False,
        "org.example.com": True,
        "10-0-0-1.nip.io": True,
        "project.example.com": True,
        "granted.example.com": True,
    }


def test_the_hash_covers_the_public_only_limit():
    """A sandbox whose rules lacked the limit gets a new hash, so the
    reconcile writes its policy again."""
    (rule,) = compose(
        PolicyBase(), [doc(WS, allowed=(AllowedHost("a.example.com"),))]
    ).rules
    assert rule.public_only
    unlimited = PolicyRule(**{**rule.__dict__, "public_only": False})
    assert policy_hash([rule]) != policy_hash([unlimited])
