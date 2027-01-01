"""Sandbox policy: the domain (no adapter import).

People set the hosts an agent's sandbox may reach, for an organisation, a
workspace and a project. Each of these containers holds at most one
``SandboxPolicyDocument``:

* the organisation's is the **floor**: ``blocked`` hosts, ``may_allow`` (the
  boundary: when it is not empty, every host allowed below the organisation
  must be inside it), ``allowed`` hosts, ``access_requests`` (whether a
  sandbox may ask for more; on by default) and ``direct_on_machines``
  (whether an agent may run directly as its user, with no sandbox, on the
  user's own enrolled machine; off by default);
* a workspace's and a project's hold ``allowed`` and ``blocked`` hosts.

A block at any level wins. ABI composes the documents of a sandbox's
organisation, workspace and project with the platform's base into one full
policy (``SandboxPolicyComposer``) and writes it to the sandbox
(``SandboxPolicyWriter``).

**Host patterns.** An exact host name (``api.example.com``), or ``*.`` and a
domain of at least two labels (``*.example.com``; ``*.com`` is refused, as the
sandbox refuses it). Names are lowercase; an address is not a host name.
An allowed entry never names the host that the sandbox runs on
(``HOST_NAMES``: ``host.openshell.internal``, ``localhost`` and the like); a
``blocked`` or a ``may_allow`` entry may.

**Public addresses only.** Any name can resolve to a private address (a DNS
record that a person controls, ``10-0-0-1.nip.io``): no name list closes
that. So each rule from an ``allowed`` entry or a grant is ``public_only``:
the sandbox connects only when the name resolves to an address in
``PUBLIC_ADDRESSES`` (no private, shared, loopback, link-local, documentation,
benchmark, multicast or reserved range). The platform's rules (the configured
egress list) and ABI's own are the operator's: they are not limited.

* In an ``allowed`` entry, ``*.example.com`` lets through one label under the
  domain (``api.example.com``, not ``a.b.example.com`` nor ``example.com``),
  as the sandbox matches it.
* In a ``blocked`` or a ``may_allow`` entry, ``*.example.com`` names every
  host under the domain, at any depth (not ``example.com`` itself).
* A ``blocked`` entry makes inactive each allowed entry that would let through
  one of the hosts it names (``pattern_overlaps``), on its port or, with no
  port, on any. A ``may_allow`` entry holds an allowed entry when it names
  every host that entry lets through (``pattern_covers``), on its port or any.
"""

from __future__ import annotations

import ipaddress
import re
from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Protocol

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    InvalidContentError,
)
from naas_abi_core.services.iam.names import (
    PLATFORM,
    UNRESOLVED,
    container_name,
    parse_container,
)

ORGANIZATION = "organization"
WORKSPACE = "workspace"
PROJECT = "project"
LEVELS = (ORGANIZATION, WORKSPACE, PROJECT)

PROTOCOLS = ("rest", "tcp")
ACCESS = ("read-only", "read-write", "full")
DEFAULT_PORT = 443
DEFAULT_PROTOCOL = "rest"
DEFAULT_ACCESS = "read-write"
# OpenShell 0.1.10 matches a binary path with a glob (``*`` one segment,
# ``**`` any): ``/**`` is any binary. A rule with no binary lets no process
# through. An allowed entry with no binaries gets the platform's list
# (``PolicyBase.default_binaries``), this one by default.
ANY_BINARY = "/**"

MAX_ENTRIES = 200
MAX_BINARIES = 32
MAX_PATH = 1024
MAX_NOTE = 500
MAX_HOST = 253

_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_PATH = re.compile(r"/[\x21-\x7e]*")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

# The container steps of a sandbox policy: (service, type) -> level.
_STEPS = {
    ("nexus", "organization"): ORGANIZATION,
    ("nexus", "workspace"): WORKSPACE,
    ("work", "project"): PROJECT,
}


# -- errors -----------------------------------------------------------------------------


class PolicyWriteConflict(Exception):
    """The sandbox changed since it was read (its resource version): read it
    again, compose again, write again."""


class DraftNotPending(Exception):
    """An answer to a draft chunk that the sandbox no longer holds as pending
    (answered meanwhile, or gone with its sandbox)."""


