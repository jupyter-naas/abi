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
# A process's output goes on ``<prefix>.out.<process id>.<secret>``. Its
# close frame: ``1000 exit <n>`` when the process ended, ``1011`` when its
# stream was lost, ``1001`` when the node stopped it (the node stops: the
# engine takes the node as lost, not as an agent exit).
OUTPUT = "out"

# A node sends a heartbeat this often.
HEARTBEAT_SECONDS = 10.0
# With no heartbeat for this long, the machine is offline.
OFFLINE_SECONDS = 30.0
# The node kills a process whose output the engine does not pull for this long.
UNPULLED_SECONDS = 60.0
# The engine writes a machine's "last seen" at most this often.
LAST_SEEN_SECONDS = 60.0

_TOKEN = re.compile(r"[A-Za-z0-9]{1,64}")
# A process id or a secret of an output subject: one subject token.
_OUTPUT_PART = re.compile(r"[A-Za-z0-9_-]{1,128}")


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


def output_subject(token: str, process_id: str, secret: str) -> str:
    """The subject of a process's output, ``<prefix>.out.<process id>.<secret>``,
    on the node's own subtree."""
    made = f"{prefix(token)}.{OUTPUT}.{process_id}.{secret}"
    if not output_subject_ok(token, made, process_id):
        raise ValueError(f"Invalid output subject {made!r}")
    return made


def output_subject_ok(
    token: str, subject_name: str, process_id: str | None = None
) -> bool:
    """True when ``subject_name`` is an output subject of the node ``token``:
    ``abi.node.<token>.out.<process id>.<secret>``, each part one token of
    letters, digits, ``_`` or ``-`` (no wildcard, no space), and, when given,
    the process id is ``process_id``.

    The engine pulls a process's output on the subject the node gives in its
    ``open`` answer, with the engine's own rights: it must refuse any other
    subject (a JetStream API subject, a KV key, another node's subtree)."""
    try:
        head = f"{prefix(token)}.{OUTPUT}."
    except ValueError:
        return False
    if not subject_name.startswith(head):
        return False
    parts = subject_name[len(head) :].split(".")
    if len(parts) != 2 or not all(_OUTPUT_PART.fullmatch(p) for p in parts):
        return False
    return process_id is None or parts[0] == process_id
