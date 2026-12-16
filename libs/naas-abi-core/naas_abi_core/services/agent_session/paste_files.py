"""Files that a person pastes, drops or picks into a session: their names,
their folder and the ACP ``resource_link`` blocks that point at them.

A file goes into the session's **paste folder**, outside any clone:
``<paste folder>/<file id>/<clean name>``. The transport names the folder
(``AgentTransport.paste_folder``); the file id is a short random hex id, so a
name that is taken needs no rule. The next prompt gives the agent a
``resource_link`` with a ``file://`` URI, and the agent reads the file with
its own tools. This module has no I/O and imports no adapter.
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime
from typing import Any
from urllib.parse import quote

# The folder of a session's files, under the session's own folder (the
# sandbox's home on OpenShell). Hidden, outside the clone.
PASTES_FOLDER = ".pastes"
# A file is written in pieces of at most this size (a sandbox's stdin message).
FILE_CHUNK_BYTES = 512 * 1024
# A session on an enrolled machine takes no file and gives none: ``node/v1``
# has no file operation.
NO_FILES_ON_MACHINES = "A session on an enrolled machine takes no file yet"
# The defaults of the engine configuration.
DEFAULT_MAX_FILE_BYTES = 25 * 1024 * 1024


def max_file_bytes_of(sessions: object) -> int:
    """The ``max_file_bytes`` of an ``AgentSessions`` (the service or its NATS
    client), else the default: a facade without the attribute has the default."""
    limit = getattr(sessions, "max_file_bytes", None)
    if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
        return limit
    return DEFAULT_MAX_FILE_BYTES


DEFAULT_MAX_PROMPT_FILES = 10

FILE_ID_HEX = 12
STEM_CHARS = 80
EXTENSION_CHARS = 12
# What a link's ``mimeType`` may be: ``type/subtype``, short.
MIME_CHARS = 127

# A character that a shell must quote, or that a ``file://`` URI must escape,
# becomes ``-``. ASCII only: a letter of another script is replaced too.
_UNSAFE = re.compile(r"[^A-Za-z0-9_.+@=,-]")
_FILE_ID = re.compile(rf"[0-9a-f]{{{FILE_ID_HEX}}}")
_CLEAN_NAME = re.compile(
    rf"[A-Za-z0-9_+@=,][A-Za-z0-9_.+@=,-]{{0,{STEM_CHARS + EXTENSION_CHARS}}}"
)
_MIME = re.compile(r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*/[A-Za-z0-9!#$&^_.+-]+")
# The extension of a pasted image, by its content type.
_IMAGE_EXTENSIONS = {
    "jpeg": "jpg",
    "pjpeg": "jpg",
    "svg+xml": "svg",
    "x-icon": "ico",
    "vnd.microsoft.icon": "ico",
}
# A subtype that is an extension as it is (``png``, ``webp``).
_PLAIN_SUBTYPE = re.compile(r"[a-z0-9]+")
# A URI path keeps these as they are (a clean name has no other character).
_URI_SAFE = "/:@+=,"


def new_file_id() -> str:
    """A short random id: the folder of one file."""
    return secrets.token_hex(FILE_ID_HEX // 2)


def file_id_ok(value: str) -> bool:
    return bool(_FILE_ID.fullmatch(value))


def _cleaned(text: str) -> str:
    return _UNSAFE.sub("-", text)


def _split(name: str) -> tuple[str, str]:
    stem, dot, extension = name.rpartition(".")
    if not dot or not stem:
        return name, ""
    return stem, extension


def content_type_ok(value: str | None) -> str | None:
    """The content type, when it is a bounded ``type/subtype``; else None."""
    if not value:
        return None
    value = value.split(";", 1)[0].strip().lower()
    if len(value) > MIME_CHARS or not _MIME.fullmatch(value):
        return None
    return value


def clean_name(name: str, content_type: str | None, now: datetime) -> str:
    """The name of a file in the sandbox.

    * An image (``image/*``) is ``pasted-<UTC time>.<ext>``, whatever its name
      was: a pasted screenshot has no name of its own. The extension comes
      from the content type (``image/png``: ``png``), in lower case.
    * Another file keeps its name, but each character that a shell must
      quote, or that a ``file://`` URI must escape, becomes ``-``; a leading
      ``.`` or ``-`` goes (no hidden file, no name read as an option).
    * The stem has at most 80 characters, the extension at most 12. An empty
      stem is ``file``.
    """
    kind = content_type_ok(content_type) or ""
    if kind.startswith("image/"):
        subtype = kind.split("/", 1)[1]
        extension = _IMAGE_EXTENSIONS.get(subtype) or (
            subtype if _PLAIN_SUBTYPE.fullmatch(subtype) else _split(name or "")[1]
        )
        extension = _cleaned(extension.lower()).strip(".-")[:EXTENSION_CHARS] or "img"
        return f"pasted-{now.strftime('%Y%m%d-%H%M%S')}.{extension}"
    stem, extension = _split(_cleaned(name or "").lstrip(".-"))
    stem = stem.strip(".")[:STEM_CHARS].rstrip(".") or "file"
    extension = extension[:EXTENSION_CHARS]
    return f"{stem}.{extension}" if extension else stem


def file_uri(path: str) -> str:
    """The ``file://`` URI of an absolute path."""
    return "file://" + quote(path, safe=_URI_SAFE)


def resource_link(
    path: str, name: str, content_type: str | None, size: int
) -> dict[str, Any]:
    """The ACP ``resource_link`` block of a file that is in the sandbox."""
    block: dict[str, Any] = {
        "type": "resource_link",
        "uri": file_uri(path),
        "name": name,
        "size": size,
    }
    mime = content_type_ok(content_type)
    if mime is not None:
        block["mimeType"] = mime
    return block


def link_in_folder(
    block: dict[str, Any], folder: str | None, max_bytes: int
) -> dict[str, Any] | None:
    """The ``resource_link`` block as the service keeps it, when it points at
    a file of the session's paste folder (``<folder>/<file id>/<name>``) and
    its ``name``, ``mimeType`` and ``size`` are bounded; else None."""
    if folder is None:
        return None
    if set(block) - {"type", "uri", "name", "mimeType", "size"}:
        return None
    name, uri, size = block.get("name"), block.get("uri"), block.get("size")
    if not isinstance(name, str) or not _CLEAN_NAME.fullmatch(name):
        return None
    if not isinstance(uri, str):
        return None
    prefix = file_uri(folder.rstrip("/")) + "/"
    if not uri.startswith(prefix):
        return None
    file_id, slash, rest = uri[len(prefix) :].partition("/")
    if not slash or not file_id_ok(file_id) or rest != name:
        return None
    kept: dict[str, Any] = {"type": "resource_link", "uri": uri, "name": name}
    if size is not None:
        if isinstance(size, bool) or not isinstance(size, int):
            return None
        if not 0 <= size <= max_bytes:
            return None
        kept["size"] = size
    mime = block.get("mimeType")
    if mime is not None:
        if not isinstance(mime, str) or content_type_ok(mime) != mime:
            return None
        kept["mimeType"] = mime
    return kept
