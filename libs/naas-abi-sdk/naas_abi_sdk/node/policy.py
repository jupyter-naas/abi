"""The network policy of a session's sandbox, as ``OpenRequest.network_policy``.

JSON, UTF-8. Empty bytes: no egress at all. Otherwise an object::

    {
      "allowed": [
        {"host": "pypi.org", "port": 443, "binaries": ["/usr/bin/python3"],
         "protocol": "rest", "access": "read-only", "name": "pypi"}
      ],
      "blocked": ["example.com", "*.example.org"],
      "allowed_ips": ["8.0.0.0/7", "2000::/3"]
    }

``allowed`` is the allow-list (each entry as ``naas_abi_sdk.openshell.EgressRule``:
``host``, or ``*.`` and a domain for one label under it; ``binaries`` by
absolute path; ``port`` 443, ``protocol`` ``rest`` and ``access``
``read-write`` by default; ``allowed_ips``, the address ranges it may
resolve to). ``allowed`` is final: the engine composes it (its blocks, with
their ports, are already applied) and the node does not filter it again, so
a session's sandbox on a machine gets the rules it gets on the platform.
``blocked`` names the hosts that the policy blocks on the providers' port
(443, or every port): a machine-local credential whose provider needs such a
host is refused. ``*.<domain>`` matches every name under ``<domain>``, not
the domain itself. ``allowed_ips`` (top level): the
address ranges of every allowed entry that names none of its own (the
engine sends the public addresses only, so no name reaches the person's
private network). Unknown keys, at the top and in an entry, are refused, so
a newer engine's policy never loses a rule or a limit in silence.
"""

from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass, field, replace

from naas_abi_sdk.openshell.client import EgressRule, egress_rules

MAX_POLICY_BYTES = 256 * 1024
_PATTERN = re.compile(r"(\*\.)?[A-Za-z0-9.-]{1,253}")
_KEYS = {"allowed", "blocked", "allowed_ips"}
_ENTRY_KEYS = {
    "host",
    "port",
    "binaries",
    "protocol",
    "access",
    "name",
    "allowed_ips",
}


class PolicyError(ValueError):
    """A network policy the node cannot read."""


@dataclass(frozen=True)
class NetworkPolicy:
    allowed: tuple[EgressRule, ...] = ()
    blocked: tuple[str, ...] = field(default=())

    def blocks(self, host: str) -> bool:
        """Whether ``blocked`` names the host (a provider's endpoint)."""
        name = host.lower().rstrip(".")
        for pattern in self.blocked:
            if pattern.startswith("*."):
                if name.endswith(pattern[1:]):
                    return True
            elif name == pattern:
                return True
        return False

    def rules(self) -> list[EgressRule]:
        """The allowed entries, as the engine composed them."""
        return list(self.allowed)


def parse_policy(data: bytes) -> NetworkPolicy:
    if not data:
        return NetworkPolicy()
    if len(data) > MAX_POLICY_BYTES:
        raise PolicyError("The network policy is too large")
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise PolicyError("The network policy is not JSON") from None
    if not isinstance(raw, dict):
        raise PolicyError("The network policy is a JSON object")
    unknown = set(raw) - _KEYS
    if unknown:
        raise PolicyError(f"Unknown network policy keys: {', '.join(sorted(unknown))}")
    allowed = raw.get("allowed") or []
    blocked = raw.get("blocked") or []
    addresses = raw.get("allowed_ips") or []
    if not isinstance(allowed, list) or not all(isinstance(r, dict) for r in allowed):
        raise PolicyError("'allowed' is a list of objects")
    for entry in allowed:
        extra = set(entry) - _ENTRY_KEYS
        if extra:
            raise PolicyError(
                f"Unknown keys in an allowed entry: {', '.join(sorted(extra))}"
            )
    if not isinstance(addresses, list) or not all(
        isinstance(a, str) for a in addresses
    ):
        raise PolicyError("'allowed_ips' is a list of address ranges")
    try:
        for address in addresses:
            ipaddress.ip_network(address)
    except ValueError:
        raise PolicyError("'allowed_ips' is a list of address ranges") from None
    if not isinstance(blocked, list) or not all(
        isinstance(h, str) and _PATTERN.fullmatch(h) for h in blocked
    ):
        raise PolicyError("'blocked' is a list of host names or *.<domain>")
    try:
        rules = egress_rules(allowed)
    except (ValueError, KeyError, TypeError) as exc:
        raise PolicyError(f"Bad allowed entry: {exc}") from None
    if addresses:
        rules = [
            rule if rule.allowed_ips else replace(rule, allowed_ips=tuple(addresses))
            for rule in rules
        ]
    return NetworkPolicy(
        allowed=tuple(rules), blocked=tuple(h.lower().rstrip(".") for h in blocked)
    )