# -- where ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Placement:
    """Where a sandbox is, or a policy applies: ABI ids, empty for none."""

    organization: str = ""
    workspace: str = ""
    project: str = ""

    @property
    def level(self) -> str:
        if self.project:
            return PROJECT
        if self.workspace:
            return WORKSPACE
        return ORGANIZATION

    def organization_container(self) -> str | None:
        if not self.organization:
            return None
        return container_name("nexus", "organization", self.organization)

    def workspace_container(self) -> str | None:
        if not self.workspace:
            return None
        return container_name(
            "nexus",
            "workspace",
            self.workspace,
            parent=self.organization_container() or PLATFORM,
        )

    def project_container(self) -> str | None:
        workspace = self.workspace_container()
        if not self.project or workspace is None:
            return None
        return container_name("work", "project", self.project, parent=workspace)

    def container(self) -> str:
        """The innermost container."""
        found = (
            self.project_container()
            or self.workspace_container()
            or self.organization_container()
        )
        if found is None:
            raise InvalidContentError("A sandbox policy needs a container")
        return found

    def chain(self) -> tuple[str, ...]:
        """The containers whose documents apply, the organisation first."""
        return tuple(
            c
            for c in (
                self.organization_container(),
                self.workspace_container(),
                self.project_container(),
            )
            if c is not None
        )


def placement_of(container: str | None) -> Placement:
    """The placement of an organisation, a workspace or a project container,
    else ``InvalidContentError``."""
    refused = InvalidContentError(
        "A sandbox policy belongs to an organization, a workspace or a project: "
        "make the call in its container"
    )
    if not container or container in (PLATFORM, UNRESOLVED):
        raise refused
    try:
        steps = parse_container(container)
    except ValueError:
        raise refused from None
    kinds = [_STEPS.get((s.service, s.type)) for s in steps]
    values = {kind: step.value for kind, step in zip(kinds, steps) if kind}
    if None in kinds or kinds not in (
        [ORGANIZATION],
        [ORGANIZATION, WORKSPACE],
        [WORKSPACE],
        [ORGANIZATION, WORKSPACE, PROJECT],
        [WORKSPACE, PROJECT],
    ):
        raise refused
    return Placement(
        organization=values.get(ORGANIZATION, ""),
        workspace=values.get(WORKSPACE, ""),
        project=values.get(PROJECT, ""),
    )


def canonical_container(container: str | None) -> str:
    """The container's name as ABI writes it (``InvalidContentError``)."""
    return placement_of(container).container()


def enclosing_placement(container: str) -> Placement | None:
    """The organisation, workspace or project that ``container`` is, or is
    in: its first steps of these kinds (``abi:nexus:workspace/W/x:y/Z`` is in
    workspace ``W``). None for a container in none of them (the platform, a
    service's own). ``InvalidContentError`` for a name that does not parse,
    or the unresolved container."""
    refused = InvalidContentError(f"Not a container: {container[:200]!r}")
    if container == UNRESOLVED:
        raise refused
    try:
        steps = parse_container(container)
    except ValueError:
        raise refused from None
    leading: list[tuple[str, str]] = []
    for step in steps:
        kind = _STEPS.get((step.service, step.type))
        if kind is None:
            break
        leading.append((kind, step.value))
    if not leading:
        return None
    first = [kind for kind, _ in leading]
    if first not in (
        [ORGANIZATION],
        [ORGANIZATION, WORKSPACE],
        [WORKSPACE],
        [ORGANIZATION, WORKSPACE, PROJECT],
        [WORKSPACE, PROJECT],
    ):
        raise refused
    values = dict(leading)
    return Placement(
        organization=values.get(ORGANIZATION, ""),
        workspace=values.get(WORKSPACE, ""),
        project=values.get(PROJECT, ""),
    )


def holds(container: str | None, placement: Placement) -> bool:
    """Whether a sandbox at ``placement`` is in ``container`` (None: any): an
    organisation holds its workspaces' sandboxes, a workspace its projects'."""
    if container is None:
        return True
    return within(placement_of(container), placement)


def within(where: Placement, placement: Placement) -> bool:
    """Whether a sandbox at ``placement`` is in the organisation, workspace
    or project ``where``."""
    if where.organization != placement.organization:
        return False
    if where.workspace and where.workspace != placement.workspace:
        return False
    return not where.project or where.project == placement.project


