"""The ``node/v1`` contract between the engine and an enrolled machine's node:
subjects and times, shared by ``naas-abi-core`` and the SDK's node.

A node answers on its own subtree, ``abi.node.<subject token>``: the token is
its service account's id as one NATS subject token (the ULID part of an
``sa_`` id), so the broker can grant the subtree from the account alone. The
messages are ``naas_abi_proto/node/v1/node.proto``.
"""

from __future__ import annotations

import re

ROOT = "abi.node"
# Request and reply operations, each on ``<prefix>.<operation>``.
OPERATIONS = ("ping", "open", "input", "kill", "resize", "status", "close_session")
# Published by the node on ``<prefix>.heartbeat``.
HEARTBEAT = "heartbeat"
# Every node's heartbeat, for the engine.
HEARTBEATS = f"{ROOT}.*.{HEARTBEAT}"

# A node sends a heartbeat this often.
HEARTBEAT_SECONDS = 10.0
# With no heartbeat for this long, the machine is offline.
OFFLINE_SECONDS = 30.0
# The node kills a process whose output the engine does not pull for this long.
UNPULLED_SECONDS = 60.0
# The engine writes a machine's "last seen" at most this often.
LAST_SEEN_SECONDS = 60.0

_TOKEN = re.compile(r"[A-Za-z0-9]{1,64}")


def check_token(token: str) -> str:
    """``token``, if it is one subject token of letters and digits."""
    if not _TOKEN.fullmatch(token or ""):
        raise ValueError(f"Invalid node subject token {token!r}")
    return token


def prefix(token: str) -> str:
    """The node's subject prefix, ``abi.node.<token>``."""
    return f"{ROOT}.{check_token(token)}"


def subtree(token: str) -> str:
    """Every subject of the node: what its account may subscribe and publish to."""
    return f"{prefix(token)}.>"


def subject(token: str, operation: str) -> str:
    """The subject of one operation (or ``heartbeat``) of the node."""
    if operation not in OPERATIONS and operation != HEARTBEAT:
        raise ValueError(f"Unknown node operation {operation!r}")
    return f"{prefix(token)}.{operation}"


def token_of(subject_name: str) -> str | None:
    """The node token of a subject under ``abi.node.``, else None."""
    parts = subject_name.split(".")
    if len(parts) < 4 or parts[0] != "abi" or parts[1] != "node":
        return None
    return parts[2] if _TOKEN.fullmatch(parts[2]) else None
