"""The node's files: its enrolment, its key and its machine-local credentials.

Linux: ``$XDG_CONFIG_HOME/abi-node`` (default ``~/.config/abi-node``) holds
what the user gave or ABI handed over (``node.json``, ``key``,
``credentials/``); ``$XDG_STATE_HOME/abi-node`` (default
``~/.local/state/abi-node``) holds what the node makes (the gateway's TLS
material and configuration, the working folders of direct sessions, the
lock of a running node). macOS: both are ``~/Library/Application
Support/abi-node``.

Every file the node writes has mode 0600, every folder 0700. The node refuses
to use a file or a folder that belongs to another user or that another user
may read or write (``UnsafeFileError``): fix it with ``chmod``.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import tempfile
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import IO, Any

APP = "abi-node"
#: A machine-local credential's name: the name the engine sends in ``open``.
CREDENTIAL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


class NodeStateError(Exception):
    """A state the node cannot work with (not enrolled, a bad file)."""


class UnsafeFileError(NodeStateError):
    """A file or folder of the node that another user may use."""


@dataclass(frozen=True)
class NodePaths:
    config_dir: Path
    state_dir: Path

    @property
    def node_file(self) -> Path:
        return self.config_dir / "node.json"

    @property
    def key_file(self) -> Path:
        return self.config_dir / "key"

    @property
    def credentials_dir(self) -> Path:
        return self.config_dir / "credentials"

    @property
    def credentials_index(self) -> Path:
        return self.config_dir / "credentials.json"

    @property
    def gateway_dir(self) -> Path:
        return self.state_dir / "gateway"

    @property
    def sessions_dir(self) -> Path:
        return self.state_dir / "sessions"

    @property
    def lock_file(self) -> Path:
        return self.state_dir / "node.lock"

    @property
    def images_file(self) -> Path:
        return self.state_dir / "images.json"

    def private_files(self) -> list[Path]:
        """The files that hold a secret: the key and each credential."""
        found = [self.key_file, self.node_file, self.credentials_index]
        if self.credentials_dir.is_dir():
            found.extend(sorted(self.credentials_dir.iterdir()))
        return [p for p in found if p.exists()]


def default_paths(
    environ: Mapping[str, str] | None = None,
    platform: str | None = None,
    home: Path | None = None,
) -> NodePaths:
    """The node's folders on this system (see the module docstring)."""
    env = os.environ if environ is None else environ
    system = sys.platform if platform is None else platform
    base = Path.home() if home is None else home
    if system == "darwin":
        folder = base / "Library" / "Application Support" / APP
        return NodePaths(folder, folder)
    config = Path(env.get("XDG_CONFIG_HOME") or base / ".config")
    state = Path(env.get("XDG_STATE_HOME") or base / ".local" / "state")
    return NodePaths(config / APP, state / APP)


# -- modes ---------------------------------------------------------------------------


def check_private(path: Path) -> None:
    """Refuse ``path`` when another user owns it or may use it."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if path.is_symlink():
        raise UnsafeFileError(f"{path} is a symbolic link: the node refuses it")
    if hasattr(os, "geteuid") and info.st_uid != os.geteuid():
        raise UnsafeFileError(f"{path} belongs to another user: the node refuses it")
    if info.st_mode & 0o077:
        wanted = "700" if path.is_dir() else "600"
        raise UnsafeFileError(
            f"Other users may read or write {path} (mode "
            f"{info.st_mode & 0o777:o}): run chmod {wanted} '{path}'"
        )


def private_dir(path: Path) -> Path:
    """``path`` as a folder of mode 0700 (made when missing), and checked.
    Each missing folder above it is made 0700 too, as the XDG specification
    asks."""
    missing = [p for p in (path, *path.parents) if not p.exists()]
    for folder in reversed(missing):
        folder.mkdir(mode=0o700, exist_ok=True)
        os.chmod(folder, 0o700)  # the umask may have taken bits away, not added
    check_private(path)
    return path


def write_private(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` with mode 0600, all at once (a temporary file
    of the same folder, then a rename)."""
    private_dir(path.parent)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        os.fchmod(handle, 0o600)
        with os.fdopen(handle, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)
        raise


def read_private(path: Path) -> bytes:
    check_private(path.parent)
    check_private(path)
    return path.read_bytes()


# -- the enrolment -------------------------------------------------------------------


@dataclass
class NodeRecord:
    """What the node keeps of its enrolment (``node.json``). It holds no key."""

    api_url: str
    nats_url: str
    machine_id: str
    name: str
    account_id: str
    account_name: str
    subject_prefix: str
    key_id: str
    owner: str = ""
    key_expires_at: str = ""  # ISO 8601, read from IAM at "up"
    # Keys of this account the node no longer uses and could not revoke yet
    # (the old key of a rotation, or the new key of a rotation that failed):
    # revoked at the next key check. IAM keeps at most 5 active keys for an account.
    retired_key_ids: list[str] = field(default_factory=list)
    gateway_port: int = 17680
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def subject_token(self) -> str:
        return self.subject_prefix.rsplit(".", 1)[-1]

    def to_json(self) -> bytes:
        return json.dumps(asdict(self), indent=2, sort_keys=True).encode()

    @classmethod
    def from_json(cls, data: bytes) -> NodeRecord:
        raw = json.loads(data)
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in raw.items() if k in known}
        values["extra"] = {k: v for k, v in raw.items() if k not in known}
        return cls(**values)