# -- entries ----------------------------------------------------------------------------


@dataclass(frozen=True)
class AllowedHost:
    """A host the sandboxes of a container may reach. ``binaries``: absolute
    paths (a glob such as ``/usr/bin/*`` too); none: the platform's default
    list. ``protocol`` ``rest`` (HTTP, inspected) or ``tcp`` (the connection,
    not inspected: its ``access`` is ``full``). ``access``: ``read-only``,
    ``read-write`` or ``full``."""

    host: str
    port: int = DEFAULT_PORT
    binaries: tuple[str, ...] = ()
    protocol: str = DEFAULT_PROTOCOL
    access: str = DEFAULT_ACCESS
    note: str = ""

    @property
    def label(self) -> str:
        return f"{self.host}:{self.port}"


@dataclass(frozen=True)
class HostPattern:
    """A ``blocked`` or a ``may_allow`` entry: a host pattern, and a port
    (none: every port)."""

    host: str
    port: int | None = None

    @property
    def label(self) -> str:
        return self.host if self.port is None else f"{self.host}:{self.port}"


@dataclass(frozen=True)
class SandboxPolicyDocument:
    """The sandbox policy of one container. ``version``: the store's
    compare-and-set version (0: never stored). ``may_allow``,
    ``access_requests`` and ``direct_on_machines`` are the organisation's
    only."""

    container: str
    allowed: tuple[AllowedHost, ...] = ()
    blocked: tuple[HostPattern, ...] = ()
    may_allow: tuple[HostPattern, ...] = ()
    access_requests: bool = True
    # The organisation's switch "run directly as the user" on its people's
    # enrolled machines (off: every agent on a machine runs in its sandbox).
    direct_on_machines: bool = False
    version: int = 0
    updated_by: str = ""
    updated_at: datetime | None = None

    @property
    def level(self) -> str:
        return placement_of(self.container).level

    def but(self, **changes: Any) -> SandboxPolicyDocument:
        return replace(self, **changes)


# -- checks -----------------------------------------------------------------------------


def check_host(value: object, where: str) -> str:
    """A host pattern, lowercased, else ``InvalidContentError``."""
    if not isinstance(value, str):
        raise InvalidContentError(f"{where}: a host is a string")
    host = value.strip().lower()
    wildcard = host.startswith("*.")
    name = host[2:] if wildcard else host
    labels = name.split(".")
    if (
        not name
        or len(host) > MAX_HOST
        or not all(_LABEL.fullmatch(label) for label in labels)
    ):
        raise InvalidContentError(
            f"{where}: {value!r} is not a host name, or '*.' and a domain"
        )
    if not any(c.isalpha() for c in labels[-1]):
        raise InvalidContentError(f"{where}: {value!r} is an address, not a host name")
    if wildcard and len(labels) < 2:
        raise InvalidContentError(
            f"{where}: {value!r} names a whole top-level domain: write '*.' and a "
            "domain of two labels at least"
        )
    return host


def check_port(value: object, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value < 65536:
        raise InvalidContentError(f"{where}: a port is a number from 1 to 65535")
    return value


def check_binaries(values: Iterable[object], where: str) -> tuple[str, ...]:
    found: list[str] = []
    for value in values:
        if (
            not isinstance(value, str)
            or len(value) > MAX_PATH
            or not _PATH.fullmatch(value)
            or "/../" in value + "/"
            or "/./" in value + "/"
        ):
            raise InvalidContentError(
                f"{where}: a binary is an absolute path (a glob such as /usr/bin/* "
                f"too), with no '..' or '.' segment: {str(value)[:80]!r}"
            )
        if value not in found:
            found.append(value)
    if len(found) > MAX_BINARIES:
        raise InvalidContentError(f"{where}: at most {MAX_BINARIES} binaries")
    return tuple(sorted(found))


def _note(value: object, where: str) -> str:
    if not isinstance(value, str):
        raise InvalidContentError(f"{where}: a note is a string")
    note = value.strip()
    if len(note) > MAX_NOTE or _CONTROL.search(note.replace("\n", " ")):
        raise InvalidContentError(
            f"{where}: a note has at most {MAX_NOTE} characters, no control character"
        )
    return note


# -- the host ---------------------------------------------------------------------------

# The names that a sandbox reaches the host it runs on by, or a loopback.
# OpenShell's Docker and Podman drivers map ``host.openshell.internal``,
# ``host.docker.internal`` and ``host.containers.internal`` to the host: with
# the supervisor on the host's network, that is the host's own 127.0.0.1,
# where its databases and APIs listen. A container's /etc/hosts names its
# loopback ``localhost``, ``ip6-localhost`` and ``ip6-loopback``; every name
# under ``localhost`` is a loopback too (RFC 6761). ``metadata.google.internal``
# is the metadata server of a cloud host. No allowed entry names one of them:
# ABI's own rules (the forge, the MCP endpoint) are not entries, and the
# platform's configured egress list is the operator's.
HOST_NAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "host.openshell.internal",
        "host.docker.internal",
        "host.containers.internal",
        "gateway.docker.internal",
        "metadata.google.internal",
    }
)
LOOPBACK_DOMAIN = "localhost"


