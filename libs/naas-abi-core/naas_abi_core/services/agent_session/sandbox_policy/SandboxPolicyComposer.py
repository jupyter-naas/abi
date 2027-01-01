"""The composer: one full network policy for one sandbox. A pure function.

    policy = base (the platform's rules and ABI's own)
           + allowed (organisation, workspace, project)
           + the approved grants of the sandbox
           - every rule that a ``blocked`` entry of any level, or of the
             platform (``base.blocked``), blocks
           - every allowed entry and grant outside the organisation's
             non-empty boundary (``may_allow``)
           - every allowed entry and grant that reaches the host the
             sandbox runs on (``names_the_host``: stored before ABI refused
             them)

A block wins over everything except ABI's own rules (``SOURCE_ABI``: its MCP
endpoint, and the sandbox's own repository for git). Each rule of an allowed entry or a grant is
``public_only``: the sandbox reaches it only at a public address (see
``PUBLIC_ADDRESSES``); the base's rules are not limited. The rules are named and sorted by name, and
the same inputs give the same rules and the same hash. With no document and
no grant, the rules are the base's: the policy a sandbox got before sandbox
policies existed.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence

from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    ORGANIZATION,
    PROJECT,
    SOURCE_ABI,
    SOURCE_GRANT,
    WORKSPACE,
    AllowedHost,
    ComposedSandboxPolicy,
    HostPattern,
    InactiveRule,
    PolicyBase,
    PolicyRule,
    SandboxPolicyDocument,
    blocked_by,
    inside_boundary,
    names_the_host,
)

# The format of the hash: a change of what it covers changes it.
HASH_FORMAT = "abi-sandbox-policy/3"
BLOCKED = "blocked"
OUTSIDE_BOUNDARY = "outside_boundary"
HOST = "host"

_PREFIX = {
    ORGANIZATION: "abi_org",
    WORKSPACE: "abi_ws",
    PROJECT: "abi_project",
    SOURCE_GRANT: "abi_grant",
}
PLATFORM_BLOCK = "platform"
_OWNER = {
    PLATFORM_BLOCK: "the platform",
    ORGANIZATION: "the organization",
    WORKSPACE: "the workspace",
    PROJECT: "the project",
}


def _key(rule: PolicyRule) -> tuple[object, ...]:
    """What the sandbox enforces of a rule (not its name, source or note)."""
    return (
        rule.host,
        rule.port,
        rule.binaries,
        rule.protocol,
        rule.access,
        rule.repositories,
    )


def rule_of(
    entry: AllowedHost, source: str, default_binaries: Sequence[str]
) -> PolicyRule:
    """An allowed entry (or a grant) as a rule, named by what it allows: the
    same entry gets the same name in each composition."""
    binaries = entry.binaries or tuple(sorted(set(default_binaries)))
    digest = hashlib.sha256(
        json.dumps(
            [entry.host, entry.port, list(binaries), entry.protocol, entry.access],
            separators=(",", ":"),
        ).encode()
    ).hexdigest()[:16]
    return PolicyRule(
        name=f"{_PREFIX[source]}_{digest}",
        host=entry.host,
        port=entry.port,
        binaries=binaries,
        protocol=entry.protocol,
        access=entry.access,
        source=source,
        note=entry.note,
        public_only=True,
    )


def policy_hash(rules: Iterable[PolicyRule]) -> str:
    """The hash of what a policy enforces: its rules' names, hosts, ports,
    binaries, protocols, access, public-only limit and repositories, in name
    order."""
    body = [
        [
            r.name,
            r.host,
            r.port,
            list(r.binaries),
            r.protocol,
            r.access,
            r.public_only,
            list(r.repositories),
        ]
        for r in sorted(rules, key=lambda r: r.name)
    ]
    text = json.dumps([HASH_FORMAT, body], separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _matched(rule: PolicyRule) -> AllowedHost:
    """A rule as the patterns match it: a host name has no case (the
    patterns are lower case; a configured egress host may not be)."""
    return AllowedHost(host=rule.host.lower(), port=rule.port)


def _blocking(
    blocks: Sequence[tuple[str, HostPattern]], rule: PolicyRule
) -> tuple[str, HostPattern] | None:
    entry = _matched(rule)
    for level, pattern in blocks:
        if blocked_by((pattern,), entry) is not None:
            return level, pattern
    return None


def compose(
    base: PolicyBase,
    documents: Iterable[SandboxPolicyDocument] = (),
    grants: Iterable[AllowedHost] = (),
) -> ComposedSandboxPolicy:
    """The policy of a sandbox whose organisation, workspace and project hold
    ``documents`` (any of them, in any order), with ``grants``: its approved
    access requests."""
    by_level: dict[str, SandboxPolicyDocument] = {}
    for document in documents:
        by_level[document.level] = document
    floor = by_level.get(ORGANIZATION)
    boundary = floor.may_allow if floor is not None else ()
    blocks = [(PLATFORM_BLOCK, pattern) for pattern in base.blocked] + [
        (level, pattern)
        for level in (ORGANIZATION, WORKSPACE, PROJECT)
        if level in by_level
        for pattern in by_level[level].blocked
    ]
    candidates: list[tuple[PolicyRule, bool]] = [(r, False) for r in base.rules]
    for level in (ORGANIZATION, WORKSPACE, PROJECT):
        held = by_level.get(level)
        if held is not None:
            candidates.extend(
                (rule_of(e, level, base.default_binaries), True) for e in held.allowed
            )
    candidates.extend(
        (rule_of(g, SOURCE_GRANT, base.default_binaries), True) for g in grants
    )
    active: dict[str, PolicyRule] = {}
    seen: set[tuple[object, ...]] = set()
    inactive: list[InactiveRule] = []
    for rule, bounded in candidates:
        host = names_the_host(rule.host) if bounded else None
        if host is not None:
            inactive.append(
                InactiveRule(
                    rule=rule,
                    reason=HOST,
                    detail=f"Reaches the host that the sandbox runs on ({host})",
                )
            )
            continue
        if rule.source != SOURCE_ABI:
            blocking = _blocking(blocks, rule)
            if blocking is not None:
                level, pattern = blocking
                inactive.append(
                    InactiveRule(
                        rule=rule,
                        reason=BLOCKED,
                        detail=f"Blocked by {_OWNER[level]} ({pattern.label})",
                    )
                )
                continue
        if bounded and not inside_boundary(boundary, _matched(rule)):
            inactive.append(
                InactiveRule(
                    rule=rule,
                    reason=OUTSIDE_BOUNDARY,
                    detail="Outside the organization's boundary (may_allow: "
                    + ", ".join(p.label for p in boundary)
                    + ")",
                )
            )
            continue
        if _key(rule) in seen or rule.name in active:
            continue  # the same rule from a higher level, already in
        seen.add(_key(rule))
        active[rule.name] = rule
    rules = tuple(sorted(active.values(), key=lambda r: r.name))
    return ComposedSandboxPolicy(
        rules=rules, inactive=tuple(inactive), hash=policy_hash(rules)
    )
