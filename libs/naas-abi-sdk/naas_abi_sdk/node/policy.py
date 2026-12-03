"""The network policy of a session's sandbox, as ``OpenRequest.network_policy``.

JSON, UTF-8. Empty bytes: no egress at all. Otherwise an object::

    {
      "allowed": [
        {"host": "pypi.org", "port": 443, "binaries": ["/usr/bin/python3"],
         "protocol": "rest", "access": "read-only", "name": "pypi"}
      ],
      "blocked": ["example.com", "*.example.org"]
    }

``allowed`` is the allow-list (each entry as ``naas_abi_sdk.openshell.EgressRule``:
``host``, ``binaries`` by absolute path; ``port`` 443, ``protocol`` ``rest``
and ``access`` ``read-write`` by default). ``blocked`` names hosts that no
entry may reach: an allowed entry it matches is dropped, and a machine-local
credential whose provider needs such a host is refused. ``*.<domain>``
matches every name under ``<domain>``, not the domain itself. Unknown keys
are refused, so a newer engine's policy never loses a rule in silence.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from naas_abi_sdk.openshell.client import EgressRule, egress_rules

MAX_POLICY_BYTES = 256 * 1024
_PATTERN = re.compile(r"(\*\.)?[A-Za-z0-9.-]{1,253}")


class PolicyError(ValueError):
    """A network policy the node cannot read."""


@dataclass(frozen=True)
class NetworkPolicy:
    allowed: tuple[EgressRule, ...] = ()
    blocked: tuple[str, ...] = field(default=())

    def blocks(self, host: str) -> bool:
        name = host.lower().rstrip(".")
        for pattern in self.blocked:
            if pattern.startswith("*."):
                if name.endswith(pattern[1:]):
                    return True
            elif name == pattern:
                return True
        return False

    def rules(self) -> list[EgressRule]:
        """The allowed entries that no blocked host matches."""
        return [rule for rule in self.allowed if not self.blocks(rule.host)]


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
    unknown = set(raw) - {"allowed", "blocked"}
    if unknown:
        raise PolicyError(f"Unknown network policy keys: {', '.join(sorted(unknown))}")
    allowed = raw.get("allowed") or []
    blocked = raw.get("blocked") or []
    if not isinstance(allowed, list) or not all(isinstance(r, dict) for r in allowed):
        raise PolicyError("'allowed' is a list of objects")
    if not isinstance(blocked, list) or not all(
        isinstance(h, str) and _PATTERN.fullmatch(h) for h in blocked
    ):
        raise PolicyError("'blocked' is a list of host names or *.<domain>")
    try:
        rules = egress_rules(allowed)
    except (ValueError, KeyError, TypeError) as exc:
        raise PolicyError(f"Bad allowed entry: {exc}") from None
    return NetworkPolicy(
        allowed=tuple(rules), blocked=tuple(h.lower().rstrip(".") for h in blocked)
    )