def names_the_host(host: str) -> str | None:
    """The name of the host or of a loopback that an allowed ``host`` (a
    name, or ``*.`` and a domain) lets through, else None."""
    host = host.strip().lower()
    for name in sorted(HOST_NAMES):
        if pattern_overlaps(name, host):
            return name
    if pattern_overlaps(f"*.{LOOPBACK_DOMAIN}", host):
        return host
    return None


def host_refusal(host: str) -> str | None:
    """Why no sandbox policy allows ``host``, or None (see ``HOST_NAMES``)."""
    name = names_the_host(host)
    if name is None:
        return None
    return (
        f"{host} reaches the host that the sandbox runs on ({name}): "
        "a sandbox policy never allows it"
    )


def check_allowed(entry: AllowedHost, where: str) -> AllowedHost:
    """The entry, normalised, else ``InvalidContentError``."""
    protocol = entry.protocol or DEFAULT_PROTOCOL
    if protocol not in PROTOCOLS:
        raise InvalidContentError(f"{where}: protocol is rest or tcp")
    access = entry.access or DEFAULT_ACCESS
    if access not in ACCESS:
        raise InvalidContentError(f"{where}: access is read-only, read-write or full")
    return AllowedHost(
        host=check_host(entry.host, where),
        port=check_port(entry.port, where),
        binaries=check_binaries(entry.binaries, where),
        protocol=protocol,
        # A tcp connection is not inspected: all of it goes through.
        access="full" if protocol == "tcp" else access,
        note=_note(entry.note, where),
    )


def check_pattern(entry: HostPattern, where: str) -> HostPattern:
    return HostPattern(
        host=check_host(entry.host, where),
        port=None if entry.port is None else check_port(entry.port, where),
    )


def _unique(items: Iterable[Any]) -> tuple[Any, ...]:
    found: list[Any] = []
    for item in items:
        if item not in found:
            found.append(item)
    return tuple(found)


def _what_it_allows(entry: AllowedHost) -> AllowedHost:
    """The entry without its note: what the sandbox enforces."""
    return replace(entry, note="")


def _normalised(entries: Iterable[AllowedHost]) -> Iterator[AllowedHost]:
    """What each entry allows, as a check normalises it; one that does not
    pass is left out (it is no stored entry then)."""
    for entry in entries:
        try:
            yield _what_it_allows(check_allowed(entry, "kept"))
        except InvalidContentError:
            continue


