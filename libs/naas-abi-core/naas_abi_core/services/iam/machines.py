"""Enrolled machines as service accounts.

* A machine outside the host (an enrolled laptop or devbox) runs as the service
  account ``machine/<name>``, with its own service keys (``abi_sk_``). A user
  may own it (``owner_id``); that is optional.
* ``<name>`` is strict (``MACHINE_NAME``): lowercase letters, digits, ``-``,
  ``_`` and ``.``, starting with a letter or a digit, at most 63 characters, so
  it never holds a ``/`` and reads the same in a log, a subject or a URL.
  ``create_service_account`` refuses a ``machine/`` name that does not match.
* Its keys expire in 90 days unless told otherwise, like ``ci/`` keys, and
  never later: a longer expiry is refused (the machine makes its own keys).
* At creation it holds ``builtin.machine`` only (``roles.machine_policy``): its
  own keys, to rotate them. The broker gives it the "Always" subjects and its
  node's subtree, ``abi.node.<subject token>.>`` (``broker.node_subjects``),
  to publish and subscribe; never hosting subjects, since it is not a module.
* The broker's WebSocket listener, the only way in from outside the host,
  admits machine accounts only (``engine/nats_auth_callout.py``); the client
  port admits every service key, a machine's too.
"""

from __future__ import annotations

import re

PREFIX = "machine/"
MACHINE_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}")


def check_name(name: str) -> None:
    """Refuse a machine name outside ``MACHINE_NAME``."""
    if not MACHINE_NAME.fullmatch(name or ""):
        raise ValueError(
            f"Invalid machine name {name!r}: lowercase letters, digits, '-', '_' "
            "and '.', starting with a letter or a digit, 63 characters at most"
        )


def account_name(name: str) -> str:
    """The service-account name of machine ``name``."""
    check_name(name)
    return PREFIX + name


def parse_account(name: str | None) -> str | None:
    """The machine name of a service-account name, else None (also for a
    ``machine/`` name that breaks the pattern)."""
    if not name or not name.startswith(PREFIX):
        return None
    machine = name[len(PREFIX) :]
    return machine if MACHINE_NAME.fullmatch(machine) else None


def is_machine_account(name: str | None) -> bool:
    return parse_account(name) is not None


def check_account_name(name: str) -> None:
    """Refuse a ``machine/`` service-account name whose machine name is not
    valid; any other name passes."""
    if name.startswith(PREFIX):
        check_name(name[len(PREFIX) :])
