"""Enrolment: a one-time code from Nexus for a key of the machine's own.

``POST <api url>/api/machines/enrol`` takes the code and the machine's facts
(name, OS, architecture, node version). Its answer holds the key, once; the
node writes it to its key file (0600) and never prints it. Every refused code
gets the same answer (``ENROL_REFUSED``): wrong, used or expired.
"""

from __future__ import annotations

import ipaddress
import json
import platform
import re
import socket
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from naas_abi_sdk.node import node_version
from naas_abi_sdk.node.state import NodeRecord, NodeState

ENROL_PATH = "/api/machines/enrol"
#: ``XXXX-XXXX`` as Nexus shows it (the server checks the alphabet).
CODE = re.compile(r"[A-Za-z0-9]{4}-?[A-Za-z0-9]{4}")
# The server makes the account ``machine/<name>-<6 characters>``: 63 at most.
MAX_NAME = 56
_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,55}")
_ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}


class EnrolError(Exception):
    """The enrolment did not work (the message says why; never a key)."""


@dataclass(frozen=True)
class MachineFacts:
    os: str
    arch: str
    node_version: str


def machine_facts() -> MachineFacts:
    machine = platform.machine().lower()
    return MachineFacts(
        os=platform.system().lower() or "unknown",
        arch=_ARCH.get(machine, machine or "unknown"),
        node_version=node_version(),
    )


def clean_name(raw: str) -> str:
    """``raw`` (a host name) as a machine name: lowercase letters, digits,
    ``-``, ``_`` and ``.``, starting with a letter or a digit."""
    text = raw.strip().strip(".").lower().split(".")[0]  # the host, not its domain
    text = re.sub(r"[^a-z0-9._-]+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-._")[:MAX_NAME].strip("-._")
    return text or "machine"


def default_name() -> str:
    return clean_name(socket.gethostname())


def check_name(name: str) -> str:
    if not _NAME.fullmatch(name):
        raise EnrolError(
            f"Bad machine name {name!r}: lowercase letters, digits, '-', '_' and "
            f"'.', starting with a letter or a digit, {MAX_NAME} characters at most"
        )
    return name


def loopback(host: str | None) -> bool:
    """Whether ``host`` is this machine (``localhost``, 127.0.0.0/8, ``::1``)."""
    if not host:
        return False
    if host.lower() == "localhost" or host.lower().endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def api_base(api_url: str) -> str:
    """The API's base URL. Plain http:// only to this machine: the code and
    the key would cross the network in clear."""
    parts = urlsplit(api_url.strip())
    if parts.scheme not in ("https", "http") or not parts.netloc:
        raise EnrolError(f"The API URL is https://<host>, not {api_url!r}")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise EnrolError("The API URL holds no login, query or fragment")
    if parts.scheme == "http" and not loopback(parts.hostname):
        raise EnrolError(
            "The API URL is https://<host>: plain http:// is only for this machine "
            "(localhost, 127.0.0.1, ::1)"
        )
    return f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}"


def check_nats_url(nats_url: str) -> str:
    """The broker URL of an enrolment: wss://, or another scheme only to
    this machine."""
    parts = urlsplit(nats_url)
    if not parts.hostname or parts.username or parts.password:
        raise EnrolError("The API's answer holds no broker URL")
    if parts.scheme != "wss" and not loopback(parts.hostname):
        raise EnrolError(
            f"The API's broker URL is {parts.scheme}://, not wss://: the key "
            "would cross the network in clear"
        )
    return nats_url


Post = Callable[[str, bytes], tuple[int, bytes]]


def _post(url: str, body: bytes) -> tuple[int, bytes]:
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:  # nosec B310
            return answer.status, answer.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except (urllib.error.URLError, OSError) as exc:
        raise EnrolError(f"Cannot reach {url}: {getattr(exc, 'reason', exc)}") from None


def enrol(
    state: NodeState,
    api_url: str,
    code: str,
    *,
    name: str | None = None,
    facts: MachineFacts | None = None,
    post: Post = _post,
) -> NodeRecord:
    """Enrol this machine; keep its key and its record. Returns the record."""
    if state.enrolled:
        raise EnrolError("This machine is enrolled already: run abi-node remove first")
    base = api_base(api_url)
    code = code.strip().upper()
    if not CODE.fullmatch(code):
        raise EnrolError("The code is 8 letters and digits: XXXX-XXXX")
    if "-" not in code:
        code = f"{code[:4]}-{code[4:]}"
    machine_name = check_name(name if name else default_name())
    facts = facts or machine_facts()
    body = json.dumps(
        {
            "code": code,
            "name": machine_name,
            "os": facts.os[:64],
            "arch": facts.arch[:64],
            "node_version": facts.node_version[:64],
        }
    ).encode()
    status, raw = post(base + ENROL_PATH, body)
    if status == 429:
        raise EnrolError("Too many attempts from this address: wait, then try again")
    if status == 404:
        raise EnrolError(
            f"{base} has no machine enrolment (the feature is off, or the URL is "
            "not the API's)"
        )
    if status != 201 and status != 200:
        message = _detail(raw) or f"HTTP {status}"
        raise EnrolError(f"Enrolment refused: {message}")
    try:
        answer: dict[str, Any] = json.loads(raw)
        key = str(answer["key"])
        machine = answer.get("machine") or {}
        record = NodeRecord(
            api_url=base,
            nats_url=check_nats_url(str(answer["nats_url"])),
            machine_id=str(answer["machine_id"]),
            name=str(machine.get("name") or machine_name),
            account_id=str(machine.get("account_id") or ""),
            account_name=str(answer["account_name"]),
            subject_prefix=str(answer["subject_prefix"]),
            key_id=str(answer["key_id"]),
            owner=str(machine.get("owner") or ""),
        )
    except (ValueError, KeyError, TypeError):
        raise EnrolError("The API's answer is not an enrolment") from None
    if not key.startswith("abi_sk_"):
        raise EnrolError("The API's answer holds no machine key")
    state.save_key(key)
    state.save_record(record)
    return record


def _detail(raw: bytes) -> str:
    try:
        detail = json.loads(raw).get("detail")
    except (ValueError, AttributeError):
        return ""
    if isinstance(detail, dict):
        return str(detail.get("message") or detail.get("code") or "")[:300]
    return str(detail or "")[:300]