def check_document(
    document: SandboxPolicyDocument,
    floor: SandboxPolicyDocument | None = None,
    kept: Iterable[AllowedHost] = (),
    platform_blocked: Sequence[HostPattern] = (),
) -> SandboxPolicyDocument:
    """The document, normalised (lowercase hosts, sorted binaries, no
    duplicate), else ``InvalidContentError``. ``floor``: the organisation's
    document, for a workspace's or a project's: an added or changed allowed
    entry that the organisation blocks, or that is outside its non-empty
    boundary, is refused. ``kept``: the allowed entries of the document as
    stored. A workspace or a project keeps such an entry when the
    organisation blocks it later: it stays, inactive (the composer leaves it
    out, with its reason), and a save of other changes is not refused for it.
    The organisation's own allowed entries must be inside its own boundary
    too. At every level, an added or changed allowed entry that reaches the
    host the sandbox runs on (``host_refusal``), or that the platform blocks
    (``platform_blocked``: ``PolicyBase.blocked``), is refused; one stored
    before is kept, inactive."""
    container = canonical_container(document.container)
    level = placement_of(container).level
    if level != ORGANIZATION and (
        document.may_allow
        or not document.access_requests
        or document.direct_on_machines
    ):
        raise InvalidContentError(
            "Only the organization's sandbox policy sets may_allow, "
            "access_requests and direct_on_machines"
        )
    for name in ("allowed", "blocked", "may_allow"):
        if len(getattr(document, name)) > MAX_ENTRIES:
            raise InvalidContentError(f"{name}: at most {MAX_ENTRIES} entries")
    allowed = _unique(
        check_allowed(e, f"allowed[{i}]") for i, e in enumerate(document.allowed)
    )
    blocked = _unique(
        check_pattern(e, f"blocked[{i}]") for i, e in enumerate(document.blocked)
    )
    may_allow = _unique(
        check_pattern(e, f"may_allow[{i}]") for i, e in enumerate(document.may_allow)
    )
    stored = frozenset(_normalised(kept))
    old: frozenset[AllowedHost] = frozenset()
    if level == ORGANIZATION:
        floor_blocked: tuple[HostPattern, ...] = ()
        boundary = may_allow
    else:
        floor_blocked = floor.blocked if floor is not None else ()
        boundary = floor.may_allow if floor is not None else ()
        old = stored
    for entry in allowed:
        why = host_refusal(entry.host)
        if why is not None and _what_it_allows(entry) not in stored:
            # A new entry, at any level. One stored before this check stays,
            # inactive (the composer leaves it out): a save of other changes
            # is not refused for it.
            raise InvalidContentError(why)
        pattern = blocked_by(platform_blocked, entry)
        if pattern is not None and _what_it_allows(entry) not in stored:
            raise InvalidContentError(
                f"{entry.label} is blocked by the platform ({pattern.label})"
            )
        if _what_it_allows(entry) in old:
            continue  # stored already: inactive while the floor refuses it
        pattern = blocked_by(floor_blocked, entry)
        if pattern is not None:
            raise InvalidContentError(
                f"{entry.label} is blocked by the organization ({pattern.label})"
            )
        if not inside_boundary(boundary, entry):
            raise InvalidContentError(
                f"{entry.label} is outside the organization's boundary "
                f"(may_allow: {', '.join(p.label for p in boundary)})"
            )
    return document.but(
        container=container,
        allowed=allowed,
        blocked=blocked,
        may_allow=may_allow,
        access_requests=bool(document.access_requests),
        direct_on_machines=bool(document.direct_on_machines),
    )


# -- matching ---------------------------------------------------------------------------


def _under(host: str, domain: str) -> bool:
    return host.endswith("." + domain)


def pattern_covers(pattern: str, host: str) -> bool:
    """Whether ``pattern`` names every host that the allowed ``host`` lets
    through (a ``*.d`` pattern names every host under ``d``, at any depth)."""
    if pattern.startswith("*."):
        domain = pattern[2:]
        if host.startswith("*."):
            inner = host[2:]
            return inner == domain or _under(inner, domain)
        return _under(host, domain)
    return host == pattern


def pattern_overlaps(pattern: str, host: str) -> bool:
    """Whether the allowed ``host`` lets through a host that ``pattern``
    names. An allowed ``*.e`` lets through one label under ``e``."""
    if not host.startswith("*."):
        return pattern_covers(pattern, host)
    inner = host[2:]
    if pattern.startswith("*."):
        domain = pattern[2:]
        return inner == domain or _under(inner, domain)
    return _under(pattern, inner) and "." not in pattern[: -len(inner) - 1]


def _port_matches(pattern: HostPattern, port: int) -> bool:
    return pattern.port is None or pattern.port == port


def blocked_by(
    patterns: Iterable[HostPattern], entry: AllowedHost
) -> HostPattern | None:
    """The first ``blocked`` pattern that blocks the entry, else None."""
    for pattern in patterns:
        if _port_matches(pattern, entry.port) and pattern_overlaps(
            pattern.host, entry.host
        ):
            return pattern
    return None


