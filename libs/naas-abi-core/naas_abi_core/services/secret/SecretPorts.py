import re
from abc import ABC, abstractmethod
from typing import Any

# What a secret key may hold: names, paths and dotted ids (``NAAS_API_KEY``,
# ``iam/signing``), nothing a ``.env`` line or an IAM pattern could be bent by.
SECRET_KEY_PATTERN = re.compile(r"[A-Za-z0-9_./:-]+")


class SecretAuthenticationError(Exception):
    pass


class InvalidSecretKey(ValueError):
    """A key with a space, ``=``, ``#``, a control character (a newline) or
    nothing at all. IAM would check it percent-encoded while an adapter writes
    it as is: a ``\n`` becomes ``%0A`` for the check and a new line in ``.env``."""


class ReservedSecretKey(InvalidSecretKey):
    """A name the process or the platform owns (a loader, interpreter, proxy or
    certificate setting, ``PATH``, ``HOME``, the deployment key, the broker's
    secrets). Saved in the store, it would reach the environment of the next
    process started from it (``abi dev up`` and compose read ``.env``): a
    ``PYTHONPATH`` or ``LD_PRELOAD`` runs code, a proxy reads provider traffic.
    The deployment sets these, never the secret store."""


# Matched without case: ``http_proxy`` is read as much as ``HTTP_PROXY``.
_RESERVED_NAMES = frozenset(
    {
        "PATH",
        "HOME",
        "SHELL",
        "IFS",
        "BASH_ENV",
        "NODE_OPTIONS",
        "NODE_EXTRA_CA_CERTS",
        "JAVA_TOOL_OPTIONS",
        "PERL5LIB",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE",
        "ABI_API_KEY",
        "ABI_CONFIG_OVERLAY",
    }
)
_RESERVED_PREFIXES = ("LD_", "DYLD_", "PYTHON", "GIT_", "NATS_")
_RESERVED_SUFFIXES = ("_PROXY",)


def is_reserved_name(key: str) -> bool:
    """Whether ``key`` names a variable of the process or the platform."""
    name = key.upper()
    return (
        name in _RESERVED_NAMES
        or name.startswith(_RESERVED_PREFIXES)
        or name.endswith(_RESERVED_SUFFIXES)
    )


def is_secret_key(key: object) -> bool:
    """Whether ``key`` can name a secret: the pattern, and no ``.`` or ``..``
    segment. An adapter that builds a path or a URL from the key (``NaasSecret``)
    would resolve one: ``mod/../../x`` is checked under ``mod/`` and reaches
    ``x``."""
    if not isinstance(key, str) or not SECRET_KEY_PATTERN.fullmatch(key):
        return False
    return not any(segment in (".", "..") for segment in key.split("/"))


def checked_key(key: object) -> str:
    """``key`` as a secret key, else ``InvalidSecretKey``."""
    if not is_secret_key(key):
        raise InvalidSecretKey(f"Not a secret key: {key!r}")
    return str(key)


def checked_writable_key(key: object) -> str:
    """``key`` as a secret key the store may set or remove: ``checked_key``,
    and not a reserved name (``ReservedSecretKey``)."""
    text = checked_key(key)
    if is_reserved_name(text):
        raise ReservedSecretKey(
            f"{text} belongs to the process or the platform: set it in the "
            "deployment's environment, not in the secret store"
        )
    return text


class ISecretAdapter(ABC):
    @abstractmethod
    def get(self, key: str, default: Any = None) -> str | Any | None:
        raise NotImplementedError()

    @abstractmethod
    def set(self, key: str, value: str):
        raise NotImplementedError()

    @abstractmethod
    def remove(self, key: str):
        raise NotImplementedError()

    @abstractmethod
    def list(self) -> dict[str, str | None]:
        raise NotImplementedError()


class ISecretService(ABC):
    __adapter: list[ISecretAdapter]

    @abstractmethod
    def get(self, key: str, default: Any = None) -> str | Any | None:
        raise NotImplementedError()

    @abstractmethod
    def set(self, key: str, value: str):
        raise NotImplementedError()

    @abstractmethod
    def remove(self, key: str):
        raise NotImplementedError()

    @abstractmethod
    def list(self) -> dict[str, str | None]:
        raise NotImplementedError()
        raise NotImplementedError()
