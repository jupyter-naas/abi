"""The organisations' sandbox policies, for sessions on enrolled machines.

* ``DirectModeSwitchSandboxPolicyAdapter`` (``DirectModeSwitch``): the
  ``direct_on_machines`` switch of the session's organisation, in its sandbox
  policy document (off when the organisation has no document, or the session
  has no organisation). A switch that cannot be read is off.
* ``MachineNetworkPolicySandboxPolicyAdapter`` (``MachineNetworkPolicy``): the
  composed policy of the session's organisation, workspace and project (the
  composer of the sandbox policies, with the platform's base), as the node's
  ``OpenRequest.network_policy`` JSON (``naas_abi_sdk/node/policy.py``):

  - ``allowed``: each composed rule, except ABI's own (``SOURCE_ABI``: its MCP
    endpoint and the forge for git; neither reaches a machine's session). It
    is final: the composer applied the blocks, each on its own port, and the
    node does not filter it again (a block on :443 keeps a rule on :22, as on
    the platform);
  - ``blocked``: the host patterns that the platform and every level block,
    with no port or port 443: for the node's check of machine-local
    credentials only (it refuses one whose provider needs such a host);
  - ``allowed_ips``: ``PUBLIC_ADDRESSES``, for **every** allowed rule. On a
    person's machine no name reaches a private address (their home or office
    network, their other computers), not even a rule of the platform's base.

  No rule and no block: empty bytes (no egress). A policy that cannot be
  composed, or that is larger than a node takes (``NODE_MAX_POLICY_BYTES``,
  ``NetworkPolicyTooLargeError``), raises: the start fails with the reason,
  it never runs with a policy left out.

Both read the documents as the engine (no IAM check: the session's start was
checked already). Access requests and live policy changes do not reach a
machine's sandbox: the policy is the one of the ``open``.
"""

from __future__ import annotations

import json
from typing import Any, Protocol

from naas_abi_core import logger
from naas_abi_core.services.agent_session.AgentSessionPorts import LaunchSpec
from naas_abi_core.services.agent_session.MachinePorts import (
    DirectModeSwitch,
    MachineNetworkPolicy,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    PUBLIC_ADDRESSES,
    SOURCE_ABI,
    ComposedSandboxPolicy,
    HostPattern,
    Placement,
    enclosing_placement,
)

# The port of a provider's endpoint: a block on another port does not refuse a
# machine-local credential.
PROVIDER_PORT = 443

# The largest network policy a node reads (the SDK's
# ``naas_abi_sdk.node.policy.MAX_POLICY_BYTES``; the SDK is an extra of core, so
# it is not imported here: a test checks that the two are the same).
NODE_MAX_POLICY_BYTES = 256 * 1024


class NetworkPolicyTooLargeError(ValueError):
    """The composed network policy is larger than a machine's node takes."""

    def __init__(self, size: int) -> None:
        super().__init__(
            f"The network policy of this session is {size} bytes, and a "
            f"machine's node takes at most {NODE_MAX_POLICY_BYTES} bytes "
            f"({NODE_MAX_POLICY_BYTES // 1024} KiB): remove allowed hosts from the "
            "sandbox policy of the organization, the workspace or the project"
        )
        self.size = size


class MachinePolicySource(Protocol):
    """What the adapters read: ``SandboxPolicyService``."""

    def direct_on_machines(self, placement: Placement) -> bool: ...

    def machine_policy(
        self, placement: Placement
    ) -> tuple[ComposedSandboxPolicy, tuple[HostPattern, ...]]: ...


def session_placement(workspace_id: str, container: str | None) -> Placement:
    """The organisation, workspace and project of a session: those of its
    container (``abi:nexus:organization/O/nexus:workspace/W[/work:project/P]``);
    a session with no container (no IAM) is in its workspace, with no
    organisation. ``InvalidContentError`` for a container name that does not
    parse."""
    where = enclosing_placement(container) if container else None
    if where is not None:
        return where
    return Placement(workspace=workspace_id)


class DirectModeSwitchSandboxPolicyAdapter(DirectModeSwitch):
    def __init__(self, source: MachinePolicySource) -> None:
        self._source = source

    def allows_direct(self, *, workspace_id: str, container: str | None) -> bool:
        try:
            return bool(
                self._source.direct_on_machines(
                    session_placement(workspace_id, container)
                )
            )
        except Exception as exc:  # noqa: BLE001 - off when it cannot be read
            logger.warning(
                "agent_session: the organisation's direct mode switch was not "
                f"read ({type(exc).__name__}): direct mode is off"
            )
            return False


def policy_json(
    composed: ComposedSandboxPolicy, blocked: tuple[HostPattern, ...]
) -> bytes:
    """The node's network policy (see the module docstring)."""
    rules = [rule for rule in composed.rules if rule.source != SOURCE_ABI]
    hosts = list(
        dict.fromkeys(
            pattern.host
            for pattern in blocked
            if pattern.port is None or pattern.port == PROVIDER_PORT
        )
    )
    if not rules and not hosts:
        return b""
    data: dict[str, Any] = {
        "allowed": [
            {
                "name": rule.name,
                "host": rule.host,
                "port": rule.port,
                "binaries": list(rule.binaries),
                "protocol": rule.protocol,
                "access": rule.access,
            }
            for rule in rules
        ],
        "blocked": hosts,
        "allowed_ips": list(PUBLIC_ADDRESSES),
    }
    encoded = json.dumps(data, separators=(",", ":"), sort_keys=True).encode()
    if len(encoded) > NODE_MAX_POLICY_BYTES:
        raise NetworkPolicyTooLargeError(len(encoded))
    return encoded


class MachineNetworkPolicySandboxPolicyAdapter(MachineNetworkPolicy):
    def __init__(self, source: MachinePolicySource) -> None:
        self._source = source

    def for_session(self, spec: LaunchSpec) -> bytes:
        composed, blocked = self._source.machine_policy(
            session_placement(spec.workspace_id, spec.container)
        )
        return policy_json(composed, blocked)
