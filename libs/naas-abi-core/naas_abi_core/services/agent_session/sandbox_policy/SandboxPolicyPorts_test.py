"""The checks of a sandbox policy document, and its containers."""

from __future__ import annotations

import pytest

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    InvalidContentError,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    AllowedHost,
    HostPattern,
    Placement,
    SandboxPolicyDocument,
    canonical_container,
    check_document,
    holds,
    placement_of,
)

ORG = "abi:nexus:organization/org-1"
WS = ORG + "/nexus:workspace/ws-1"
PROJECT = WS + "/work:project/p-1"


def check(container=WS, floor=None, **fields):
    return check_document(SandboxPolicyDocument(container=container, **fields), floor)


@pytest.mark.parametrize(
    "host",
    [
        "example.com",
        "API.Example.com",
        "*.example.com",
        "a-b.c.example.co",
        "localhost",
    ],
)
def test_good_hosts(host):
    checked = check(allowed=(AllowedHost(host),))
    assert checked.allowed[0].host == host.lower()


@pytest.mark.parametrize(
    "host",
    [
        "",
        "*.com",
        "*",
        "a.*.example.com",
        "10.0.0.1",
        "exa mple.com",
        "-bad.example.com",
        "https://example.com",
        "example.com/path",
        "a" * 300 + ".com",
    ],
)
def test_bad_hosts(host):
    with pytest.raises(InvalidContentError):
        check(allowed=(AllowedHost(host),))
    with pytest.raises(InvalidContentError):
        check(blocked=(HostPattern(host),))


@pytest.mark.parametrize("port", [0, -1, 65536, "443", True])
def test_bad_ports(port):
    with pytest.raises(InvalidContentError):
        check(allowed=(AllowedHost("example.com", port=port),))


def test_binaries_are_absolute_paths_sorted_once():
    checked = check(
        allowed=(
            AllowedHost(
                "example.com",
                binaries=("/usr/bin/python3", "/usr/bin/*", "/usr/bin/python3"),
            ),
        )
    )
    assert checked.allowed[0].binaries == ("/usr/bin/*", "/usr/bin/python3")


@pytest.mark.parametrize(
    "binary", ["python3", "./python3", "/usr/../bin/sh", "/usr/./bin/sh", "", "/a b"]
)
def test_bad_binaries(binary):
    with pytest.raises(InvalidContentError):
        check(allowed=(AllowedHost("example.com", binaries=(binary,)),))


def test_protocol_and_access():
    checked = check(
        allowed=(
            AllowedHost(
                "db.example.com", port=5432, protocol="tcp", access="read-only"
            ),
            AllowedHost("example.com", access="read-only"),
        )
    )
    assert checked.allowed[0].access == "full"  # a tcp connection is not inspected
    assert checked.allowed[1].access == "read-only"
    with pytest.raises(InvalidContentError, match="protocol"):
        check(allowed=(AllowedHost("example.com", protocol="udp"),))
    with pytest.raises(InvalidContentError, match="access"):
        check(allowed=(AllowedHost("example.com", access="write"),))


def test_only_the_organisation_sets_the_floor_fields():
    with pytest.raises(InvalidContentError, match="may_allow"):
        check(WS, may_allow=(HostPattern("*.example.com"),))
    with pytest.raises(InvalidContentError, match="access_requests"):
        check(PROJECT, access_requests=False)
    floor = check(ORG, may_allow=(HostPattern("*.example.com"),), access_requests=False)
    assert floor.access_requests is False


def test_an_entry_the_organisation_blocks_is_refused():
    floor = SandboxPolicyDocument(
        container=ORG, blocked=(HostPattern("*.bad.example"),)
    )
    with pytest.raises(
        InvalidContentError, match=r"blocked by the organization \(\*\.bad"
    ):
        check(WS, floor, allowed=(AllowedHost("x.bad.example"),))
    with pytest.raises(InvalidContentError):
        check(PROJECT, floor, allowed=(AllowedHost("*.bad.example"),))
    check(WS, floor, allowed=(AllowedHost("good.example"),))


def test_an_entry_outside_the_boundary_names_it():
    floor = SandboxPolicyDocument(
        container=ORG, may_allow=(HostPattern("*.example.com"), HostPattern("pypi.org"))
    )
    with pytest.raises(
        InvalidContentError,
        match=r"evil\.test:443 is outside the organization's boundary "
        r"\(may_allow: \*\.example\.com, pypi\.org\)",
    ):
        check(WS, floor, allowed=(AllowedHost("evil.test"),))
    check(WS, floor, allowed=(AllowedHost("a.example.com"), AllowedHost("pypi.org")))
    # The organisation's own entries are inside its own boundary too.
    with pytest.raises(InvalidContentError, match="boundary"):
        check(
            ORG, may_allow=(HostPattern("pypi.org"),), allowed=(AllowedHost("x.test"),)
        )


def test_an_empty_boundary_is_none():
    check(WS, SandboxPolicyDocument(container=ORG), allowed=(AllowedHost("x.test"),))


def test_duplicates_go():
    checked = check(
        allowed=(AllowedHost("Example.com"), AllowedHost("example.com")),
        blocked=(HostPattern("x.test"), HostPattern("X.test")),
    )
    assert len(checked.allowed) == 1 and len(checked.blocked) == 1


def test_containers():
    assert placement_of(ORG) == Placement("org-1")
    assert placement_of(WS) == Placement("org-1", "ws-1")
    assert placement_of(PROJECT) == Placement("org-1", "ws-1", "p-1")
    assert placement_of(PROJECT).chain() == (ORG, WS, PROJECT)
    assert canonical_container(WS) == WS
    for bad in (None, "", "abi:platform", "abi:nexus:organization/o/x:thing/y", "nope"):
        with pytest.raises(InvalidContentError):
            placement_of(bad)


def test_what_a_container_holds():
    sandbox = Placement("org-1", "ws-1", "p-1")
    assert holds(None, sandbox)
    assert holds(ORG, sandbox) and holds(WS, sandbox) and holds(PROJECT, sandbox)
    assert not holds("abi:nexus:organization/org-2", sandbox)
    assert not holds(ORG + "/nexus:workspace/ws-2", sandbox)
    assert not holds(WS + "/work:project/p-2", sandbox)
    assert not holds(PROJECT, Placement("org-1", "ws-1"))
