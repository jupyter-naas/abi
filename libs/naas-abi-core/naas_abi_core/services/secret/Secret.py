"""Secret Service Module

This module provides a unified interface for managing secrets across different storage systems.
The Secret service acts as a facade that coordinates multiple secret adapters, allowing applications
to retrieve, store, and manage secrets from various sources like environment variables, files,
cloud services, or other secret management systems.

The module implements the adapter pattern to support pluggable secret storage backends while
providing a consistent API for secret operations.

Classes:
    Secret: Main service class implementing ISecretService interface

Example:
    >>> from naas_abi_core.services.secret.adapters import EnvVarSecretAdapter, FileSecretAdapter
    >>> adapters = [EnvVarSecretAdapter(), FileSecretAdapter("/path/to/secrets")]
    >>> secret_service = Secret(adapters)
    >>> api_key = secret_service.get("API_KEY", "default_key")
"""

from collections.abc import Iterable
from functools import partial
from typing import Any

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    current_call_context,
    vouched_by_first_party,
)
from naas_abi_core.services.iam.enforcement import ResourceGuard
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.secret.iam_catalog import CATALOG, SECRET
from naas_abi_core.services.secret.masking import masking_strings
from naas_abi_core.services.secret.ontologies.modules.SecretEventOntology import (
    SecretError,
    SecretRemoved,
    SecretScanned,
    SecretSet,
    SecretUsed,
)
from naas_abi_core.services.secret.SecretPorts import (
    SECRET_KEY_PATTERN,
    ISecretAdapter,
    ISecretService,
    checked_key,
)
from naas_abi_core.services.ServiceBase import ServiceBase

# The scan's limits: keys per call, and characters in all its texts together.
# The time grows with both: at the limits, with keys of ~27 masking strings
# each (2048-bit PEM keys), a scan takes about 5 s. A caller with more text
# scans it in parts.
MAX_SCAN_KEYS = 256
MAX_SCAN_CHARACTERS = 4 * 1024 * 1024


class ScanTooLarge(ValueError):
    """A scan of more keys, or of more text, than its limits."""