class NodeState:
    """The node's files (``paths``), with their modes checked on each read."""

    def __init__(self, paths: NodePaths) -> None:
        self.paths = paths

    def check(self) -> None:
        """Refuse to go on when a folder or a private file is not the user's
        alone (``UnsafeFileError``)."""
        for folder in (
            self.paths.config_dir,
            self.paths.state_dir,
            self.paths.credentials_dir,
            self.paths.gateway_dir,
            self.paths.sessions_dir,
        ):
            check_private(folder)
        for path in self.paths.private_files():
            check_private(path)

    @property
    def enrolled(self) -> bool:
        return self.paths.node_file.exists() and self.paths.key_file.exists()

    def record(self) -> NodeRecord:
        if not self.enrolled:
            raise NodeStateError(
                "This machine is not enrolled: run abi-node enrol <api url> --code XXXX-XXXX"
            )
        return NodeRecord.from_json(read_private(self.paths.node_file))

    def save_record(self, record: NodeRecord) -> None:
        write_private(self.paths.node_file, record.to_json())

    def key(self) -> str:
        return read_private(self.paths.key_file).decode().strip()

    def save_key(self, key: str) -> None:
        write_private(self.paths.key_file, key.encode() + b"\n")

    # -- images ---------------------------------------------------------------------

    def images(self) -> list[str]:
        """The sandbox images the node used: ``remove`` deletes them."""
        if not self.paths.images_file.exists():
            return []
        return [str(i) for i in json.loads(read_private(self.paths.images_file))]

    def note_image(self, image: str) -> None:
        known = self.images()
        if image not in known:
            write_private(
                self.paths.images_file, json.dumps([*known, image], indent=2).encode()
            )

    # -- machine-local credentials -----------------------------------------------

    def credentials(self) -> dict[str, dict[str, str]]:
        """Each credential's name, with its provider profile and variable (never
        its value)."""
        if not self.paths.credentials_index.exists():
            return {}
        data = json.loads(read_private(self.paths.credentials_index))
        return {str(k): {str(a): str(b) for a, b in v.items()} for k, v in data.items()}

    def credential_value(self, name: str) -> str:
        check_credential_name(name)
        path = self.paths.credentials_dir / name
        if not path.exists():
            raise NodeStateError(f"No credential {name} on this machine")
        return read_private(path).decode()

    def save_credential(
        self, name: str, value: str, profile: str, env_var: str
    ) -> None:
        """Keep the value (0600) and its profile and variable; the gateway
        gets it at registration (``registered`` stays ``no`` until then)."""
        check_credential_name(name)
        private_dir(self.paths.credentials_dir)
        write_private(self.paths.credentials_dir / name, value.encode())
        index = self.credentials()
        index[name] = {"profile": profile, "env_var": env_var, "registered": "no"}
        self._save_index(index)

    def mark_registered(self, name: str) -> None:
        index = self.credentials()
        if name in index:
            index[name]["registered"] = "yes"
            self._save_index(index)

    def _save_index(self, index: dict[str, dict[str, str]]) -> None:
        write_private(
            self.paths.credentials_index,
            json.dumps(index, indent=2, sort_keys=True).encode(),
        )

    def remove_credential(self, name: str) -> bool:
        check_credential_name(name)
        index = self.credentials()
        found = index.pop(name, None) is not None
        path = self.paths.credentials_dir / name
        if path.exists():
            path.unlink()
            found = True
        self._save_index(index)
        return found


def check_credential_name(name: str) -> str:
    if not CREDENTIAL_NAME.fullmatch(name or ""):
        raise NodeStateError(
            f"Bad credential name {name!r}: letters, digits, '_', '.' and '-', "
            "64 characters at most"
        )
    return name


@contextlib.contextmanager
def single_node(paths: NodePaths) -> Iterator[IO[str]]:
    """Hold the node's lock while it runs: a second ``abi-node up`` on the same
    folders stops at once."""
    import fcntl

    private_dir(paths.state_dir)
    handle = open(paths.lock_file, "a+")  # noqa: SIM115 - held while it runs
    try:
        os.chmod(paths.lock_file, 0o600)
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise NodeStateError("Another abi-node runs with these folders") from None
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()}\n")
        handle.flush()
        yield handle
    finally:
        handle.close()


def running_node(paths: NodePaths) -> int | None:
    """The process id of the ``abi-node up`` that holds the lock, else None."""
    import fcntl

    if not paths.lock_file.exists():
        return None
    with open(paths.lock_file) as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            text = handle.read().strip()
            return int(text) if text.isdigit() else -1
        fcntl.flock(handle, fcntl.LOCK_UN)
    return None