def inside_boundary(boundary: Sequence[HostPattern], entry: AllowedHost) -> bool:
    """Whether a ``may_allow`` pattern holds the entry (an empty boundary
    holds every entry)."""
    if not boundary:
        return True
    return any(
        _port_matches(pattern, entry.port) and pattern_covers(pattern.host, entry.host)
        for pattern in boundary
    )


# -- public addresses -------------------------------------------------------------------

# The ranges that are not on the public Internet (IANA's special-purpose
# registries): a rule of a person reaches none of them.
NOT_PUBLIC = (
    "0.0.0.0/8",  # this network
    "10.0.0.0/8",  # private
    "100.64.0.0/10",  # shared (carrier-grade NAT)
    "127.0.0.0/8",  # loopback
    "169.254.0.0/16",  # link-local (a cloud's metadata server)
    "172.16.0.0/12",  # private (Docker's bridges)
    "192.0.0.0/24",  # IETF protocol assignments
    "192.0.2.0/24",  # documentation
    "192.88.99.0/24",  # 6to4 relay
    "192.168.0.0/16",  # private
    "198.18.0.0/15",  # benchmarking (OpenShell's synthetic addresses)
    "198.51.100.0/24",  # documentation
    "203.0.113.0/24",  # documentation
    "224.0.0.0/4",  # multicast
    "240.0.0.0/4",  # reserved, broadcast
    "2001::/23",  # IETF protocol assignments (Teredo, benchmarking, ORCHID)
    "2001:db8::/32",  # documentation
    "2002::/16",  # 6to4 (holds an IPv4 address, a private one too)
    "3fff::/20",  # documentation
)
# Global unicast: IPv4, and IPv6's 2000::/3 (not ULA fc00::/7, link-local
# fe80::/10, loopback ::1, NAT64 64:ff9b::/96, mapped ::ffff:0:0/96).
_GLOBAL = ("0.0.0.0/0", "2000::/3")


def _public_addresses() -> tuple[str, ...]:
    networks: list[Any] = [ipaddress.ip_network(n) for n in _GLOBAL]
    for excluded in (ipaddress.ip_network(n) for n in NOT_PUBLIC):
        kept: list[Any] = []
        for network in networks:
            if network.version != excluded.version:
                kept.append(network)
            elif excluded.subnet_of(network):
                kept.extend(network.address_exclude(excluded))
            elif not network.subnet_of(excluded):
                kept.append(network)
        networks = kept
    return tuple(
        str(n) for n in sorted(networks, key=lambda n: (n.version, n.network_address))
    )


# The CIDRs of the public Internet: ``allowed_ips`` of a ``public_only`` rule.
PUBLIC_ADDRESSES = _public_addresses()


# -- the composed policy ----------------------------------------------------------------

# Where a rule of the composed policy comes from.
SOURCE_PLATFORM = "platform"  # the configured egress list
SOURCE_ABI = "abi"  # ABI's own endpoints and the forge for git: no block removes them
SOURCE_GRANT = "grant"  # an approved access request of this sandbox


@dataclass(frozen=True)
class PolicyRule:
    """One rule of a sandbox's network policy: a host and port, for its
    binaries. ``name`` is its key in the written policy."""

    name: str
    host: str
    port: int
    binaries: tuple[str, ...]
    protocol: str = DEFAULT_PROTOCOL
    access: str = DEFAULT_ACCESS
    source: str = SOURCE_PLATFORM
    note: str = ""
    # Only to an address in ``PUBLIC_ADDRESSES`` (the rules of entries and
    # grants; see "Public addresses only").
    public_only: bool = False
    # With access ``git``: the repositories that git opens, by their whole path at
    # the forge. None: the rule opens nothing, and the backend does not write it.
    repositories: tuple[str, ...] = ()


@dataclass(frozen=True)
class PolicyBase:
    """What every sandbox gets before the documents: the platform's rules
    (``SOURCE_PLATFORM``, the configured egress list) and ABI's own
    (``SOURCE_ABI``: its MCP endpoint, and for ``/usr/bin/git`` the sandbox's own
    repository at its forge), the
    binaries of an allowed entry that names none, and the platform's
    ``blocked`` patterns: the configured blocks of every sandbox. They remove
    the platform's rules and every level's entries and grants (never ABI's
    own), no level allows a host they block, and no access request for one
    is asked."""

    rules: tuple[PolicyRule, ...] = ()
    default_binaries: tuple[str, ...] = (ANY_BINARY,)
    blocked: tuple[HostPattern, ...] = ()