class Secret(ServiceBase, ISecretService):
    """Secret service for managing and retrieving secrets.

    This service provides a unified interface for accessing secrets regardless of their storage location
    (environment variables, files, cloud services, etc.) through the use of adapters.

    Attributes:
        __adapter (ISecretAdapter): The adapter implementation used for retrieving secrets
            from the underlying storage system.

    Example:
        >>> secret_service = Secret(EnvVarSecretAdapter())
        >>> api_key = secret_service.get("API_KEY")
    """

    __adapters: list[ISecretAdapter]

    def __init__(
        self, adapters: list[ISecretAdapter], *, use_in: "Secret | None" = None
    ):
        super().__init__()
        self.__adapters = adapters
        # Wired into an engine, every operation is authorized per key.
        self._guard = ResourceGuard.of(CATALOG, self)
        # The engine's own service, when these adapters reach it over NATS (a
        # NATS engine's dependency container): ``use`` asks it in process.
        self.__use_in = use_in

    @property
    def adapters(self) -> list[ISecretAdapter]:
        """The wrapped secondary adapters -- public so callers (e.g.
        ``EngineNATSLoader``) can check what this service is backed by,
        mirroring ``ObjectStorageService.adapter`` (plural here since
        ``Secret`` fans out over more than one, unlike every other kernel
        service)."""
        return self.__adapters

    def __publish_event(self, event: object) -> None:
        if not self.services_wired:
            return
        if not self.services.events_available():
            return
        try:
            self.services.events.emit(event)
        except Exception as exc:  # noqa: BLE001
            # Secret operations are the source of truth; event logging must never break them.
            logger.warning(f"Secret: failed to publish event: {exc}")

    def get(self, key: str, default: Any = None) -> str:
        """Retrieve a secret value by its key.

        Searches for the secret across all configured adapters in order. Returns the value
        from the first adapter that contains the key, or the default value if not found.

        Args:
            key (str): The secret key to retrieve.
            default (Any, optional): The value to return if the key is not found.
                Defaults to None.

        Returns:
            str: The secret value if found, otherwise the default value.

        Example:
            >>> secret_service = Secret([EnvVarSecretAdapter()])
            >>> database_url = secret_service.get("DATABASE_URL", "sqlite:///:memory:")

        A caller who may not see the key gets ``default``, as for a missing one.
        """
        if not SECRET_KEY_PATTERN.fullmatch(key if isinstance(key, str) else ""):
            return default  # no such key can exist
        try:
            self._guard.require("Get", SECRET, key, not_found=_Invisible)
        except _Invisible:
            return default
        for adapter in self.__adapters:
            value = adapter.get(key, None)

            if value is not None:
                return value

        return default

    def use(self, key: str) -> str | None:
        """The value of ``key`` for a first-party service to hand on for its user
        without showing it, such as a credential of one sandbox
        (``coding_environment``'s ``grant_secret``).

        Only when the call's actor is a first-party account (``api``,
        ``engine``) acting for a user, and both may ``Use`` the key; ``Get`` is
        not needed. Any other actor, or a call for no user, gets ``None``, as
        for a missing key; a key the user may see but not use raises
        ``PermissionDeniedError``. Never send the value to a remote caller.
        """
        if self.__use_in is not None:
            # In a NATS engine's container, the engine's own service checks
            # ``Use`` for the caller and reads its adapters: over NATS, the
            # value would cross the bus, and its owner would check ``Get``.
            return self.__use_in.use(key)
        if not SECRET_KEY_PATTERN.fullmatch(key if isinstance(key, str) else ""):
            return None
        context = current_call_context()
        if not vouched_by_first_party(context) or context.on_behalf_of is None:
            return None
        try:
            self._guard.require("Use", SECRET, key, not_found=_Invisible)
        except _Invisible:
            return None
        for adapter in self.__adapters:
            value = adapter.get(key, None)
            if value is not None:
                # The key, never the value.
                self.__publish_event(SecretUsed(key=key))
                return value
        return None

    def usable(self, keys: Iterable[str]) -> tuple[str, ...]:
        """The keys of ``keys`` that ``use`` would give a value for now, in the
        order given: those the first-party account and the user it acts for
        may ``Use``, and that hold a value. No value leaves the service: the
        caller learns only which keys it may hand on (``agent_session`` records
        them before a sandbox gets them). It asks, and uses nothing: IAM logs
        neither a use nor a refusal (``use`` does, for the key it is asked
        for). Any other actor, or a call for no user, gets none."""
        wanted = tuple(dict.fromkeys(_strings(keys, "keys")))
        if self.__use_in is not None:
            return self.__use_in.usable(wanted)
        context = current_call_context()
        if not vouched_by_first_party(context) or context.on_behalf_of is None:
            return ()
        usable: list[str] = []
        for key in wanted:
            if not SECRET_KEY_PATTERN.fullmatch(key):
                continue
            if not self._guard.allowed("Use", SECRET, key):
                continue
            if any(adapter.get(key, None) is not None for adapter in self.__adapters):
                usable.append(key)
        return tuple(usable)

    def scan(self, keys: Iterable[str], texts: Iterable[str]) -> tuple[str, ...]:
        """The keys of ``keys`` whose value, or one of its masking strings (a
        line of a PEM key, ``masking.py``), is in one of ``texts``: each once, in
        the order given. Keys only: no value, no position and no part of a value
        goes into the result, a log, an error or an event.

        In process only (no NATS subject). The caller needs ``Scan`` on each
        key; a key it may not scan raises the same ``ResourceNotFoundError`` as
        a key that does not exist, and each key is checked before any value is
        read. A first-party account (``api``, ``engine``) scans only for a user,
        who bounds it, as for ``use``: with no user, each key is not scannable.
        At most ``MAX_SCAN_KEYS`` keys and ``MAX_SCAN_CHARACTERS`` characters of
        text, else ``ScanTooLarge``.
        """
        if self.__use_in is not None:
            # In a NATS engine's container, the engine's own service reads its
            # adapters: over NATS, the values would cross the bus.
            return self.__use_in.scan(keys, texts)
        wanted = tuple(dict.fromkeys(_strings(keys, "keys")))
        written = _strings(texts, "texts")
        if len(wanted) > MAX_SCAN_KEYS:
            raise ScanTooLarge(f"A scan takes at most {MAX_SCAN_KEYS} keys.")
        if sum(len(text) for text in written) > MAX_SCAN_CHARACTERS:
            raise ScanTooLarge(
                f"A scan takes at most {MAX_SCAN_CHARACTERS} characters of text."
            )
        for key in wanted:
            checked_key(key)
        context = current_call_context()
        if wanted and vouched_by_first_party(context) and context.on_behalf_of is None:
            # api and engine hold Scan everywhere for the user they act for:
            # for no one, they would scan every workspace's secrets.
            raise _not_scannable(wanted[0])
        for key in wanted:
            try:
                self._guard.require(
                    "Scan", SECRET, key, not_found=partial(_not_scannable, key)
                )
            except PermissionDeniedError:
                raise _not_scannable(key) from None
        # One string, so that many short texts (the lines of a diff) cost one
        # search per masking string. NUL joins them: a masking string with a
        # NUL in it is searched in each text, so no match spans two texts.
        joined = "\0".join(written)
        found: list[str] = []
        for key in wanted:
            value = self.__value(key)
            if value is None:
                raise _not_scannable(key)
            if any(
                mask
                and (
                    mask in joined
                    if "\0" not in mask
                    else any(mask in text for text in written)
                )
                for mask in masking_strings(value)
            ):
                found.append(key)
        # Keys only: no value and no text.
        self.__publish_event(
            SecretScanned(keys=",".join(wanted), found=",".join(found))
        )
        return tuple(found)

    def __value(self, key: str) -> str | None:
        for adapter in self.__adapters:
            value = adapter.get(key, None)
            if value is not None:
                return value
        return None

    def set(self, key: str, value: str):
        """Set a secret value across all configured adapters.

        Stores the secret key-value pair in all adapters. This ensures consistency
        across different secret storage systems.

        Args:
            key (str): The secret key to set.
            value (str): The secret value to store.

        Note:
            If any adapter fails to set the value, the operation continues with
            remaining adapters. Consider implementing error handling based on
            your specific requirements.

        Example:
            >>> secret_service = Secret([EnvVarSecretAdapter(), FileSecretAdapter()])
            >>> secret_service.set("API_KEY", "your-secret-api-key")
        """
        checked_key(key)
        self._guard.require("Set", SECRET, key)
        try:
            for adapter in self.__adapters:
                adapter.set(key, value)
        except Exception as exc:
            self.__publish_event(
                SecretError(key=key, operation="set", message=str(exc))
            )
            raise
        self.__publish_event(SecretSet(key=key))

    def remove(self, key: str):
        """Remove a secret key from all configured adapters.

        Deletes the specified key from all adapters. This ensures the secret
        is completely removed from all storage systems.

        Args:
            key (str): The secret key to remove.

        Note:
            If any adapter fails to remove the key, the operation continues with
            remaining adapters. The method does not raise exceptions for missing keys.

        Example:
            >>> secret_service = Secret([EnvVarSecretAdapter(), FileSecretAdapter()])
            >>> secret_service.remove("OLD_API_KEY")
        """
        checked_key(key)
        self._guard.require("Remove", SECRET, key)
        try:
            for adapter in self.__adapters:
                adapter.remove(key)
        except Exception as exc:
            self.__publish_event(
                SecretError(key=key, operation="remove", message=str(exc))
            )
            raise
        self.__publish_event(SecretRemoved(key=key))

    def list(self) -> dict[str, str | None]:
        """Retrieve all secrets from all configured adapters.

        Combines secrets from all adapters into a single dictionary. When the same
        key exists in multiple adapters, the value from the adapter with higher
        priority (earlier in the list) takes precedence.

        Returns:
            Dict[str, str]: A dictionary containing all secret key-value pairs.

        Note:
            The order of adapters matters for conflict resolution. Adapters are
            processed in reverse order, so earlier adapters override later ones.

        Example:
            >>> secret_service = Secret([EnvVarSecretAdapter(), FileSecretAdapter()])
            >>> all_secrets = secret_service.list()
            >>> print(f"Found {len(all_secrets)} secrets")

        Wired into an engine, only the keys the caller may list are returned,
        with a value only where it may also ``Get`` it.
        """
        secrets = {}

        for adapter in [adapter for adapter in self.__adapters][::-1]:
            secrets.update(adapter.list())

        listed = self._guard.filter("List", SECRET, secrets, lambda key: key)
        readable = set(self._guard.filter("Get", SECRET, listed, lambda key: key))
        return {key: secrets[key] if key in readable else None for key in listed}


def _strings(items: Iterable[str], name: str) -> tuple[str, ...]:
    """``items`` as a tuple of strings; one string is refused, not read as its
    characters."""
    if isinstance(items, (str, bytes)):
        raise TypeError(f"{name} must be a collection of strings, not one string.")
    kept = tuple(items)
    if not all(isinstance(item, str) for item in kept):
        raise TypeError(f"{name} must hold strings only.")
    return kept


def _not_scannable(key: str) -> ResourceNotFoundError:
    """A key the caller may not scan, or that does not exist: one error for both."""
    return ResourceNotFoundError(f"secret/{key}", message=f"No secret {key} to scan.")


class _Invisible(Exception):
    """A key the caller may not see: ``get`` answers as for a missing one."""
