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
    host_refusal,
    names_the_host,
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
        "intranet",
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


# -- the host that the sandbox runs on ------------------------------------------------

# Each name reaches the host or a loopback, as an allowed entry names it.
THE_HOST = [
    "host.openshell.internal",
    "HOST.OpenShell.Internal",
    "host.docker.internal",
    "host.containers.internal",
    "gateway.docker.internal",
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "openshell.localhost",
    "a.b.localhost",
    "metadata.google.internal",
    # A star that lets one of them through.
    "*.openshell.internal",
    "*.docker.internal",
    "*.a.localhost",
    "*.google.internal",
]


@pytest.mark.parametrize("host", THE_HOST)
@pytest.mark.parametrize("container", [ORG, WS, PROJECT])
def test_no_level_allows_the_host(container, host):
    with pytest.raises(InvalidContentError) as refused:
        check(container=container, allowed=(AllowedHost(host, port=5432),))
    assert "reaches the host that the sandbox runs on" in str(refused.value)


@pytest.mark.parametrize("protocol", ["rest", "tcp"])
def test_the_host_is_refused_on_any_port_and_protocol(protocol):
    for port in (80, 443, 5432, 17670):
        with pytest.raises(InvalidContentError):
            check(
                allowed=(
                    AllowedHost(
                        "host.openshell.internal", port=port, protocol=protocol
                    ),
                )
            )


@pytest.mark.parametrize(
    "host",
    [
        "example.com",
        "*.example.com",
        "internal.example.com",
        "openshell.internal.example.com",
        "localhost.example.com",
        "mylocalhost",
        "host.openshell.internal.example.com",
        "*.internal.example.com",
        "metadata.google.com",
    ],
)
def test_other_hosts_are_not_the_host(host):
    assert names_the_host(host) is None
    assert host_refusal(host) is None
    check(allowed=(AllowedHost(host),))


@pytest.mark.parametrize(
    "host", ["host.openshell.internal", "localhost", "*.openshell.internal"]
)
def test_a_block_and_the_boundary_may_name_the_host(host):
    """An organisation blocks the host by name: the check takes it."""
    checked = check(
        container=ORG,
        blocked=(HostPattern(host),),
        may_allow=(HostPattern("*.example.com"), HostPattern(host, port=22)),
    )
    assert checked.blocked == (HostPattern(host.lower()),)


def test_a_stored_entry_for_the_host_stays_and_a_new_one_is_refused():
    """An entry stored before the check stays (the composer leaves it out), so
    a save of other changes is not refused; a second entry for the host is."""
    stored = AllowedHost("host.openshell.internal", port=5432, protocol="tcp")
    kept = check_document(
        SandboxPolicyDocument(
            container=WS, allowed=(stored, AllowedHost("api.example.com"))
        ),
        kept=(stored,),
    )
    assert [e.host for e in kept.allowed] == [
        "host.openshell.internal",
        "api.example.com",
    ]
    with pytest.raises(InvalidContentError):
        check_document(
            SandboxPolicyDocument(
                container=WS,
                allowed=(stored, AllowedHost("host.openshell.internal", port=6379)),
            ),
            kept=(stored,),
        )


def test_the_refusal_names_the_host():
    why = host_refusal("*.openshell.internal")
    assert why is not None
    assert "host.openshell.internal" in why


@pytest.mark.parametrize("container", [ORG, WS, PROJECT])
def test_no_level_allows_what_the_platform_blocks(container):
    blocks = (HostPattern("*.internal.example"), HostPattern("db.example.com", 5432))
    for entry in (
        AllowedHost("a.internal.example"),
        AllowedHost("db.example.com", 5432),
    ):
        with pytest.raises(InvalidContentError, match="blocked by the platform"):
            check_document(
                SandboxPolicyDocument(container=container, allowed=(entry,)),
                platform_blocked=blocks,
            )
    # Another port, another host: allowed. One stored before the block stays.
    stored = AllowedHost("a.internal.example")
    checked = check_document(
        SandboxPolicyDocument(
            container=container,
            allowed=(stored, AllowedHost("db.example.com", 443)),
        ),
        kept=(stored,),
        platform_blocked=blocks,
    )
    assert len(checked.allowed) == 2


# -- public addresses -------------------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    [
        "93.184.215.14",
        "8.8.8.8",
        "1.1.1.1",
        "172.15.255.255",
        "172.32.0.1",
        "2606:4700:4700::1111",
        "2a00:1450:4007::64",
    ],
)
def test_a_public_address_is_in_the_list(address):
    import ipaddress

    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        PUBLIC_ADDRESSES,
    )

    ip = ipaddress.ip_address(address)
    assert any(ip in ipaddress.ip_network(n) for n in PUBLIC_ADDRESSES)


@pytest.mark.parametrize(
    "address",
    [
        "10.1.2.3",
        "172.17.0.1",
        "172.21.0.2",
        "192.168.1.1",  # private, Docker
        "127.0.0.1",
        "0.1.2.3",
        "169.254.169.254",  # loopback, metadata
        "100.64.0.1",
        "198.18.0.8",  # shared, OpenShell's synthetic
        "192.0.2.1",
        "198.51.100.1",
        "203.0.113.1",
        "224.0.0.1",
        "255.255.255.255",
        "::1",
        "fd00::1",
        "fe80::1",
        "::ffff:10.0.0.1",
        "64:ff9b::a00:1",
        "2001:db8::1",
        "2002:a00:1::1",
        "2001::1",
    ],
)
def test_no_private_or_reserved_address_is_in_the_list(address):
    import ipaddress

    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        PUBLIC_ADDRESSES,
    )

    ip = ipaddress.ip_address(address)
    assert not any(
        ip.version == n.version and ip in n
        for n in map(ipaddress.ip_network, PUBLIC_ADDRESSES)
    )


def test_the_public_list_never_names_a_range_that_openshell_always_blocks():
    """OpenShell refuses an ``allowed_ips`` entry in loopback, link-local or
    unspecified ranges: none is in the list, and none overlaps another."""
    import ipaddress

    from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
        PUBLIC_ADDRESSES,
    )

    networks = [ipaddress.ip_network(n) for n in PUBLIC_ADDRESSES]
    for blocked in (
        "127.0.0.0/8",
        "169.254.0.0/16",
        "0.0.0.0/8",
        "::1/128",
        "fe80::/10",
    ):
        b = ipaddress.ip_network(blocked)
        assert not any(n.version == b.version and n.overlaps(b) for n in networks)
    for i, a in enumerate(networks):
        for b in networks[i + 1 :]:
            assert a.version != b.version or not a.overlaps(b)