@dataclass(frozen=True)
class InactiveRule:
    """A rule that the composed policy leaves out, and why: ``reason``
    ``blocked``, ``outside_boundary`` or ``host`` (it reaches the host that
    the sandbox runs on); ``detail`` names the level and the entry."""

    rule: PolicyRule
    reason: str
    detail: str


@dataclass(frozen=True)
class ComposedSandboxPolicy:
    """The full network policy of one sandbox: its rules by name, the rules
    left out with their reason, and the hash of the rules."""

    rules: tuple[PolicyRule, ...]
    inactive: tuple[InactiveRule, ...] = ()
    hash: str = ""


@dataclass(frozen=True)
class EffectiveSandboxPolicy:
    """The composed policy of a container: what its sandboxes get before the
    grants of each one."""

    container: str
    policy: ComposedSandboxPolicy


@dataclass(frozen=True)
class SandboxPolicyUpdate:
    """A saved document, and its sandboxes: ``updated`` hold the new policy,
    ``failed`` could not be written (the reconcile job tries them again),
    ``pending`` were still being written when the answer went (the writes go
    on; the reconcile job repairs one that fails)."""

    document: SandboxPolicyDocument
    updated: int = 0
    failed: int = 0
    pending: int = 0


# -- the sandboxes ----------------------------------------------------------------------


@dataclass(frozen=True)
class LiveSandbox:
    """A sandbox as the writer sees it. ``id``: its environment id;
    ``policy_hash``: the hash of the policy ABI wrote last ('' none);
    ``resource_version``: the backend's version of it, for a compare-and-set
    write; ``backend_id``: the backend's own id of it (OpenShell's sandbox id,
    which its records name), '' when it has none; ``repositories``: the
    repositories that its git opens (``source_control`` ids), none without a
    clone."""

    id: str
    placement: Placement
    owner: str = ""
    policy_hash: str = ""
    resource_version: int = 0
    backend_id: str = ""
    repositories: tuple[str, ...] = ()


@dataclass(frozen=True)
class DraftChunk:
    """A rule that a sandbox asks for: a connection it denied, which the
    sandbox keeps as a pending chunk of its draft policy (an OpenShell
    ``PolicyChunk``). ``host``, ``port``, ``protocol`` (``rest`` or ``tcp``)
    and ``access`` are those of its proposed rule (``rule_name``, for
    ``binaries``); ``binary`` is the process that tried. ``review_token``
    goes back with an approval: never shown, never stored. ``too_wide``:
    why the proposed rule asks for more than a person is shown (more than one
    endpoint, port or binary, addresses in ``allowed_ips``, no port, or any
    field of the rule that the request does not show), else empty. An
    approval adds the whole rule, and ABI shows and checks one host, one port
    and one binary: the floor refuses such a chunk."""

    id: str
    host: str
    port: int = DEFAULT_PORT
    binary: str = ""
    protocol: str = DEFAULT_PROTOCOL
    access: str = DEFAULT_ACCESS
    rule_name: str = ""
    binaries: tuple[str, ...] = ()
    status: str = "pending"
    review_token: str = ""
    hit_count: int = 0
    too_wide: str = ""

    def rule(self) -> dict[str, Any]:
        """The proposed rule, as an event and a record show it."""
        return {
            "name": self.rule_name,
            "host": self.host,
            "port": self.port,
            "protocol": self.protocol,
            "access": self.access,
            "binaries": list(self.binaries),
        }


class DraftWatch(Protocol):
    """The draft updates of one sandbox. Iterating it gives a cursor at each
    update (new chunks to read with ``drafts``); it ends when the stream ends
    and raises when it fails. ``cursor`` is the last cursor of the stream, to
    resume from. ``close`` (any thread) ends it with no error."""

    cursor: str

    def __iter__(self) -> Iterator[str]: ...

    def close(self) -> None: ...


