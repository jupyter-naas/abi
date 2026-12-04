"""The node of an enrolled machine: ``abi-node`` (``naas-abi-sdk[node]``).

A person's own laptop or devbox enrols with a one-time code from Nexus, gets a
service key of its own (``machine/<name>-<suffix>``), connects out to ABI's
broker over TLS (``wss://<api host>/nats``) and serves the ``node/v1`` contract
on its own subtree (``abi.node.<token>``): one local sandbox for each agent
session, in an OpenShell gateway that it runs in Docker. Jailed by default;
a process runs directly as the user only when the node was started with
``--allow-direct`` and the engine asks for it.

The node relays bytes: it does not speak ACP. It imports no ``naas_abi_core``
module. See ``AGENTS.md`` next to this file.

This package needs Python 3.11 or later (the ``openshell`` package does);
``cli.main`` says so on an older Python before it imports anything else.
"""

from __future__ import annotations

#: The oldest Python the node runs on.
MIN_PYTHON = (3, 11)


def node_version() -> str:
    """The node's version: the SDK's."""
    try:
        from importlib.metadata import version

        return version("naas-abi-sdk")
    except Exception:  # noqa: BLE001 - a source checkout without metadata
        return "0.0.0"