class SandboxPolicyWriter(ABC):
    """Where the composed policies go: the sandbox backend. It also gives the
    rules a sandbox asks for (its pending draft chunks) and answers them."""

    @abstractmethod
    def base(self, repositories: Sequence[str] = ()) -> PolicyBase:
        """The platform's base of the policy of a sandbox whose git opens
        ``repositories`` (``LiveSandbox.repositories``). None: its git rule opens
        nothing."""

    @abstractmethod
    def live_sandboxes(self, container: str | None) -> list[LiveSandbox]:
        """The sandboxes of a container (an organisation's: those of each of
        its workspaces), or every sandbox (None)."""

    @abstractmethod
    def sandbox(self, sandbox_id: str) -> LiveSandbox | None:
        """One sandbox, read again; None when it is gone."""

    @abstractmethod
    def write(self, sandbox: LiveSandbox, policy: ComposedSandboxPolicy) -> LiveSandbox:
        """Replace the sandbox's whole policy, at ``sandbox.resource_version``;
        ``PolicyWriteConflict`` when the sandbox changed since. The backend keeps
        ``sandbox.repositories`` with the policy. Returns it as written."""

    def bind_source(self, source: SandboxPolicySource) -> None:
        """Where the backend gets the policy of a sandbox it makes or starts
        (an adapter that makes sandboxes itself)."""

    def refresh_backend(self) -> int:
        """Put right what the backend keeps of ABI besides the policies (the
        credential profiles, with the hosts they are for), before a reconcile
        run reads the sandboxes. How many parts failed (logged); none by
        default."""
        return 0

    # -- drafts: the rules a sandbox asks for ----------------------------------------

    @abstractmethod
    def drafts(self, sandbox_id: str) -> list[DraftChunk]:
        """The sandbox's pending draft chunks ([] when it is gone)."""

    @abstractmethod
    def approve_draft(self, sandbox_id: str, chunk: DraftChunk) -> None:
        """Approve one chunk, with its ``review_token``: the sandbox's policy
        gets its rule. ``DraftNotPending`` when it is not pending any more."""

    @abstractmethod
    def reject_draft(self, sandbox_id: str, chunk_id: str, reason: str) -> None:
        """Reject one chunk: the connection stays denied. ``DraftNotPending``
        when it is not pending any more."""

    @abstractmethod
    def watch_drafts(self, sandbox_id: str, after_cursor: str = "") -> DraftWatch:
        """Follow the sandbox's draft updates from ``after_cursor`` (empty:
        from now)."""

    def gateway_identities(self) -> tuple[str, ...]:
        """The names under which the backend's records name ABI's own calls
        (the subject of ABI's mTLS certificate); none by default."""
        return ()


class SandboxPolicySource(Protocol):
    """What the sandbox backend asks ABI: the policy of a new sandbox, and to
    write the policy of one that starts."""

    def policy_for(
        self, placement: Placement, repositories: Sequence[str] = ()
    ) -> ComposedSandboxPolicy: ...

    def sandbox_started(
        self, sandbox_id: str, repositories: Sequence[str] | None = None
    ) -> bool: ...


class SandboxPolicyStore(ABC):
    """The documents, by container. ``put`` is a compare-and-set on
    ``document.version`` (0: create-only) and returns the document at its new
    version; a lost compare-and-set raises ``StoreConflict``."""

    @abstractmethod
    def get(self, container: str) -> SandboxPolicyDocument | None: ...

    @abstractmethod
    def put(self, document: SandboxPolicyDocument) -> SandboxPolicyDocument: ...

    @abstractmethod
    def first_failure(self, sandbox_id: str, policy_hash: str, at: datetime) -> bool:
        """True the first time a write of ``policy_hash`` to the sandbox
        failed, then False: a failure is recorded once."""

    @abstractmethod
    def forget_failures(self, live: set[str]) -> int:
        """Forget the failures of each sandbox that is not in ``live`` (the
        reconcile run: the sandbox is gone). The number forgotten."""

    @abstractmethod
    def first_record(self, key: str, at: datetime) -> bool:
        """True the first time the sandbox backend's record ``key`` (an OCSF
        ``metadata.uid``) comes, then False: a record that comes twice is
        recorded once. A create-only mark, kept with its time ``at``."""

    @abstractmethod
    def unmark_record(self, key: str) -> None:
        """Remove the mark of record ``key`` (its event was not written: the
        record is new again when it comes again). No mark: nothing."""

    @abstractmethod
    def forget_records(self, before: datetime) -> int:
        """Forget the record marks made before ``before``. The number
        forgotten."""
