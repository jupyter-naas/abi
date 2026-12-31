"""The IAM domain service: who may do what, for every kernel service.

Domain services call ``require`` and ``filter``; both read the caller from the
current ``CallContext`` (never from a request field). IAM authorizes its own
operations with its own ``iam:*`` catalog, like any other service.

Effective policies are cached per principal and dropped on every change made
through this service. A change another process made applies within
``revision_check_seconds`` (2 by default): before it reads a cached subject, the
service compares the store's revision (every write that changes who may do
what bumps it), at most that often, and drops its caches when it moved. An
unchanged subject is kept up to ``subject_ttl_seconds`` (600 by default);
placements and token floors for ``cache_ttl_seconds`` (60 by default, the bound
the engine's configuration keeps). Change listeners (the NATS primary) hear each
new store revision.
"""

from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, NoReturn, TypeVar

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    FIRST_PARTY_ACCOUNTS,
    CallContext,
    as_service_account,
    current_call_context,
)
from naas_abi_core.engine.call_context import (
    Principal as CallPrincipal,
)
from naas_abi_core.engine.nats_auth import (
    AGENT_SESSION_AUDIENCE,
    API_KEY_AUDIENCE,
    APP_AUDIENCE,
    CODING_AUDIENCE,
    DELEGATED_AUDIENCES,
    KERNEL_AUDIENCES,
    NATS_AUDIENCE,
    PREVIEW_AUDIENCE,
    SESSION_AUDIENCE,
    IssuedToken,
    JWKSVerifier,
    TokenClaims,
    epoch_us,
    host_audience,
    issuable_audience,
    seconds_us,
)
from naas_abi_core.services.iam import (
    action_log,
    agent_accounts,
    broker,
    grants,
    keys,
    listing,
    machines,
    module_scopes,
    modules,
    own_events,
    roles,
)
from naas_abi_core.services.iam.adapters.secondary.authorizer__policy import (
    PolicyAuthorizer,
)
from naas_abi_core.services.iam.catalog import (
    LEVELS,
    ActionCatalog,
    CatalogRegistry,
    Level,
    ResourceType,
    removed_actions,
)
from naas_abi_core.services.iam.evaluator import token_statements
from naas_abi_core.services.iam.exchange import TokenExchanger
from naas_abi_core.services.iam.iam_catalog import CATALOG, SEALS
from naas_abi_core.services.iam.IAMPorts import (
    KIND_PREFIXES,
    MOVE_COUNTS,
    Attachment,
    AuditEvent,
    Bound,
    ContainerMove,
    ContainerRecord,
    CreatedKey,
    Decision,
    EffectiveStatement,
    Explanation,
    FilterResult,
    GrantableAction,
    GrantableCatalog,
    GrantNotHeldError,
    GroupMapping,
    IAMConflictError,
    IAMNotFoundError,
    IAMSecrets,
    IAMStore,
    IAuthorizer,
    IdentityAuthenticator,
    IdpBinding,
    IIAMService,
    KeyKind,
    KeyRecord,
    KeyRefusedError,
    LegacyScopeSet,
    ManifestRecord,
    ManifestStatus,
    ManifestSubmission,
    Membership,
    NameRewriter,
    Page,
    PendingGrant,
    PermissionDeniedError,
    Placement,
    Policy,
    PolicySource,
    PrincipalKind,
    PrincipalRecord,
    Seal,
    Subject,
    TokenExchange,
    ViewAsVerdict,
    container_move,
    new_id,
)
from naas_abi_core.services.iam.names import (
    EVERYWHERE,
    MY_CONTAINERS_SCOPE,
    PLATFORM_SCOPE,
    UNRESOLVED,
    as_container,
    container_name,
    container_of_scope,
    has_wildcard,
    is_below,
    is_membership_scope,
    is_old_scope,
    matches,
    owner_ancestors,
    parse_container,
    parse_resource_name,
    resource_name,
    substitute,
    top_container,
    validate_owner_scope,
    validate_scope,
    variables,
    within,
    within_owner,
)
from naas_abi_core.services.iam.policy import (
    MAX_DEPTH,
    SCOPE_PREFIX,
    PolicyDocument,
    PolicyValidationError,
    Statement,
    bind_variables,
    check_owned_document,
    denies_beyond_scope,
    is_given,
    parse_policy_document,
    within_scope,
)
from naas_abi_core.services.iam.tokens import TokenIssuer, normalize_scope

# The legacy issuer of the accounts of the old Nexus login, kept while they
# link to an identity provider: such a user is named on a call by its Nexus
# user id. IAM records it as a user of this issuer, subject = that id.
LEGACY_NEXUS_ISSUER = "urn:abi:nexus"

_PRINCIPAL_ID = re.compile(r"^(usr|grp|sa)_[0-9a-z]{26}$")
_T = TypeVar("_T")

AuthorizerFactory = Callable[[PolicySource], IAuthorizer]


def principal_resource(principal_id: str) -> str:
    return resource_name("iam", "principal", principal_id)


def _owned_resource(type_name: str, item_id: str, owner_scope: str) -> str:
    """A policy or a group, named in the container that owns it,
    ``<owner>/iam:<type>/<id>``; the platform's ``abi:iam:<type>/<id>``, which no
    ``${scope}`` reaches, the platform's included (``AGENTS.md``, "Attachments and
    scope"). An owner of the grammar before container paths names it in
    ``names.UNRESOLVED`` until it is rewritten."""
    return resource_name("iam", type_name, item_id, container=as_container(owner_scope))


def group_resource(group_id: str, owner_scope: str = PLATFORM_SCOPE) -> str:
    return _owned_resource("group", group_id, owner_scope)


def policy_resource(policy_id: str, owner_scope: str = PLATFORM_SCOPE) -> str:
    return _owned_resource("policy", policy_id, owner_scope)


def attachment_resource(policy_id: str, principal_id: str, scope: str | None) -> str:
    """Named in the attachment's scope's container, so no ``${scope}`` grant
    reaches past its scope; below a container, in that container ("Grant only
    what you hold" checks what it grants under it). An unscoped one, one at
    the platform and one at ``${my workspaces}`` (which may reach any
    container), at the platform, which only unscoped grants reach (the
    platform admin's)."""
    container = (
        PLATFORM_SCOPE
        if scope is None or is_membership_scope(scope)
        else as_container(container_of_scope(scope))
    )
    return resource_name(
        "iam",
        "attachment",
        [policy_id, principal_id],
        kind="path",
        container=container,
    )


def view_as_resource(principal_id: str, container: str) -> str:
    """``<container>/iam:view_as/<principal id>``: viewing as a person in a
    container, what ``iam:ViewAs`` is decided on. Named in the container the view
    is of, so an admin's role at it, or below it, reaches it and no other."""
    return resource_name(
        "iam", "view_as", principal_id, container=as_container(container)
    )


# A variable of a pattern but ``${scope}``: free, when asking what a pattern may name.
_FREE_VARIABLE = re.compile(r"\$\{(?!scope\})[^}]+\}")

_PROVIDER_NAME = re.compile(r"^[a-z0-9-]{1,32}$")


def _grantee(provider: str, value: str, *, email: bool = True) -> tuple[str, str]:
    """A provider name, and an email (lower case) or a groups claim value."""
    if not _PROVIDER_NAME.match(provider or ""):
        raise ValueError(f"{provider!r} is not a provider name")
    value = (value or "").strip()
    if email:
        value = value.lower()
        if "@" not in value[1:-1] or any(c.isspace() for c in value):
            raise ValueError(f"{value!r} is not an email address")
    elif not value:
        raise ValueError("A binding names a groups claim value")
    return provider, value


def _invitee(provider: str, email: str) -> str:
    """The principal part of a pending grant's resource: who is not here yet."""
    return f"pending:{provider}:{email}"


def _bound_group(provider: str, claim_value: str) -> str:
    """The name of the ABI group an IdP group's binding is carried by."""
    return f"idp:{provider}:{claim_value}"


def _cursor_binding(binding: Sequence[str]) -> str:
    """The caller and listing a sealed cursor is for, as a digest."""
    import hashlib
    import json

    return hashlib.sha256(json.dumps(list(binding)).encode()).hexdigest()[:32]


def _grant_resource(grant: PendingGrant) -> str:
    return attachment_resource(
        grant.policy_id, _invitee(grant.provider, grant.email), grant.scope
    )


def key_resource(principal_id: str, key_id: str) -> str:
    return resource_name("iam", "key", [principal_id, key_id], kind="path")


def manifest_resource(principal_id: str) -> str:
    return resource_name("iam", "manifest", principal_id)


def placement_resource(service: str, id_key: str) -> str:
    return resource_name("iam", "placement", [service, id_key], kind="path")


def container_resource(service: str, type_name: str, id: str) -> str:
    """IAM's record of a container, at the platform: ``iam:container/<s>/<t>/<id>``."""
    return resource_name("iam", "container", [service, type_name, id], kind="path")


def catalog_resource(service: str) -> str:
    return resource_name("iam", "catalog", service)


# The engine's own service key, for its client-role engines: they
# exchange it like any other key. Sealed to engine, like every iam/ secret.
ENGINE_KEY_SECRET = "iam/service-keys/engine"
# The key the engine seals the job triggers it stores with (HMAC-SHA256).
TRIGGER_SEAL_SECRET = "iam/job-trigger-seal"
TRIGGER_SEAL_VERSION = "v1"
ENGINE_KEY_DESCRIPTION = "client-role engines"
# A first-party module's key the deployment generated, registered at boot
# (``provision_first_party_module``); replaced when .env holds a new one.
SEEDED_KEY_DESCRIPTION = "deployment key (registered at engine boot)"
# Who approved a first-party module's own manifest.
FIRST_PARTY_DECIDER = "engine (first-party module)"
_LAST_USED_RESOLUTION = timedelta(minutes=1)
# The default life of a ``ci/`` or ``machine/`` key (``_KeySpec.expiry``).
_ROTATED_KEY_EXPIRY = timedelta(days=90)
_ROTATED_KEY_PREFIXES = ("ci/", machines.PREFIX)


class _Flight:
    """One compute of a key in progress: its caller computes, the others wait."""

    __slots__ = ("done", "error", "owner", "value", "waiters")

    def __init__(self) -> None:
        self.done = threading.Event()
        self.owner = threading.get_ident()
        self.value: Any = None
        self.error: BaseException | None = None
        self.waiters = 0


# The principals that the running compute of a subject has read, by id (None: the store
# has none). Unset outside of one: it never outlives its compute.
_LOOKED_UP: ContextVar[dict[str, PrincipalRecord | None] | None] = ContextVar(
    "iam_looked_up", default=None
)


class _TTLCache:
    """A bounded LRU whose entries expire, computed once per key at a time.

    A key missing or expired is computed by the first caller to ask; the callers
    that ask meanwhile wait for that compute and get its value, or its error
    (nothing is stored then). Only the key's own compute is waited for: no lock
    is held while computing, so a compute may read other caches, other keys of
    this one, or (computing it again, not stored) its own key.

    ``clear`` bumps a generation and forgets the computes in flight: a value
    computed while a clear happened is returned to its caller and to the callers
    already waiting for it (their calls began before the clear), but never
    stored, and no call made after the clear waits for it. So a change cannot be
    undone by a lookup that read the store just before it.
    """

    def __init__(self, ttl_seconds: float, size: int) -> None:
        self._ttl = ttl_seconds
        self._size = size
        self._entries: OrderedDict[Any, tuple[float, Any]] = OrderedDict()
        self._flights: dict[Any, _Flight] = {}
        self._generation = 0
        self._lock = threading.Lock()

    def get(self, key: Any, compute: Callable[[], _T]) -> _T:
        now = time.monotonic()
        with self._lock:
            found = self._entries.get(key)
            if found is not None and found[0] > now:
                self._entries.move_to_end(key)
                return found[1]
            flight = self._flights.get(key)
            if flight is None:
                flight = self._flights[key] = _Flight()
                generation = self._generation
                leads = True
            elif flight.owner == threading.get_ident():
                leads = False  # its own compute asks again: never wait for itself
                flight = None
            else:
                flight.waiters += 1
                leads = False
        if flight is None:
            return compute()
        if not leads:
            flight.done.wait()
            if isinstance(flight.error, Exception):
                raise flight.error
            if flight.error is not None:
                # Its compute was interrupted (KeyboardInterrupt, a thread's
                # exit): no error of the key's own, so ask again.
                return self.get(key, compute)
            return flight.value
        try:
            value = compute()
        except BaseException as exc:
            flight.error = exc
            self._land(key, flight)
            raise
        flight.value = value
        self._land(key, flight, generation, (now + self._ttl, value))
        return value

    def get_many(
        self, keys: Iterable[Any], compute: Callable[[list[Any]], Mapping[Any, Any]]
    ) -> dict[Any, Any]:
        """The value of each of ``keys``, as ``get`` gives it: the cached ones;
        those another caller is computing, waited for; the others computed
        together by one ``compute(missing)``, which answers for each key it is
        given (one it leaves out is None). Its own computes are made first, so
        two callers each waiting for the other's keys never wait for each other.
        A failed compute stores nothing and fails the keys' waiters too."""
        wanted = list(dict.fromkeys(keys))
        now = time.monotonic()
        found: dict[Any, Any] = {}
        leading: list[tuple[Any, _Flight]] = []
        again: list[Any] = []  # its own compute asks again: computed, not stored
        waiting: list[tuple[Any, _Flight]] = []
        with self._lock:
            generation = self._generation
            for key in wanted:
                entry = self._entries.get(key)
                if entry is not None and entry[0] > now:
                    self._entries.move_to_end(key)
                    found[key] = entry[1]
                    continue
                flight = self._flights.get(key)
                if flight is None:
                    flight = self._flights[key] = _Flight()
                    leading.append((key, flight))
                elif flight.owner == threading.get_ident():
                    again.append(key)
                else:
                    flight.waiters += 1
                    waiting.append((key, flight))
        missing = [key for key, _ in leading] + again
        if missing:
            try:
                computed = compute(missing)
            except BaseException as exc:
                for key, flight in leading:
                    flight.error = exc
                    self._land(key, flight)
                raise
            for key, flight in leading:
                flight.value = found[key] = computed.get(key)
                self._land(key, flight, generation, (now + self._ttl, flight.value))
            for key in again:
                found[key] = computed.get(key)
        for key, flight in waiting:
            flight.done.wait()
            if isinstance(flight.error, Exception):
                raise flight.error
            if flight.error is not None:
                # Its compute was interrupted: ask again, as ``get`` does.
                found[key] = self.get_many([key], compute)[key]
            else:
                found[key] = flight.value
        return {key: found[key] for key in wanted}

    def _land(
        self,
        key: Any,
        flight: _Flight,
        generation: int | None = None,
        entry: tuple[float, Any] | None = None,
    ) -> None:
        """End ``flight``: store its entry unless a clear happened meanwhile,
        then wake its waiters."""
        with self._lock:
            if self._flights.get(key) is flight:
                del self._flights[key]
            if entry is not None and generation == self._generation:
                self._entries[key] = entry
                self._entries.move_to_end(key)
                while len(self._entries) > self._size:
                    self._entries.popitem(last=False)
        flight.done.set()

    def clear(self) -> None:
        with self._lock:
            self._generation += 1
            self._entries.clear()
            self._flights.clear()


# How long an unchanged subject (and the policies it holds) is kept, and how often
# the store's revision is compared before a cached one is read.
SUBJECT_TTL_SECONDS = 600
REVISION_CHECK_SECONDS = 2


# A group's description: a sentence or two of what it is for (``update_group``).
MAX_GROUP_DESCRIPTION = 1000


def _group_description(description: str | None) -> str | None:
    """A description as stored: trimmed, None when empty; one too long is refused."""
    text = (description or "").strip()
    if len(text) > MAX_GROUP_DESCRIPTION:
        raise ValueError(
            f"A group's description is at most {MAX_GROUP_DESCRIPTION} characters"
        )
    return text or None


# The members of a group with when each joined (None: before the store kept the
# date), sorted by member id: what the membership cache keeps of a group.
_MemberDates = tuple[tuple[str, datetime | None], ...]


def _member_dates(dates: Mapping[str, datetime | None]) -> _MemberDates:
    return tuple(sorted(dates.items(), key=lambda item: item[0]))


class CachedRecords:
    """The store's principal, policy and attachment records and who is in which
    group, read through an IAM service's caches (``IAMService.records``, #1833,
    #1850): as fresh as its decisions, the same records its read operations
    answer with.

    No decision, as ``IAMService.store`` makes none: for in-process code that
    reads the store already (Nexus's people lists, which their routes
    authorized), never for a caller of its own. It reads only: every change
    goes through the service, which drops these caches."""

    def __init__(self, service: IAMService) -> None:
        self._service = service

    def get_principal(self, principal_id: str) -> PrincipalRecord:
        record = self._service._cached_principal(principal_id)
        if record is None:
            raise IAMNotFoundError(f"Principal {principal_id} not found")
        return record

    def get_principals(
        self, principal_ids: Sequence[str]
    ) -> dict[str, PrincipalRecord]:
        return self._service._cached_principals(principal_ids)

    def get_policy(self, policy_id: str) -> Policy:
        policy = self._service._cached_policy(policy_id)
        if policy is None:
            raise IAMNotFoundError(f"Policy {policy_id} not found")
        return policy

    def list_attachments(
        self, *, principal_id: str | None = None, policy_id: str | None = None
    ) -> list[Attachment]:
        return self._service._cached_attachments(principal_id, policy_id)

    def attachments_for(self, principal_ids: Sequence[str]) -> list[Attachment]:
        return self._service._cached_attachments_for(principal_ids)

    def groups_of(self, member_id: str) -> list[str]:
        return list(self._service._cached_groups_of(member_id))

    def groups_of_members(self, member_ids: Sequence[str]) -> dict[str, list[str]]:
        found = self._service._cached_groups_of_members(member_ids)
        return {member: list(groups) for member, groups in found.items()}


class IAMService(IIAMService, PolicySource):
    def __init__(
        self,
        store: IAMStore,
        authorizer: AuthorizerFactory | None = None,
        *,
        cache_ttl_seconds: float = 60.0,
        cache_size: int = 4096,
        subject_ttl_seconds: float = SUBJECT_TTL_SECONDS,
        revision_check_seconds: float = REVISION_CHECK_SECONDS,
        seals: Sequence[Seal] = SEALS,
        secrets: IAMSecrets | None = None,
        access_ttl_seconds: int = 600,
        key_rotation_days: int = 30,
        auto_approve: bool = False,
    ) -> None:
        self.store = store
        self._registry = CatalogRegistry()
        self._seals = tuple(seals)
        # Kept until the store's revision moves (``_check_revision``): a profile
        # rebuilt every minute was a quarter of a platform admin's requests.
        subject_ttl = max(subject_ttl_seconds, cache_ttl_seconds)
        self._subjects = _TTLCache(subject_ttl, cache_size)
        self._policies = _TTLCache(subject_ttl, cache_size)
        # Never staler than cache_ttl_seconds, the bound the configuration keeps.
        self._revision_check_seconds = min(revision_check_seconds, cache_ttl_seconds)
        self._revision_checked_at = time.monotonic()
        self._revision_check_lock = threading.Lock()
        # Every placement, their index, and the registry of containers.
        self._placements = _TTLCache(cache_ttl_seconds, 3)
        self._floors = _TTLCache(cache_ttl_seconds, 1)
        # The records the read operations answer with (#1833): principals by id
        # (None: not found) and attachments by (principal, policy). Policies are
        # ``_policies``'. Each dropped with the rest, so as fresh as a decision.
        self._principals = _TTLCache(cache_ttl_seconds, cache_size)
        self._attachments = _TTLCache(cache_ttl_seconds, cache_size)
        # Who is in which group (#1850), kept as the records are: the members of
        # a group with when each joined, the groups of a member, the membership
        # groups of a container.
        self._group_members = _TTLCache(cache_ttl_seconds, cache_size)
        self._member_groups = _TTLCache(cache_ttl_seconds, cache_size)
        self._container_groups = _TTLCache(cache_ttl_seconds, cache_size)
        # Those records for in-process readers of the store (``CachedRecords``).
        self.records = CachedRecords(self)
        self._pending_index: tuple[int, frozenset[tuple[str, str]]] | None = None
        self._listeners: list[Callable[[int], None]] = []
        self._audit_listeners: list[Callable[[AuditEvent], None]] = []
        # Nothing is cached yet: the store as it is now is what this service saw.
        self._seen_revision: int | None = store.revision()
        self._seal_key: bytes | None = None
        # The account holding each module id (``_module_id_holder``): an older
        # account never appears later, so the holder only changes when it is
        # deleted, which a point lookup sees.
        self._module_id_holders: dict[str, str] = {}
        self._seal_lock = threading.Lock()
        self._approve_lock = threading.Lock()
        for catalog in store.list_catalogs():
            self._registry.register(catalog)
        self._registry.register(CATALOG)
        # The action log reads each action's level (#1865).
        action_log.know(self._registry.all())
        self.authorizer = (authorizer or PolicyAuthorizer)(self)
        if secrets is None:
            from naas_abi_core.services.iam.adapters.secondary.IAMSecretsMemory import (
                IAMSecretsMemory,
            )

            secrets = IAMSecretsMemory()
        self.secrets = secrets
        self.tokens = TokenIssuer(
            store,
            secrets,
            access_ttl_seconds=access_ttl_seconds,
            rotation_days=key_rotation_days,
        )
        self.auto_approve = auto_approve
        # What reads an identity provider's token, for the exchange to a session
        # (set by the engine once the identity service is loaded).
        self.identity_authenticator: IdentityAuthenticator | None = None
        # Where IAM records its own changes (``own_events``): the engine's event
        # service once loaded; None sends them to the process's, if any.
        self.events: own_events.EventEmitter | None = None
        # The listers registered in process, by (service, type), and those remote
        # modules serve (set by a serving engine on NATS): "Publishers and listing".
        self._listers: dict[tuple[str, str], listing.ResourceLister] = {}
        self.remote_listers: listing.ListerDirectory | None = None
        self._exchanger = TokenExchanger(self)
        # Whatever a token exchange accepts as its subject: a session or any
        # delegated token, and tokens a revocation cut off are refused.
        self.exchange_verifier = JWKSVerifier(
            self.jwks,
            audiences=(SESSION_AUDIENCE, *DELEGATED_AUDIENCES),
            revoked=self.token_revoked,
        )

    # =========================================================================
    # Decisions: the caller is the current CallContext.
    # =========================================================================

    def authorize(self, action: str, resource: str) -> Decision:
        """Whether the current caller may perform ``action`` on ``resource``."""
        return self.authorizer.check(current_call_context(), action, resource)

    def authorize_declared(
        self,
        action: str,
        resource_type: str,
        parts: Sequence[str],
        *,
        container: str | None = None,
    ) -> tuple[Decision, str]:
        service, _, name = action.partition(":")
        catalog = self._registry.get(service)
        if (
            catalog is None
            or not catalog.module
            or catalog.action(name) is None
            or catalog.resource_type(resource_type) is None
        ):
            raise IAMNotFoundError(
                f"No module declares {action} on {service}:{resource_type}"
            )
        where = self._known_container(container) if container else self.call_container()
        if where == UNRESOLVED:
            # A container IAM does not know names nothing: not found.
            unknown = container or current_call_context().container or ""
            return Decision(False, False, "implicit_deny"), unknown
        declared = catalog.resource_type(resource_type)
        if declared is not None and declared.container:
            # A container's own resource is the container: registered, never placed.
            values = [parts] if isinstance(parts, str) else list(parts)
            found = (
                self.container(service, resource_type, values[0])
                if len(values) == 1
                else None
            )
            if found is None:
                # No such container (or not one id): denied, named as it would be,
                # its parts as one id, so the name never fails.
                return Decision(False, False, "implicit_deny"), resource_name(
                    service,
                    resource_type,
                    "/".join(values) or "-",
                    container=where or PLATFORM_SCOPE,
                )
            return self.authorize(action, found), found
        resource = module_scopes.declared_resource(
            catalog, resource_type, list(parts), container=where or PLATFORM_SCOPE
        )
        return self.authorize(action, resource), resource

    def filter(self, action: str, resources: Iterable[str]) -> FilterResult:
        """The resources the current caller may perform ``action`` on, in order,
        plus prefix hints a store can push down."""
        return self.authorizer.filter(current_call_context(), action, resources)

    def allows_every(self, action: str, service: str, resource_type: str) -> bool:
        """Whether the current caller may perform ``action`` on every resource
        of the type: a whole-store read can then skip per-item checks."""
        return self.authorizer.allows_every(
            current_call_context(), action, service, resource_type
        )

    def explain(
        self, action: str, resource: str, *, principal_id: str | None = None
    ) -> Explanation:
        """Which statement decides, for the caller or for ``principal_id``: IAM's
        id, or a user by the id Nexus names them (a session's ``user-...``), found
        as a call made for that user is (``_resolve``).

        Needs ``iam:Explain`` on the principal asked about, as named.
        """
        current = current_call_context()
        subject_id = principal_id if principal_id is not None else current.principal.id
        # Authorized before anything is read: a caller without iam:Explain learns
        # nothing about the principal, not even whether it exists or is a group.
        self.require(
            "iam:Explain",
            principal_resource(subject_id),
            not_found=lambda: IAMNotFoundError(f"Principal {subject_id} not found"),
        )
        if principal_id is None:
            return self.authorizer.explain(current, action, resource)
        record = self._explained(principal_id)
        if record.kind == "group":
            raise ValueError("Explain a user or a service account, not a group")
        ctx = CallContext(principal=_call_principal(record))
        return self.authorizer.explain(ctx, action, resource)

    def _explained(self, principal_id: str) -> PrincipalRecord:
        """The principal ``explain`` asks about: by IAM's id, else the user a call
        naming them that way acts for."""
        if _PRINCIPAL_ID.match(principal_id):
            return self._get_principal(principal_id)
        record = self._resolve(CallPrincipal(id=principal_id, kind="user"))
        if record is None:
            raise IAMNotFoundError(f"Principal {principal_id} not found")
        return record

    # =========================================================================
    # PolicySource: what the policy authorizer reads.
    # =========================================================================

    @property
    def catalogs(self) -> CatalogRegistry:
        return self._registry

    def seals(self) -> Sequence[Seal]:
        return self._seals

    def subject(
        self, ctx: CallContext, side: Literal["actor", "user"]
    ) -> Subject | None:
        principal = ctx.principal if side == "actor" else ctx.on_behalf_of
        if principal is None:
            return None
        key = (principal.kind, principal.id, principal.name, principal.groups)
        self._check_revision()
        subject = self._subjects.get(key, lambda: self._compute_subject(principal))
        issued_at = ctx.token_issued_at
        if (
            issued_at is not None
            and subject.status == "active"
            and self._revoked_since(principal.id, seconds_us(issued_at))
        ):
            # The token was issued before its principal's tokens were revoked:
            # it is no longer honoured, however long the call that holds it runs.
            return replace(subject, status="suspended")
        return subject

    def _held_attachments(
        self, principal: CallPrincipal, record: PrincipalRecord | None
    ) -> list[tuple[Attachment, str | None]]:
        """The attachments of ``principal`` and of each of its active groups,
        static or carried in the token's ``grp``: each with the group it came
        through (None: its own)."""
        holders: list[tuple[str, str | None]] = []
        groups = self.store.groups_of(record.id) if record is not None else []
        self._look_up([*groups, *principal.groups])
        if record is not None:
            holders.append((record.id, None))
            for group_id in groups:
                holders.append((group_id, group_id))
        # Mapped IdP groups travel in the token's grp claim (§2). Only ids of
        # groups count: an id of a user or an account must never lend its
        # policies.
        for group_id in sorted(principal.groups):
            if all(group_id != held for held, _ in holders) and self._is_group(
                group_id
            ):
                holders.append((group_id, group_id))
        active_groups = {
            group_id for _, group_id in holders if group_id and self._active(group_id)
        }
        via = dict(holders)
        return [
            (attachment, via.get(attachment.principal_id))
            for attachment in self.store.attachments_for([held for held, _ in holders])
            # A suspended group grants nothing.
            if via.get(attachment.principal_id) in (None, *active_groups)
        ]

    def _compute_subject(
        self, principal: CallPrincipal, *, fresh: bool = False
    ) -> Subject:
        """``fresh``: read every policy from the store, never from the cache. The
        groups are read from the store too, each one once (``_looked_up``)."""
        if principal.kind == "anonymous":
            return Subject(principal.id, "active", ())
        looked = _LOOKED_UP.set({})
        try:
            return self._subject_of(principal, fresh=fresh)
        finally:
            _LOOKED_UP.reset(looked)

    def _subject_of(self, principal: CallPrincipal, *, fresh: bool) -> Subject:
        record = self._resolve(principal)
        status = record.status if record is not None else "active"
        statements: list[EffectiveStatement] = []
        if record is not None and self._module_id_refused(record) is not None:
            # A module id names one module: an account of a reserved id, or of
            # one another account holds, holds nothing.
            return Subject(principal.id, status, ())
        held = self._held_attachments(principal, record)
        memberships: list[tuple[str, str]] | None = None
        # The roles reached at a container that brings the platform companions,
        # through ${my workspaces}: (role, group holding it, membership group).
        companion_roles: list[tuple[str, str | None, str]] = []
        # A container's bounds: what its membership groups hold at it bounds what
        # ${my workspaces} grants there, and grants nothing itself ("Bounds").
        bounds_at = self._membership_bounds(held, fresh=fresh)
        # The levels the roles reached through ${my workspaces} give at each
        # container: with the roles held there, what caps a given statement.
        reached_levels: dict[str, set[Level]] = {}
        for attachment, group in held:
            if self._is_bound(attachment, group):
                statements += [
                    effective
                    for effective in self._statements_of(
                        attachment.policy_id, attachment, group, fresh=fresh
                    )
                    if effective.statement.effect == "Deny"
                ]
                continue
            if not is_membership_scope(attachment.scope):
                statements += self._statements_of(
                    attachment.policy_id, attachment, group, fresh=fresh
                )
                continue
            if memberships is None:
                memberships = self._memberships(principal, record)
            reached = self._membership_reach(
                attachment.policy_id, group, memberships, fresh=fresh
            )
            if not reached:
                # Applied nowhere, its Denies still refuse as written.
                statements += [
                    effective
                    for effective in self._statements_of(
                        attachment.policy_id,
                        replace(attachment, scope=None),
                        group,
                        fresh=fresh,
                    )
                    if effective.statement.effect == "Deny"
                ]
            for container, membership_group in reached:
                statements += self._bounded(
                    [
                        replace(effective, membership_group=membership_group)
                        for effective in self._statements_of(
                            attachment.policy_id,
                            replace(attachment, scope=container),
                            group,
                            fresh=fresh,
                        )
                    ],
                    attachment.policy_id,
                    bounds_at.get(container, ()),
                    fresh=fresh,
                )
                if attachment.policy_id in roles.ROLE_LEVELS:
                    reached_levels.setdefault(container, set()).update(
                        roles.ROLE_LEVELS[attachment.policy_id]
                    )
                if attachment.policy_id in roles.ROLES and self._brings_companions(
                    container
                ):
                    companion_roles.append(
                        (attachment.policy_id, group, membership_group)
                    )
        statements += self._membership_companion(
            companion_roles, {a.policy_id for a, _ in held}, fresh=fresh
        )
        if memberships is None:
            memberships = self._memberships(principal, record)
        statements += self._given(memberships, held, reached_levels, fresh=fresh)
        if principal.kind == "user":
            # builtin.self is held by every user, implicitly.
            statements += self._statements_of(roles.SELF, None, None, fresh=fresh)
        # ${module.*} name the module of a module's account; for any other
        # principal they match nothing.
        variables = modules.variables(record.name if record is not None else None)
        # The statements of one attachment share their chain's bounds: bound once.
        bound_chains: dict[int, tuple[Bound, ...]] = {}

        def bound_chain(chain: tuple[Bound, ...]) -> tuple[Bound, ...]:
            if not chain:
                return chain
            if id(chain) not in bound_chains:
                bound_chains[id(chain)] = _bind_bounds(chain, variables)
            return bound_chains[id(chain)]

        statements = [
            replace(effective, statement=bound, bounds=bound_chain(effective.bounds))
            for effective in statements
            if (bound := bind_variables(effective.statement, variables)) is not None
        ]
        return Subject(principal.id, status, tuple(statements))

    def _is_bound(self, attachment: Attachment, group: str | None) -> bool:
        """Whether ``attachment`` is a bound: held by a membership group at the
        container it is a membership group of ("Bounds")."""
        if group is None or attachment.scope is None:
            return False
        found = self._find_group(group)
        return found is not None and found.membership_of == attachment.scope

    def _is_bound_at(self, attachment: Attachment) -> bool:
        """Whether a stored attachment is a bound: its principal is a membership
        group of its scope."""
        return attachment.scope is not None and self._membership_group_of(
            attachment.principal_id, attachment.scope
        )

    def _membership_group_of(self, principal_id: str, container: str) -> bool:
        """Whether ``principal_id`` is a membership group of ``container``."""
        found = self._find_group(principal_id)
        return found is not None and found.membership_of == container

    def _membership_bounds(
        self, held: Sequence[tuple[Attachment, str | None]], *, fresh: bool = False
    ) -> dict[str, list[tuple[Bound, ...]]]:
        """For each container, the bounds its membership groups hold there (of
        ``held``): each policy with its chain, nearest first. One a chain that
        cannot be read whole lets nothing through."""
        found: dict[str, list[tuple[Bound, ...]]] = {}
        for attachment, group in held:
            if not self._is_bound(attachment, group):
                continue
            policy = (
                self._load_policy(attachment.policy_id)
                if fresh
                else self._cached_policy(attachment.policy_id)
            )
            if policy is None:
                bounds: tuple[Bound, ...] = (Bound(attachment.policy_id, ()),)
            else:
                chain, whole = self._chain(policy, fresh=fresh)
                bounds = tuple(
                    Bound(
                        bounding.id,
                        tuple(
                            (index, statement)
                            for index, statement in enumerate(
                                bounding.document.statements
                            )
                            if statement.effect == "Allow"
                            # The bound's given statements grant outside the
                            # container: they offer nothing in it.
                            and not (bounding is policy and is_given(statement))
                        )
                        if whole
                        else (),
                    )
                    for bounding in (policy, *chain)
                )
            found.setdefault(str(attachment.scope), []).append(bounds)
        return found

    def _bounded(
        self,
        statements: list[EffectiveStatement],
        policy_id: str,
        bounds: Sequence[tuple[Bound, ...]],
        *,
        fresh: bool = False,
    ) -> list[EffectiveStatement]:
        """The statements a ``${my workspaces}`` policy gives at a container,
        its Allows within the container's ``bounds`` (one copy per bound: any of
        them lets an Allow through). A built-in role is not bounded: generated
        from the catalogs, it holds no module scope and no policy-only type,
        which are what a bound offers. With no bound, as given."""
        if not bounds:
            return statements
        policy = (
            self._load_policy(policy_id) if fresh else self._cached_policy(policy_id)
        )
        if policy is None or policy.managed:
            return statements
        found: list[EffectiveStatement] = []
        for effective in statements:
            if effective.statement.effect != "Allow":
                found.append(effective)
                continue
            found += [
                replace(effective, bounds=(*effective.bounds, *bound))
                for bound in bounds
            ]
        return found

    def _given(
        self,
        memberships: Sequence[tuple[str, str]],
        held: Sequence[tuple[Attachment, str | None]],
        reached_levels: Mapping[str, set[Level]],
        *,
        fresh: bool = False,
    ) -> list[EffectiveStatement]:
        """What the bounds of the principal's containers give it ("Given
        statements"): at each container of ``memberships``, the given statements
        of every bound its active membership groups hold there, whichever of
        them the principal is in. Each action counts only within the levels the
        principal holds at the container (``_levels_at``), written out, an
        unknown one dropped. Not bounded by the bound's chain, and marked
        ``given``: held by nobody to give again."""
        found: list[EffectiveStatement] = []
        seen: set[str] = set()
        for membership_group, container in memberships:
            if container in seen:
                continue
            seen.add(container)
            groups = self.store.membership_groups(container)
            self._look_up(groups)
            groups = [group_id for group_id in groups if self._active(group_id)]
            bounds = [
                attachment
                for attachment in (self.store.attachments_for(groups) if groups else [])
                if attachment.scope == container
            ]
            if not bounds:
                continue
            levels = self._levels_at(container, held, reached_levels.get(container))
            if not levels:
                continue
            for attachment in bounds:
                policy = (
                    self._load_policy(attachment.policy_id)
                    if fresh
                    else self._cached_policy(attachment.policy_id)
                )
                if policy is None:
                    continue
                for index, statement in policy.document.given:
                    actions = self._within_levels(statement.actions, levels)
                    if not actions:
                        continue
                    found.append(
                        EffectiveStatement(
                            statement=replace(statement, actions=actions),
                            policy_id=policy.id,
                            statement_index=index,
                            attachment_id=attachment.id,
                            scope=container,
                            via_group=attachment.principal_id,
                            membership_group=membership_group,
                            given=True,
                        )
                    )
        return found

    def _levels_at(
        self,
        container: str,
        held: Sequence[tuple[Attachment, str | None]],
        reached: Iterable[Level] | None,
    ) -> set[Level]:
        """The levels of the built-in roles the principal holds at ``container``:
        ``reached`` through ``${my workspaces}``, and those of ``held`` attached
        at it or below a container it is within (a bound's grant nothing). The
        platform admin, unscoped, holds every level."""
        levels: set[Level] = set(reached or ())
        for attachment, group in held:
            policy_id, scope = attachment.policy_id, attachment.scope
            if policy_id == roles.PLATFORM_ADMIN and scope is None:
                return set(LEVELS)
            if policy_id not in roles.ROLE_LEVELS or scope is None:
                continue
            at = scope == container or (
                is_below(scope) and within(container, container_of_scope(scope))
            )
            if at and not self._is_bound(attachment, group):
                levels |= roles.ROLE_LEVELS[policy_id]
        return levels

    def _within_levels(
        self, patterns: Iterable[str], levels: set[Level]
    ) -> tuple[str, ...]:
        """The registered actions ``patterns`` name whose level is one of
        ``levels``, written out."""
        kept: dict[str, None] = {}
        for pattern in patterns:
            for action in self._registry.matching(pattern):
                service, _, name = action.partition(":")
                catalog = self._registry.get(service)
                spec = catalog.action(name) if catalog is not None else None
                if spec is not None and spec.level in levels:
                    kept[action] = None
        return tuple(kept)

    def _memberships(
        self, principal: CallPrincipal, record: PrincipalRecord | None
    ) -> list[tuple[str, str]]:
        """``(membership group, container)`` of each active membership group of
        the principal, static (``IAMStore.memberships_of``) or carried in the
        token's ``grp``: read for the principal alone, never by scanning groups."""
        found: dict[str, str] = {}
        if record is not None:
            for membership in self.store.memberships_of(record.id):
                found[membership.group_id] = membership.container
        self._look_up([*found, *principal.groups])
        for group_id in sorted(principal.groups):
            if group_id in found:
                continue
            group = self._find_group(group_id)
            if group is not None and group.membership_of:
                found[group_id] = group.membership_of
        return sorted(
            (group_id, container)
            for group_id, container in found.items()
            if self._active(group_id)
        )

    def _membership_reach(
        self,
        policy_id: str,
        holder_group: str | None,
        memberships: Sequence[tuple[str, str]],
        *,
        fresh: bool = False,
    ) -> list[tuple[str, str]]:
        """Where a policy attached at ``${my workspaces}`` applies: each
        ``(container, membership group)`` of ``memberships`` within the owner of
        the policy and of the group holding it (``holder_group``; None: the
        principal itself, the platform's), each container once; a built-in role
        never at a container whose type is marked ``no_membership_roles``."""
        policy = (
            self._load_policy(policy_id) if fresh else self._cached_policy(policy_id)
        )
        if policy is None:
            return []
        holder_owner = PLATFORM_SCOPE
        if holder_group is not None:
            group = self._find_group(holder_group)
            holder_owner = group.owner_scope if group is not None else UNRESOLVED
        is_role = policy_id in roles.ROLES
        reached: dict[str, str] = {}
        for membership_group, container in memberships:
            if container in reached:
                continue
            if is_role and not self._membership_roles_at(container):
                continue
            if within_owner(policy.owner_scope, container) and within_owner(
                holder_owner, container
            ):
                reached[container] = membership_group
        return sorted(reached.items())

    def _membership_companion(
        self,
        reached: Sequence[tuple[str, str | None, str]],
        held: set[str],
        *,
        fresh: bool = False,
    ) -> list[EffectiveStatement]:
        """The platform companion the roles reached through ``${my workspaces}``
        bring (``reached``: role, holding group, membership group), as an
        attachment of them at the container would: ``builtin.platform.member``
        for a member, admin or owner role, ``.viewer`` for viewer roles alone.
        Held while the membership lasts, never stored; none when the principal
        holds it (or the member one) already."""
        member = [r for r in reached if r[0] in roles.PLATFORM_MEMBER_ROLES]
        viewer = [r for r in reached if r[0] == roles.VIEWER]
        if member:
            companion, (_, group, membership_group) = roles.PLATFORM_MEMBER, member[0]
            if companion in held:
                return []
        elif viewer:
            companion, (_, group, membership_group) = roles.PLATFORM_VIEWER, viewer[0]
            if held & {roles.PLATFORM_VIEWER, roles.PLATFORM_MEMBER}:
                return []
        else:
            return []
        return [
            replace(effective, membership_group=membership_group)
            for effective in self._statements_of(companion, None, group, fresh=fresh)
        ]

    def _statements_of(
        self,
        policy_id: str,
        attachment: Attachment | None,
        group: str | None,
        *,
        fresh: bool = False,
    ) -> list[EffectiveStatement]:
        """What a policy attached at ``attachment`` gives: its statements and,
        for a sub-policy, the Denies of its chain, its Allows bounded by the
        chain's ("Sub-policies"). A chain that cannot be read whole leaves its
        Allows out."""
        policy = (
            self._load_policy(policy_id) if fresh else self._cached_policy(policy_id)
        )
        if policy is None:
            return []
        chain, whole = self._chain(policy, fresh=fresh)
        bounds = tuple(
            Bound(
                parent.id,
                tuple(
                    (index, statement)
                    for index, statement in enumerate(parent.document.statements)
                    if statement.effect == "Allow"
                ),
            )
            for parent in chain
        )
        scope = attachment.scope if attachment else None

        def reached(
            owner: Policy, index: int, statement: Statement, through: tuple[str, ...]
        ) -> EffectiveStatement:
            return EffectiveStatement(
                statement=statement,
                policy_id=owner.id,
                statement_index=index,
                attachment_id=attachment.id if attachment else None,
                scope=scope,
                via_group=group,
                bounds=bounds if statement.effect == "Allow" else (),
                through=through,
            )

        effective: list[EffectiveStatement] = []
        for index, statement in enumerate(policy.document.statements):
            # A scoped attachment grants within its scope only, whatever the
            # policy says now (attach_policy refuses the rest up front).
            granted = within_scope(statement) if scope is not None else statement
            if granted is None or (granted.effect == "Allow" and not whole):
                continue
            effective.append(reached(policy, index, granted, ()))
        through: tuple[str, ...] = (policy.id,)
        for parent in chain:
            for index, statement in enumerate(parent.document.statements):
                if statement.effect == "Deny":
                    effective.append(reached(parent, index, statement, through))
            through += (parent.id,)
        return effective

    def _chain(
        self, policy: Policy, *, fresh: bool = False
    ) -> tuple[list[Policy], bool]:
        """The parents of ``policy``, nearest first, and whether that is its
        whole chain: False when a parent is missing, the chain loops or it is
        deeper than ``MAX_DEPTH`` (what concurrent writes may leave)."""
        chain: list[Policy] = []
        seen = {policy.id}
        parent_id = policy.parent_id
        while parent_id is not None:
            if parent_id in seen or len(chain) + 1 >= MAX_DEPTH:
                return chain, False
            parent = (
                self._load_policy(parent_id)
                if fresh
                else self._cached_policy(parent_id)
            )
            if parent is None:
                return chain, False
            chain.append(parent)
            seen.add(parent.id)
            parent_id = parent.parent_id
        return chain, True

    def _cached_policy(self, policy_id: str) -> Policy | None:
        self._check_revision()
        return self._policies.get(policy_id, lambda: self._load_policy(policy_id))

    def _load_policy(self, policy_id: str) -> Policy | None:
        try:
            return self.store.get_policy(policy_id)
        except IAMNotFoundError:
            return None

    # Records through the caches (#1833): what the read operations answer with,
    # after the revision check, like a subject. The records are frozen and the
    # lists copies, so no caller changes what another reads. A write reads the
    # store itself (``_get_principal``, ``_find_group``, ``_find_policy``): it
    # decides on the record as it is, never on one another process changed.

    def _cached_principal(self, principal_id: str) -> PrincipalRecord | None:
        """The principal, None when the store has none."""
        self._check_revision()
        return self._principals.get(
            principal_id, lambda: self._load_principal(principal_id)
        )

    def _load_principal(self, principal_id: str) -> PrincipalRecord | None:
        try:
            return self.store.get_principal(principal_id)
        except IAMNotFoundError:
            return None

    def _cached_principals(
        self, principal_ids: Sequence[str]
    ) -> dict[str, PrincipalRecord]:
        """The principals found among ``principal_ids``, in their order; those not
        cached in one store read."""
        self._check_revision()
        found = self._principals.get_many(principal_ids, self.store.get_principals)
        return {one: record for one, record in found.items() if record is not None}

    def _cached_attachments(
        self, principal_id: str | None, policy_id: str | None
    ) -> list[Attachment]:
        """``store.list_attachments``; every attachment (neither given) is not kept."""
        if principal_id is None and policy_id is None:
            return self.store.list_attachments()
        self._check_revision()
        return list(
            self._attachments.get(
                (principal_id, policy_id),
                lambda: tuple(
                    self.store.list_attachments(
                        principal_id=principal_id, policy_id=policy_id
                    )
                ),
            )
        )

    def _cached_attachments_for(self, principal_ids: Sequence[str]) -> list[Attachment]:
        """``store.attachments_for``: each principal's attachments, kept as its
        ``list_attachments(principal_id=...)``; those not cached in one store read."""
        self._check_revision()

        def load(keys: list[tuple[str, None]]) -> dict[tuple[str, None], Any]:
            held: dict[str, list[Attachment]] = {one: [] for one, _ in keys}
            for attachment in self.store.attachments_for(list(held)):
                held.setdefault(attachment.principal_id, []).append(attachment)
            return {(one, None): tuple(held[one]) for one, _ in keys}

        found = self._attachments.get_many([(one, None) for one in principal_ids], load)
        return sorted((a for held in found.values() for a in held), key=lambda a: a.id)

    # Who is in which group through the caches (#1850), as the records above: after
    # the revision check, dropped by ``invalidate``, at most ``cache_ttl_seconds``.
    # Kept as tuples, so no caller changes what another reads. A write reads the
    # store itself (``store.list_group_members``, ``store.memberships_of``...).

    def _cached_group_members(self, group_id: str) -> _MemberDates:
        """The members of ``group_id`` with when each joined, by member id."""
        self._check_revision()
        return self._group_members.get(
            group_id, lambda: _member_dates(self.store.group_member_dates(group_id))
        )

    def _cached_groups_members(
        self, group_ids: Sequence[str]
    ) -> dict[str, _MemberDates]:
        """``_cached_group_members`` of each group; those not cached in one store read."""
        self._check_revision()

        def load(keys: list[str]) -> dict[str, _MemberDates]:
            found = self.store.group_member_dates_of(keys)
            return {one: _member_dates(found.get(one) or {}) for one in keys}

        return self._group_members.get_many(group_ids, load)

    def _cached_groups_of(self, member_id: str) -> tuple[str, ...]:
        """The static groups ``member_id`` belongs to, sorted."""
        self._check_revision()
        return self._member_groups.get(
            member_id, lambda: tuple(self.store.groups_of(member_id))
        )

    def _cached_groups_of_members(
        self, member_ids: Sequence[str]
    ) -> dict[str, tuple[str, ...]]:
        """``_cached_groups_of`` each member; those not cached in one store read."""
        self._check_revision()

        def load(keys: list[str]) -> dict[str, tuple[str, ...]]:
            found = self.store.groups_of_members(keys)
            return {one: tuple(found.get(one) or ()) for one in keys}

        return self._member_groups.get_many(member_ids, load)

    def _cached_membership_groups(self, container: str) -> tuple[str, ...]:
        """The ids of the membership groups of ``container`` (any status), sorted."""
        self._check_revision()
        return self._container_groups.get(
            container, lambda: tuple(self.store.membership_groups(container))
        )

    def _cached_groups(self, group_ids: Sequence[str]) -> list[PrincipalRecord]:
        """The groups among ``group_ids`` that are not deleted, in their order, from
        the cached records."""
        records = self._cached_principals(group_ids)
        return [
            record
            for one in group_ids
            if (record := records.get(one)) is not None
            and record.kind == "group"
            and record.status != "deleted"
        ]

    def _active(self, principal_id: str) -> bool:
        record = self._looked_up(principal_id)
        return record is not None and record.active

    def _is_group(self, principal_id: str) -> bool:
        record = self._looked_up(principal_id)
        return record is not None and record.kind == "group"

    def _looked_up(self, principal_id: str) -> PrincipalRecord | None:
        """The principal in the store, None when it has none. One compute of a
        subject asks about its groups many times: each is read once for it."""
        looked = _LOOKED_UP.get()
        if looked is None:
            return self._load_principal(principal_id)
        if principal_id not in looked:
            looked[principal_id] = self._load_principal(principal_id)
        return looked[principal_id]

    def _look_up(self, principal_ids: Iterable[str]) -> None:
        """Reads those of ``principal_ids`` that the compute has not read yet, in
        one store read. Outside a compute, nothing."""
        looked = _LOOKED_UP.get()
        if looked is None:
            return
        missing = [p for p in dict.fromkeys(principal_ids) if p not in looked]
        if missing:
            found = self.store.get_principals(missing)
            looked.update({p: found.get(p) for p in missing})

    def active_groups(self, group_ids: Iterable[str]) -> tuple[str, ...]:
        """The ids among ``group_ids`` that are active groups, sorted, once each."""
        found = set()
        for group_id in group_ids:
            try:
                record = self.store.get_principal(group_id)
            except IAMNotFoundError:
                continue
            if record.kind == "group" and record.active:
                found.add(record.id)
        return tuple(sorted(found))

    def _resolve(self, principal: CallPrincipal) -> PrincipalRecord | None:
        """The stored principal a call names, if IAM has one."""
        record: PrincipalRecord | None
        if _PRINCIPAL_ID.match(principal.id):
            try:
                record = self.store.get_principal(principal.id)
            except IAMNotFoundError:
                return None
        elif principal.kind == "service_account":
            record = self.store.find_service_account(principal.name or principal.id)
        elif principal.kind == "user":
            record = self.store.find_user(LEGACY_NEXUS_ISSUER, principal.id)
        else:
            return None
        if record is None or record.kind != principal.kind:
            return None
        return record

    # =========================================================================
    # Placements
    # =========================================================================

    def placement_of(self, service: str, canonical_id: str) -> Placement | None:
        """The placement covering a resource: the exact key, else the longest
        matching prefix, else None (the platform)."""
        exact, prefixes = self._placement_index().get(service, ({}, []))
        found = exact.get(canonical_id)
        if found is not None:
            return found
        # Longest prefix first: the first match is the most specific.
        for placement in prefixes:
            if canonical_id.startswith(placement.id_key[:-1]):
                return placement
        return None

    def _all_placements(self) -> list[Placement]:
        return self._placements.get("all", self.store.list_placements)

    def _placement_index(
        self,
    ) -> dict[str, tuple[dict[str, Placement], list[Placement]]]:
        """Per service: exact keys, and prefixes longest first. Cached with the
        placements, so naming each item of a list costs no scan."""

        def build() -> dict[str, tuple[dict[str, Placement], list[Placement]]]:
            index: dict[str, tuple[dict[str, Placement], list[Placement]]] = {}
            for placement in self._all_placements():
                exact, prefixes = index.setdefault(placement.service, ({}, []))
                if placement.id_key.endswith("*"):
                    prefixes.append(placement)
                else:
                    exact[placement.id_key] = placement
            for _, prefixes in index.values():
                prefixes.sort(key=lambda p: len(p.id_key), reverse=True)
            return index

        return self._placements.get("index", build)

    def put_placement(
        self, service: str, id_key: str, container: str = PLATFORM_SCOPE
    ) -> Placement:
        placement = Placement(service, id_key, container)
        _check_placement(placement)
        self.require("iam:PutPlacement", placement_resource(service, id_key))
        self.store.put_placement(placement)
        self._changed()
        return placement

    def claim_placement(
        self, service: str, id_key: str, container: str = PLATFORM_SCOPE
    ) -> Placement:
        """Place ``id_key`` in ``container`` unless it is placed already, in one
        store write; the placement that holds it afterwards."""
        placement = Placement(service, id_key, container)
        _check_placement(placement)
        self.require("iam:PutPlacement", placement_resource(service, id_key))
        held = self.store.claim_placement(placement)
        if held == placement:
            self._changed()
        return held

    def delete_placement(self, service: str, id_key: str) -> bool:
        self.require("iam:DeletePlacement", placement_resource(service, id_key))
        deleted = self.store.delete_placement(service, id_key)
        if deleted:
            self._changed()
        return deleted

    def list_placements(self, service: str | None = None) -> list[Placement]:
        placements = self.store.list_placements(service)
        allowed = set(
            self.filter(
                "iam:ListPlacements",
                (placement_resource(p.service, p.id_key) for p in placements),
            ).allowed
        )
        return [
            p for p in placements if placement_resource(p.service, p.id_key) in allowed
        ]

    # =========================================================================
    # Containers: what any module declares and registers (AGENTS.md, "Containers").
    # =========================================================================

    def _container_type(self, service: str, type_name: str) -> ActionCatalog:
        catalog = self._registry.get(service)
        declared = catalog.resource_type(type_name) if catalog is not None else None
        if catalog is None or declared is None or not declared.container:
            raise ValueError(
                f"{service}:{type_name} is not a registered container type"
            )
        return catalog

    def register_container(
        self, service: str, type: str, id: str, *, parent: str = PLATFORM_SCOPE
    ) -> ContainerRecord:
        """Register a container in ``parent``: a create on its name as placed,
        which needs the type's create action there. Again under the same parent
        changes nothing; under another, ``IAMConflictError``."""
        catalog = self._container_type(service, type)
        record = ContainerRecord(service, type, id, parent)
        name = record.name  # validates the id and the parent's name
        create = catalog.container_action(type, "creates")
        assert create is not None  # a container type declares one (catalog.py)
        self.require(catalog.qualified(create.name), name)
        if parent != PLATFORM_SCOPE and self._known_container(parent) != parent:
            raise IAMNotFoundError(f"No container {parent}")
        declared = catalog.resource_type(type)
        if declared is not None and declared.parents:
            steps = parse_container(parent)
            where = f"{steps[-1].service}:{steps[-1].type}" if steps else "-"
            if where not in declared.parents:
                raise ValueError(
                    f"A {service}:{type} sits in {', '.join(declared.parents)}, "
                    f"not in {parent}"
                )
        existing = self.store.get_container(service, type, id)
        if existing is not None:
            if existing.parent != parent:
                raise IAMConflictError(
                    f"{service}:{type}/{id} is registered in {existing.parent}"
                )
            return existing
        self.store.put_container(record)
        self._changed()
        return record

    def delete_container(self, service: str, type: str, id: str) -> bool:
        """Forget a deleted container and every container below it: what they own
        (``_drop_owned``), every attachment and invitation left at them (below them
        included), and their placements. A user left with no attachment within the
        top container leaves the groups owned there."""
        catalog = self._container_type(service, type)
        delete = catalog.container_action(type, "deletes")
        if delete is None:
            raise ValueError(f"{service}:{type} declares no action that deletes one")
        found = self.store.get_container(service, type, id)
        name = found.name if found is not None else container_name(service, type, id)
        self.require(catalog.qualified(delete.name), name)
        if found is None:
            return False
        doomed = [c for c in self.store.list_containers() if within(c.name, name)]
        names = {c.name for c in doomed}
        changed = self._drop_owned(names)
        for doomed_name in sorted(names):
            # A membership group of a container that is gone makes no member.
            for group_id in self.store.membership_groups(doomed_name):
                group = self._find_group(group_id)
                if group is not None:
                    self.store.update_principal(replace(group, membership_of=None))
                    changed = True
        detached = self._detach_at(names)
        for grant in self.store.list_pending_grants():
            if grant.scope is not None and container_of_scope(grant.scope) in names:
                changed = self.store.remove_pending_grant(grant.id) or changed
        self.store.delete_containers(doomed)
        top = top_container(name)
        for principal_id in detached:
            self._leave_groups_of(principal_id, top)
        self._changed()
        return True

    def move_container(self, name: str, parent: str) -> ContainerMove:
        """Put the registered container ``name`` in ``parent`` (the platform or a
        registered container), in one store transaction: every name at or below
        its path is written at its new one (``IAMStore.move_container``: the
        containers below it, the policies and groups it owns or that are owned
        below it, their documents, ``membership_of`` markers, attachments, pending
        grants, placements, keys' narrowing and manifests). The statements of
        policies owned elsewhere are left as they are: their owner decides. In
        process only.

        Needs the type's delete action on ``name`` and its create action on the
        new name: the container leaves one place and is created in the other.
        Again into the parent it is in changes nothing. Refused, nothing changed:
        ``IAMNotFoundError`` for an unknown container (under that path) or
        parent; ``ValueError`` when ``parent`` is the container or below it, or
        a parent its type does not sit in (``ResourceType.parents``);
        ``IAMConflictError`` when the destination is taken or it moved
        meanwhile."""
        steps = parse_container(name)
        last = steps[-1]
        catalog = self._container_type(last.service, last.type)
        delete = catalog.container_action(last.type, "deletes")
        create = catalog.container_action(last.type, "creates")
        if delete is None or create is None:
            raise ValueError(
                f"{last.service}:{last.type} declares no action that deletes one"
            )
        self.require(catalog.qualified(delete.name), name)
        found = self.store.get_container(last.service, last.type, last.value)
        if found is None or found.name != name:
            raise IAMNotFoundError(f"No container {name}")
        before, after = container_move(found, parent)  # ValueError: a cycle
        self.require(catalog.qualified(create.name), after)
        if parent == found.parent:
            return ContainerMove(before, before, dict.fromkeys(MOVE_COUNTS, 0))
        if self._known_container(parent) != parent:
            raise IAMNotFoundError(f"No container {parent}")
        declared = catalog.resource_type(last.type)
        if declared is not None and declared.parents:
            at = parse_container(parent)
            where = f"{at[-1].service}:{at[-1].type}" if at else "-"
            if where not in declared.parents:
                raise ValueError(
                    f"A {last.service}:{last.type} sits in "
                    f"{', '.join(declared.parents)}, not in {parent}"
                )
        counts = self.store.move_container(found, parent)
        self._changed()
        logger.info(f"IAM moved the container {before} to {after}: {counts}")
        return ContainerMove(before, after, counts)

    def _detach_at(self, containers: set[str]) -> set[str]:
        """Detach every attachment at one of ``containers`` (below it too); the
        principals that held one."""
        held: set[str] = set()
        for attachment in self.store.list_attachments():
            scope = attachment.scope
            if scope is None or container_of_scope(scope) not in containers:
                continue
            if self.store.detach(attachment.policy_id, attachment.principal_id, scope):
                held.add(attachment.principal_id)
                if attachment.policy_id in roles.ROLES:
                    self._sync_role_companions(attachment.principal_id)
        return held

    def container(self, service: str, type: str, id: str) -> str | None:
        return self._container_index().get((service, type, id))

    def read_container(self, service: str, type: str, id: str) -> str | None:
        """A container's name for a caller allowed some action of its type on it
        (its catalog's), as ``get_container`` answers over NATS; None otherwise,
        as for an unknown one, so nobody else learns that it exists or where."""
        name = self.container(service, type, id)
        if name is None:
            return None
        actions = self._registry.actions_on(service, type)
        return name if any(self.authorize(a, name).allowed for a in actions) else None

    def _container_index(self) -> dict[tuple[str, str, str], str]:
        def build() -> dict[tuple[str, str, str], str]:
            return {
                (c.service, c.type, c.id): c.name for c in self.store.list_containers()
            }

        return self._placements.get("containers", build)

    def _known_container(self, name: str) -> str:
        """``name`` when it is a registered container under that path, the
        platform for the platform, else ``names.UNRESOLVED``."""
        if name == PLATFORM_SCOPE:
            return name
        try:
            steps = parse_container(name)
        except ValueError:
            return UNRESOLVED
        last = steps[-1]
        return (
            name
            if self.container(last.service, last.type, last.value) == name
            else UNRESOLVED
        )

    def list_containers(self) -> list[ContainerRecord]:
        """Every registered container, unchecked (in process: what the services
        that own a resource read). A caller's listing is ``list_resources``."""
        return self.store.list_containers()

    # =========================================================================
    # Listing (AGENTS.md, "Publishers and listing")
    # =========================================================================

    def register_lister(
        self, service: str, type: str, lister: listing.ResourceLister
    ) -> None:
        """List ``service:type`` with ``lister`` (in process only). The catalog
        must be registered and declare the type; a later one replaces it."""
        if not isinstance(lister, listing.ResourceLister):
            raise TypeError("A lister is a ResourceLister")
        if self._registry.resource_type(service, type) is None:
            raise IAMNotFoundError(f"No registered catalog declares {service}:{type}")
        self._listers[(service, type)] = lister

    def has_lister(self, service: str, type: str) -> bool:
        """Whether ``service:type`` is listed, not offered as wildcards only: a
        lister in process, a container or singleton type IAM lists itself, or a
        type of a module's catalog that a ready instance of that module names
        in discovery. What ``list_resources`` would ask, so the two agree."""
        declared = self._registry.resource_type(service, type)
        if declared is None:
            return False
        if (service, type) in self._listers or declared.container:
            return True
        if declared.id == "singleton":
            return True
        catalog = self._registry.get(service)
        if catalog is None or not catalog.module or self.remote_listers is None:
            return False
        try:
            return self.remote_listers.lists(catalog.module, service, type)
        except Exception as exc:  # noqa: BLE001 - unsure: offered as wildcards
            logger.warning(
                f"Listing {service}:{type}: cannot ask module {catalog.module}: {exc}"
            )
            return False

    def list_resources(
        self,
        service: str,
        type: str,
        *,
        scope: str = PLATFORM_SCOPE,
        text: str = "",
        cursor: str | None = None,
        limit: int | None = None,
        module: str = "",
    ) -> listing.ResourcePage:
        catalog = self._registry.get(service)
        declared = catalog.resource_type(type) if catalog is not None else None
        if catalog is None or declared is None:
            raise IAMNotFoundError(f"No registered catalog declares {service}:{type}")
        container = listing.listing_scope(scope)
        if len(text) > listing.MAX_TEXT:
            raise ValueError(f"A search text is at most {listing.MAX_TEXT} characters")
        # A sealed cursor is this caller's, for this listing only.
        binding = [
            *self._cursor_holder(),
            service,
            type,
            container,
            text,
            module,
        ]
        query = listing.ListingQuery(
            service=service,
            type=type,
            container=container,
            text=text,
            after=self._open_cursor(binding, cursor or ""),
            module=module,
        )
        actions = self._registry.listing_actions(service, type)

        def allowed(names: Sequence[str]) -> set[str]:
            found: set[str] = set()
            left = list(names)
            for action in actions:
                if not left:
                    break
                found.update(self.filter(action, left).allowed)
                left = [name for name in left if name not in found]
            return found

        def of_module(item: listing.ListedResource) -> bool:
            """The ``module`` catalog asked for one module: its items only."""
            if not module or service != module_scopes.SERVICE:
                return True
            segments = parse_resource_name(item.name).segments
            return bool(segments) and segments[0] == module

        keep: Callable[[listing.ListedResource], bool] = of_module
        lister = self._lister_of(catalog, declared)
        if declared.container:
            lister, keep = self._container_listing(service, type, lister, keep)
        if lister is None:
            return listing.ResourcePage(listed=False)
        return listing.run_listing(
            lister,
            query,
            limit=listing.clamp_limit(limit),
            allowed=allowed,
            keep=keep,
            seal=lambda after: self._seal_cursor(binding, after),
        )

    # A listing's cursor past a name the caller was not returned: opaque,
    # encrypted with a key of this deployment's, for one caller and listing.
    def _cursor_holder(self) -> list[str]:
        ctx = current_call_context()
        return [ctx.principal.id, ctx.user.id if ctx.user is not None else ""]

    def _cursor_cipher(self) -> Any:
        import base64
        import hashlib
        import hmac

        from cryptography.fernet import Fernet

        key = hmac.new(
            self._trigger_seal_key(), b"listing-cursor", hashlib.sha256
        ).digest()
        return Fernet(base64.urlsafe_b64encode(key))

    def _seal_cursor(self, binding: Sequence[str], after: str) -> str:
        import json

        token = self._cursor_cipher().encrypt(
            json.dumps([_cursor_binding(binding), after]).encode()
        )
        return listing.SEALED_CURSOR + token.decode()

    def _open_cursor(self, binding: Sequence[str], cursor: str) -> str:
        """The position a cursor stands for: a sealed one opened (only by the
        caller and listing it was made for, within ``SEALED_CURSOR_TTL``), a name
        as it is."""
        if not cursor.startswith(listing.SEALED_CURSOR):
            return cursor
        import json

        from cryptography.fernet import InvalidToken

        try:
            values = json.loads(
                self._cursor_cipher().decrypt(
                    cursor[len(listing.SEALED_CURSOR) :].encode(),
                    ttl=listing.SEALED_CURSOR_TTL,
                )
            )
        except (InvalidToken, ValueError):
            raise ValueError("Invalid listing cursor") from None
        if (
            not isinstance(values, list)
            or len(values) != 2
            or values[0] != _cursor_binding(binding)
            or not isinstance(values[1], str)
        ):
            raise ValueError("Invalid listing cursor")
        return values[1]

    def _lister_of(
        self, catalog: ActionCatalog, declared: ResourceType
    ) -> listing.ResourceLister | None:
        found = self._listers.get((catalog.service, declared.name))
        if found is not None:
            return found
        if declared.id == "singleton":
            return listing.FunctionLister(
                lambda query: self._singleton(catalog.service, declared, query)
            )
        if (
            catalog.module
            and self.remote_listers is not None
            and not declared.container
        ):
            try:
                return self.remote_listers.lister(
                    catalog.module, catalog.service, declared.name
                )
            except Exception as exc:  # noqa: BLE001 - offered as wildcards instead
                logger.warning(
                    f"Listing {catalog.service}:{declared.name}: "
                    f"module {catalog.module} cannot be asked: {exc}"
                )
        return None

    @staticmethod
    def _singleton(
        service: str, declared: ResourceType, query: listing.ListingQuery
    ) -> list[listing.ListedResource]:
        """The one resource of a singleton type at the container asked: a placed
        one there (none at the platform), a platform one at the platform."""
        platform = declared.placement == "platform"
        if platform != (query.container == PLATFORM_SCOPE):
            return []
        name = resource_name(
            service, declared.name, (), kind="singleton", container=query.container
        )
        return [listing.ListedResource(name=name, id="-", label=declared.name)]

    def _container_listing(
        self,
        service: str,
        type: str,
        lister: listing.ResourceLister | None,
        keep: Callable[[listing.ListedResource], bool],
    ) -> tuple[listing.ResourceLister, Callable[[listing.ListedResource], bool]]:
        """A container type: the registry's, labelled by ``lister`` when it has
        one (an item the registry does not hold under that name is dropped);
        the registry alone when it fails."""

        def registry(query: listing.ListingQuery) -> list[listing.ListedResource]:
            return [
                listing.ListedResource(name=c.name, id=c.id)
                for c in self.store.list_containers()
                if c.service == service and c.type == type
            ]

        from_registry = listing.FunctionLister(registry)
        if lister is None:
            return from_registry, keep

        def registered(item: listing.ListedResource) -> bool:
            try:
                parsed = parse_container(item.name)
            except ValueError:
                return False
            last = parsed[-1]
            return (
                (last.service, last.type) == (service, type)
                and self.container(service, type, last.value) == item.name
                and keep(item)
            )

        return _Fallback(lister, from_registry), registered

    # =========================================================================
    # The names before container paths: rewritten once by the module that
    # defined them (AGENTS.md, "Migrating an existing install").
    # =========================================================================

    def rewrite_names(self, rewriter: NameRewriter) -> dict[str, int]:
        """Rewrite every stored name with ``rewriter`` in one store transaction;
        in process only. Needs ``iam:RewriteNames``."""
        self.require("iam:RewriteNames", container_resource("iam", "container", "-"))
        counts = self.store.rewrite_names(rewriter)
        self._changed()
        # What the roles bring, now that their scopes are containers.
        holders = {
            a.principal_id
            for a in self.store.list_attachments()
            if a.policy_id in roles.ROLES
        }
        for principal_id in sorted(holders):
            self._sync_role_companions(principal_id)
        self._changed()
        return counts

    # =========================================================================
    # Catalogs
    # =========================================================================

    def register_catalog(self, catalog: ActionCatalog | Mapping[str, Any]) -> bool:
        """Register a service's catalog; the highest version wins.

        Refuses a version that drops an action a policy still names explicitly.
        The built-in roles are regenerated when the catalog changes.
        """
        if not isinstance(catalog, ActionCatalog):
            catalog = ActionCatalog.from_dict(catalog)
        self.require("iam:RegisterCatalog", catalog_resource(catalog.service))
        return self._register_catalog(catalog)

    def _register_catalog(self, catalog: ActionCatalog) -> bool:
        current = self._registry.get(catalog.service)
        if catalog.module:
            # A module's own catalog: checked again whoever registers it.
            module_scopes.module_catalog(catalog, catalog.module)
        if current is not None and current.module != catalog.module:
            raise IAMConflictError(
                f"Catalog {catalog.service} is "
                + (f"module {current.module!r}'s" if current.module else "reserved")
                + (f", not module {catalog.module!r}'s" if catalog.module else "")
            )
        if current is not None and current.version > catalog.version:
            return False
        if (
            current is not None
            and current.version == catalog.version
            and current.format > catalog.format
        ):
            # The same version from an older writer (no format: its flags
            # unknown) never replaces the one whose flags are read.
            return False
        if current is not None:
            dropped = set(removed_actions(current, catalog))
            if dropped:
                still_named = sorted(
                    action
                    for policy in self._all_policies()
                    if not policy.managed
                    for statement in policy.document.statements
                    for action in statement.actions
                    if action in dropped
                )
                if still_named:
                    raise IAMConflictError(
                        f"Catalog {catalog.service} v{catalog.version} drops actions "
                        f"policies still name: {', '.join(sorted(set(still_named)))}"
                    )
        self.store.put_catalog(catalog)
        changed = current != catalog
        self._registry.register(catalog)
        action_log.know(catalog)
        if changed:
            self._refresh_builtin_policies()
        self._changed()
        return True

    def list_catalogs(self) -> list[ActionCatalog]:
        """The registered catalogs. Public metadata: no action needed."""
        return self._registry.all()

    # =========================================================================
    # Principals
    # =========================================================================

    def ensure_user(
        self,
        issuer: str,
        subject: str,
        *,
        provider: str | None = None,
        email: str | None = None,
        email_verified: bool = False,
        display_name: str | None = None,
    ) -> PrincipalRecord:
        """The user for a verified ``(issuer, subject)``, created on first sight.

        The profile fields are informational and refreshed when they change.
        """
        if not issuer or not subject:
            raise ValueError("A user is an issuer and a subject")
        existing = self.store.find_user(issuer, subject)
        principal_id = existing.id if existing is not None else new_id("usr")
        self.require("iam:CreateUser", principal_resource(principal_id))
        profile = {
            "provider": provider,
            "email": email,
            "email_verified": email_verified,
            "display_name": display_name,
        }
        if existing is None:
            try:
                record = self.store.create_principal(
                    PrincipalRecord(
                        id=principal_id,
                        kind="user",
                        issuer=issuer,
                        subject=subject,
                        **profile,  # type: ignore[arg-type]
                    )
                )
            except IAMConflictError:
                # Another first sighting of the same identity created it: the
                # profile update below is authorized on that principal.
                existing = self.store.find_user(issuer, subject)
                if existing is None:
                    raise
                self.require("iam:CreateUser", principal_resource(existing.id))
            else:
                self._changed()
                self._emit_principal_change("create_user", record.id, provider)
                return record
        if all(getattr(existing, k) == v for k, v in profile.items()):
            return existing
        record = self.store.update_principal(replace(existing, **profile))  # type: ignore[arg-type]
        self._changed()
        self._emit_principal_change("update_user", record.id, provider)
        return record

    def _emit_principal_change(
        self, operation: str, principal_id: str, provider: str | None
    ) -> None:
        """A user IAM created, refreshed or linked (``iam:PrincipalChange``): its
        id and the provider's name, never its email."""
        own_events.emit(
            self.events,
            lambda: own_events.principal_change(
                operation,
                principal_id,
                detail=f"provider {provider}" if provider else None,
            ),
        )

    def identity_at(self, principal_id: str, issuer: str) -> str | None:
        record = self._get_principal(principal_id)
        if record.kind != "user":
            return None
        if record.issuer == issuer and record.subject:
            return record.subject
        return next(
            (s for i, s in self.store.linked_identities(principal_id) if i == issuer),
            None,
        )

    def link_user(
        self,
        principal_id: str,
        issuer: str,
        subject: str,
        *,
        provider: str | None = None,
        email: str | None = None,
        email_verified: bool = False,
        display_name: str | None = None,
    ) -> PrincipalRecord:
        """Make ``(issuer, subject)`` one more identity of the user of the
        built-in login ``principal_id``: its roles, groups and keys
        stay, and the user is found by the identity from now on.

        Only a user of the built-in login (issuer ``urn:abi:nexus``) is linked,
        and an identity belongs to one user. A user the identity already made
        (the first sign-in creates one before a relying party can link it) is
        merged into the linked one: its roles and groups move, it is retired,
        and a user holding keys is refused, since the keys name it. The caller
        is the one who checked that the person owns the identity (a verified
        email at a provider that proves it); IAM only needs ``iam:LinkUser``.
        """
        if not issuer or not subject:
            raise ValueError("An identity is an issuer and a subject")
        self.require(
            "iam:LinkUser",
            principal_resource(principal_id),
            not_found=lambda: IAMNotFoundError(f"Principal {principal_id} not found"),
        )
        target = self._get_principal(principal_id)
        if target.kind != "user" or target.issuer != LEGACY_NEXUS_ISSUER:
            raise IAMConflictError(
                f"{principal_id} is not a user of the built-in login: "
                "only those are linked to an identity provider"
            )
        if target.status != "active":
            raise IAMConflictError(f"Principal {principal_id} is {target.status}")
        existing = self.store.find_user(issuer, subject)
        if existing is not None and existing.id != target.id:
            if existing.issuer != issuer or existing.subject != subject:
                # Reached through a link: another user's, which a user keeps.
                raise IAMConflictError("This identity belongs to another user")
            self._merge_user(existing, target)
        self.store.link_identity(issuer, subject, target.id)
        profile = {
            "provider": provider,
            "email": email,
            "email_verified": email_verified,
            "display_name": display_name,
        }
        record = target
        if not all(getattr(target, k) == v for k, v in profile.items()):
            record = self.store.update_principal(replace(target, **profile))  # type: ignore[arg-type]
        self._changed()
        self._emit_principal_change("link_user", record.id, provider)
        return record

    def _merge_user(self, source: PrincipalRecord, target: PrincipalRecord) -> None:
        """Move what ``source`` holds to ``target`` and retire ``source``."""
        if source.kind != "user":
            raise IAMConflictError(f"{source.id} is not a user")
        if source.status != "active":
            # A suspension of the identity is not lifted by linking it.
            raise IAMConflictError(f"Principal {source.id} is {source.status}")
        if self.store.list_keys(source.id):
            raise IAMConflictError(
                f"{source.id} holds keys: revoke or delete them before linking"
            )
        for attachment in self.store.list_attachments(principal_id=source.id):
            if (
                self._find_attachment(attachment.policy_id, target.id, attachment.scope)
                is None
            ):
                self.store.attach(
                    Attachment(
                        new_id("att"),
                        attachment.policy_id,
                        target.id,
                        attachment.scope,
                    )
                )
            self.store.detach(attachment.policy_id, source.id, attachment.scope)
        for group_id in self.store.groups_of(source.id):
            self.store.add_group_member(group_id, target.id)
            self.store.remove_group_member(group_id, source.id)
        self._sync_platform_roles(source.id)
        self._sync_platform_roles(target.id)
        self.store.update_principal(replace(source, status="deleted"))

    def create_service_account(
        self, name: str, *, owner_id: str | None = None
    ) -> PrincipalRecord:
        _check_service_account_name(name)
        if agent_accounts.looks_like_agent_account(name):
            raise ValueError(
                f"{name!r} has the form of an agent's account: only the work service "
                "makes one (create_agent_account)"
            )
        principal_id = new_id("sa")
        self.require("iam:CreateServiceAccount", principal_resource(principal_id))
        record = self.store.create_principal(
            PrincipalRecord(
                id=principal_id, kind="service_account", name=name, owner_id=owner_id
            )
        )
        if modules.parse_account(name) is not None:
            # A module's account always holds its bootstrap.
            self.store.attach(
                Attachment(new_id("att"), roles.MODULE_BOOTSTRAP, record.id)
            )
        elif machines.is_machine_account(name):
            # A machine's account always holds its own keys (key rotation).
            self.store.attach(Attachment(new_id("att"), roles.MACHINE, record.id))
        self._changed()
        return record

    def find_service_account(self, name: str) -> PrincipalRecord:
        """The service account named ``name`` (``iam:GetPrincipal`` on it)."""
        record = self.store.find_service_account(name)
        missing = lambda: IAMNotFoundError(f"Service account {name!r} not found")
        if record is None:
            # Same answer as for an account the caller may not see.
            raise missing()
        self.require(
            "iam:GetPrincipal", principal_resource(record.id), not_found=missing
        )
        return record

    def get_principal(self, principal_id: str) -> PrincipalRecord:
        self.require(
            "iam:GetPrincipal",
            principal_resource(principal_id),
            not_found=lambda: IAMNotFoundError(f"Principal {principal_id} not found"),
        )
        record = self._cached_principal(principal_id)
        if record is None:
            raise IAMNotFoundError(f"Principal {principal_id} not found")
        return record

    def list_principals(
        self,
        kind: PrincipalKind | None = None,
        *,
        limit: int = 100,
        after: str | None = None,
        text: str | None = None,
    ) -> Page:
        return self._filtered_page(
            lambda size, cursor: self.store.list_principals(
                kind, limit=size, after=cursor, text=text or None
            ),
            "iam:ListPrincipals",
            lambda record: principal_resource(record.id),
            limit,
            after,
        )

    def suspend_principal(self, principal_id: str) -> PrincipalRecord:
        return self._set_status(principal_id, "suspended", "iam:SuspendPrincipal")

    def resume_principal(self, principal_id: str) -> PrincipalRecord:
        return self._set_status(principal_id, "active", "iam:ResumePrincipal")

    def delete_principal(self, principal_id: str) -> PrincipalRecord:
        """Mark a user or service account deleted: its id stays, for audit; its
        attachments and memberships go."""
        record = self._set_status(principal_id, "deleted", "iam:DeletePrincipal")
        self._unlink(record)
        return record

    def _set_status(
        self, principal_id: str, status: str, action: str
    ) -> PrincipalRecord:
        self.require(
            action,
            principal_resource(principal_id),
            not_found=lambda: IAMNotFoundError(f"Principal {principal_id} not found"),
        )
        record = self._get_principal(principal_id)
        if record.kind == "group":
            raise ValueError(f"{principal_id} is a group: use the group operations")
        if record.kind == "service_account" and record.name in roles.SERVICE_ACCOUNTS:
            raise IAMConflictError(
                f"The built-in service account {record.name!r} stays active"
            )
        _refuse_agent_account(record)
        if record.status == "deleted":
            raise IAMConflictError(f"Principal {principal_id} is deleted")
        if record.status == status:
            return record
        updated = self.store.update_principal(replace(record, status=status))  # type: ignore[arg-type]
        self._changed()
        return updated

    def _unlink(self, record: PrincipalRecord) -> None:
        for attachment in self.store.list_attachments(principal_id=record.id):
            self.store.detach(attachment.policy_id, record.id, attachment.scope)
        for group_id in self.store.groups_of(record.id):
            self.store.remove_group_member(group_id, record.id)
        if record.kind == "group":
            for member_id in self.store.list_group_members(record.id):
                self.store.remove_group_member(record.id, member_id)
            for mapping in self.store.list_idp_group_mappings(record.id):
                self.store.unmap_idp_group(mapping)
        self._changed()

    # =========================================================================
    # The accounts of the work service's agents (``agent_accounts.py``)
    # =========================================================================

    def create_agent_account(
        self, name: str, *, reach: Sequence[str]
    ) -> PrincipalRecord:
        """The account of a coordinator, a thread's agent or a Master (``name``, of a
        form of ``agent_accounts``), owned by the person its name names, holding its
        one managed policy on ``reach`` (container names in its organisation). An
        account that exists suspended is made active again, its policy rewritten on
        ``reach`` (a switch-on after a switch-off); an active one gets ``reach``.

        Decided as ``iam:CreateAgentAccount`` on the account's sealed name: the work
        service's account alone, for no user. Refused (``IAMConflictError``) for a
        deleted account (a name is never made again) and for a person who is
        suspended or deleted; a reach outside the organisation, or a container IAM
        does not know, is a ``ValueError``. A service account that holds the name and
        that this method did not make (``create_service_account`` took such names
        before): another owner than the person, a key not revoked, a group, or an
        attachment but its own policy, is renamed ``previous-<id>/<name>`` with all
        it holds (as a built-in account's name is taken back at boot; no longer of
        an agent's form, so an admin manages it again), and the account is made
        new: never taken over with its keys and rights."""
        account = agent_accounts.parse_account(name)
        if account is None:
            raise ValueError(f"{name!r} is not the name of an agent's account")
        self.require(
            "iam:CreateAgentAccount",
            account.resource,
            not_found=lambda: PermissionDeniedError(
                "iam:CreateAgentAccount",
                account.resource,
                message="Only the work service makes the account of a work agent",
            ),
        )
        reach = self._agent_reach(account, reach)
        person = self.resolve_user(account.person)
        if person is not None and not person.active:
            raise IAMConflictError(
                f"{account.person} is {person.status}: no account acts for them"
            )
        record = self.store.find_service_account(name)
        if record is not None and not self._agent_made(record, account):
            self._rename_agent_name_holder(record)
            record = None
        changed = record is None
        if record is None:
            record = self.store.create_principal(
                PrincipalRecord(
                    id=new_id("sa"),
                    kind="service_account",
                    name=name,
                    owner_id=account.person,
                )
            )
        elif record.status == "deleted":
            raise IAMConflictError(f"The account {name} is deleted")
        changed = self._write_agent_policy(account, record, reach) or changed
        if record.status != "active":
            record = self.store.update_principal(replace(record, status="active"))
            changed = True
        self._changed()
        # An account already active with the same reach: opened again, nothing changed.
        if changed:
            self._emit_agent_account("create_agent_account", record, len(reach))
        return record

    def set_agent_account_reach(
        self, account_id: str, reach: Sequence[str]
    ) -> PrincipalRecord:
        """Rewrite an agent account's managed policy on ``reach`` (a thread that
        follows a task of another project). ``iam:UpdateAgentAccount``."""
        record, account = self._agent_account("iam:UpdateAgentAccount", account_id)
        if record.status == "deleted":
            raise IAMConflictError(f"The account {record.name} is deleted")
        reach = self._agent_reach(account, reach)
        changed = self._write_agent_policy(account, record, reach)
        self._changed()
        if changed:
            self._emit_agent_account("set_agent_account_reach", record, len(reach))
        return record

    def suspend_agent_account(self, account_id: str) -> PrincipalRecord:
        """Suspend an agent's account (its person switched it off): every check with
        it as the actor is denied at once, a delegation already made included.
        ``iam:UpdateAgentAccount``; ``create_agent_account`` makes it active again."""
        record, _account = self._agent_account("iam:UpdateAgentAccount", account_id)
        if record.status == "deleted":
            raise IAMConflictError(f"The account {record.name} is deleted")
        if record.status == "suspended":
            return record
        updated = self.store.update_principal(replace(record, status="suspended"))
        self._changed()
        self._emit_agent_account("suspend_agent_account", updated)
        return updated

    def delete_agent_account(self, account_id: str) -> PrincipalRecord:
        """Delete an agent's account (with its coordinator, its thread or its
        Master): its id stays for the audit, its policy goes. Done again, nothing.
        ``iam:DeleteAgentAccount``."""
        record, _account = self._agent_account("iam:DeleteAgentAccount", account_id)
        if record.status == "deleted":
            return record
        updated = self.store.update_principal(replace(record, status="deleted"))
        self._unlink(updated)
        policy_id = agent_accounts.policy_id(record.id)
        if self._find_policy(policy_id) is not None:
            self._delete_managed(policy_id)
        self._changed()
        self._emit_agent_account("delete_agent_account", updated)
        return updated

    def _emit_agent_account(
        self, operation: str, record: PrincipalRecord, reach: int | None = None
    ) -> None:
        """A work agent's account made, changed or deleted
        (``iam:ServiceAccountChange``): its id and name, and how many containers
        it reaches; never a key or a policy."""
        detail = f"account {record.name}"
        if reach is not None:
            detail += f", reach of {reach} container(s)"
        own_events.emit(
            self.events,
            lambda: own_events.service_account_change(
                operation, record.id, detail=detail
            ),
        )

    def _agent_account(
        self, action: str, account_id: str
    ) -> tuple[PrincipalRecord, agent_accounts.AgentAccount]:
        missing = IAMNotFoundError(f"Agent account {account_id} not found")
        try:
            record = self._get_principal(account_id)
        except IAMNotFoundError:
            raise missing from None
        account = (
            agent_accounts.parse_account(record.name)
            if record.kind == "service_account"
            else None
        )
        if account is None:
            raise missing
        self.require(action, account.resource, not_found=lambda: missing)
        return record, account

    def _agent_reach(
        self, account: agent_accounts.AgentAccount, reach: Sequence[str]
    ) -> tuple[str, ...]:
        """``reach`` checked against the account's name, each a container IAM knows."""
        names = agent_accounts.check_reach(account, reach)
        known = set(self._container_index().values())
        for name in names:
            if name not in known:
                raise ValueError(f"reach: {name} is not a registered container")
        return names

    def _agent_made(
        self, record: PrincipalRecord, account: agent_accounts.AgentAccount
    ) -> bool:
        """Whether ``record`` is as ``create_agent_account`` keeps an account: owned
        by its person, with no usable key, in no group, attached to nothing but its
        own policy. Read in process, from the store."""
        if record.owner_id != account.person:
            return False
        if any(key.revoked_at is None for key in self.store.list_keys(record.id)):
            return False
        if self.store.groups_of(record.id):
            return False
        own = agent_accounts.policy_id(record.id)
        return all(
            attachment.policy_id == own and attachment.scope is None
            for attachment in self.store.list_attachments(principal_id=record.id)
        )

    def _rename_agent_name_holder(self, record: PrincipalRecord) -> None:
        """``record`` holds an agent's name that ``create_agent_account`` did not
        give it: renamed ``previous-<id>/<name>`` (not an agent's form), with its id,
        rights and keys, for an admin to delete or keep."""
        base = f"previous-{record.id}/{record.name}"
        renamed, n = base, 1
        while self.store.find_service_account(renamed) is not None:
            n += 1
            renamed = f"{base}-{n}"
        self.store.update_principal(replace(record, name=renamed))
        logger.warning(
            f"IAM: the service account {record.name!r} ({record.id}) holds the name "
            f"of a work agent's account that the work service did not make: it is "
            f"renamed {renamed!r}, with its rights and keys, and the agent's account "
            "is made new."
        )

    def _write_agent_policy(
        self,
        account: agent_accounts.AgentAccount,
        record: PrincipalRecord,
        reach: tuple[str, ...],
    ) -> bool:
        """Write the account's managed policy on ``reach``, and attach it. True when
        this changed it: a new policy, another document, or a new attachment."""
        policy = agent_accounts.policy(account, record.id, reach, self._registry)
        before = self._find_policy(policy.id)
        changed = before is None or before.document != policy.document
        self.store.put_managed_policy(policy)
        if self._find_attachment(policy.id, record.id, None) is None:
            self.store.attach(Attachment(new_id("att"), policy.id, record.id))
            changed = True
        return changed

    def _get_principal(self, principal_id: str) -> PrincipalRecord:
        return self.store.get_principal(principal_id)

    # =========================================================================
    # Groups
    # =========================================================================

    def create_group(
        self,
        name: str,
        *,
        scope: str | None = None,
        membership_of: str | None = None,
        level: bool = False,
        description: str | None = None,
    ) -> PrincipalRecord:
        """A group owned by ``scope``: the platform (``abi:``, the default) or a
        registered container. Its name carries the owner, so whoever may
        ``iam:CreateGroup`` there creates it. ``membership_of``: a membership
        group of that registered container, at or below the owner; ``level``: a
        level group, which only the platform's grants mark (``mark_group``)."""
        if not name:
            raise ValueError("A group needs a name")
        described = _group_description(description)
        owner = validate_owner_scope(scope) if scope is not None else PLATFORM_SCOPE
        group_id = new_id("grp")
        self.require("iam:CreateGroup", group_resource(group_id, owner))
        self._check_owner_known(owner)
        if membership_of is not None:
            self._check_membership_of(owner, membership_of)
        if level:
            self._require_level_marker(group_id)
        record = self.store.create_principal(
            PrincipalRecord(
                id=group_id,
                kind="group",
                name=name,
                owner_scope=owner,
                membership_of=membership_of,
                level_group=level,
                description=described,
            )
        )
        self._changed()
        return record

    def mark_group(
        self, group_id: str, *, membership_of: str | None = None, level: bool = False
    ) -> PrincipalRecord:
        """Set a group's markers, both at once (AGENTS.md, "Groups").

        ``iam:UpdateGroup`` on the group as its owner names it; changing
        ``level`` also needs it on the group's platform name, which only
        unscoped grants reach (the platform admin, the first-party accounts).
        A new ``membership_of`` makes each member a member of that container:
        checked as adding each to a membership group of it (``_require_reach``).
        Every member's next decision reads the change; the change listeners
        (the connection warden) hear it."""
        group = self._require_group("iam:UpdateGroup", group_id)
        if group.status == "deleted":
            raise IAMNotFoundError(f"Group {group_id} not found")
        if level != group.level_group:
            self._require_level_marker(group_id)
        if (membership_of, level) == (group.membership_of, group.level_group):
            return group
        if membership_of is not None and membership_of != group.membership_of:
            self._check_membership_of(group.owner_scope, membership_of)
            with grants.budget():  # one budget for every member
                for member_id in self.store.list_group_members(group_id):
                    if membership_of not in self._member_containers(member_id):
                        self._require_reach(
                            self._membership_attachments(member_id), [membership_of]
                        )
        record = self.store.update_principal(
            replace(group, membership_of=membership_of, level_group=level)
        )
        self._changed()
        return record

    def list_memberships(self, principal_id: str) -> list[Membership]:
        """The memberships of ``principal_id`` (its membership groups, not
        deleted) whose group the caller may read (``iam:GetGroup``)."""
        found = [
            (
                Membership(group.id, group.membership_of),
                group_resource(group.id, group.owner_scope),
            )
            for group in self._cached_groups(self._cached_groups_of(principal_id))
            if group.membership_of
        ]
        allowed = set(self.filter("iam:GetGroup", [n for _, n in found]).allowed)
        return [membership for membership, name in found if name in allowed]

    def list_container_members(self, container: str) -> list[str]:
        """The members of ``container``: of its membership groups (not deleted)
        the caller may read (``iam:GetGroup``), sorted, each once."""
        groups = self._cached_groups(self._cached_membership_groups(container))
        names = {g.id: group_resource(g.id, g.owner_scope) for g in groups}
        allowed = set(self.filter("iam:GetGroup", names.values()).allowed)
        readable = [g.id for g in groups if names[g.id] in allowed]
        members: set[str] = set()
        for held in self._cached_groups_members(readable).values():
            members.update(member for member, _ in held)
        return sorted(members)

    def _check_membership_of(self, owner: str, container: str) -> None:
        """A membership group is of one registered container, at or below the
        group's owner."""
        if (
            container == PLATFORM_SCOPE
            or is_below(container)
            or self._known_container(container) != container
        ):
            raise ValueError(
                f"{container} is not a registered container: a membership group "
                "is of one container"
            )
        if not within_owner(owner, container):
            raise ValueError(
                f"A group of {owner} is a membership group of a container there "
                f"or inside it, not of {container}"
            )

    def _require_level_marker(self, group_id: str) -> None:
        """Marking or unmarking a level group is the platform's: decided as
        ``iam:UpdateGroup`` on the group's platform name, which only unscoped
        grants reach, as IdP group mappings are."""
        name = group_resource(group_id)
        if not self.authorize("iam:UpdateGroup", name).allowed:
            raise PermissionDeniedError(
                "iam:UpdateGroup",
                name,
                message=(
                    "Only the platform's grants mark a level group: its members "
                    "may be changed by the admins of any of their containers"
                ),
            )

    def _member_containers(self, member_id: str) -> list[str]:
        """The containers ``member_id`` is a member of now, through its active
        static membership groups."""
        return sorted(
            {
                m.container
                for m in self.store.memberships_of(member_id)
                if self._active(m.group_id)
            }
        )

    def _membership_attachments(
        self, member_id: str
    ) -> list[tuple[Attachment, str | None]]:
        """The attachments at ``${my workspaces}`` that reach ``member_id``: its
        own and those of its active static groups, each with the group it comes
        through (None: its own)."""
        holders: dict[str, str | None] = {member_id: None}
        for group_id in self.store.groups_of(member_id):
            if self._active(group_id):
                holders[group_id] = group_id
        return [
            (attachment, holders[attachment.principal_id])
            for attachment in self.store.attachments_for(list(holders))
            if is_membership_scope(attachment.scope)
        ]

    def _require_reach(
        self,
        attachments: Sequence[tuple[Attachment, str | None]],
        containers: Sequence[str],
    ) -> None:
        """Grant only what you hold, for attachments at ``${my workspaces}``
        reaching ``containers``: what each gives at each of them within the
        owners of its policy and of the group holding it (``_membership_reach``)
        is held by the caller there."""
        pairs = [("-", container) for container in containers]
        for attachment, holder in attachments:
            policy = self._load_policy(attachment.policy_id)
            if policy is None:
                continue
            at = [
                container
                for container, _ in self._membership_reach(
                    policy.id, holder, pairs, fresh=True
                )
            ]
            if at:
                self._require_held(
                    policy.document,
                    at,
                    policy_id=policy.id,
                    parents=self._parents(policy),
                )

    def _require_member_change(
        self, action: str, group_id: str, member_id: str
    ) -> tuple[PrincipalRecord, tuple[str, ...]]:
        """``action`` (``iam:AddGroupMember`` or ``iam:RemoveGroupMember``) on
        the group, as its owner names it. For a level group, also allowed to
        whoever holds it on the group named in one of the person's containers
        (within the group's owner): an admin of any of their workspaces, of
        their organisation, the platform admin. Returns the group and those
        containers (empty when the group's own name allowed it)."""
        group = self._find_group(group_id)
        if group is not None and group.level_group and group.status != "deleted":
            if self.authorize(
                action, group_resource(group_id, group.owner_scope)
            ).allowed:
                return group, ()
            containers = tuple(
                container
                for container in self._member_containers(member_id)
                if within_owner(group.owner_scope, container)
                and self.authorize(action, group_resource(group_id, container)).allowed
            )
            if containers:
                return group, containers
        return self._require_group(action, group_id), ()

    def add_audit_listener(self, listener: Callable[[AuditEvent], None]) -> None:
        """``listener(event)`` after each change IAM audits: a person joining or
        leaving a level group. Each is logged too."""
        self._audit_listeners.append(listener)

    def remove_audit_listener(self, listener: Callable[[AuditEvent], None]) -> None:
        if listener in self._audit_listeners:
            self._audit_listeners.remove(listener)

    def _audit(
        self,
        action: str,
        group: PrincipalRecord,
        member_id: str,
        containers: tuple[str, ...],
    ) -> None:
        ctx = current_call_context()
        event = AuditEvent(
            action=action,
            group_id=group.id,
            member_id=member_id,
            by=ctx.principal.id,
            on_behalf_of=ctx.on_behalf_of.id if ctx.on_behalf_of else None,
            containers=containers,
            at=datetime.now(UTC),
        )
        where = (
            f" as an admin of {', '.join(containers)}"
            if containers
            else " on the group itself"
        )
        logger.info(
            f"IAM audit: {action} {member_id} in the level group {group.id} by "
            f"{event.by}"
            + (f" for {event.on_behalf_of}" if event.on_behalf_of else "")
            + where
        )
        for listener in list(self._audit_listeners):
            try:
                listener(event)
            except Exception as exc:  # noqa: BLE001 - a listener never fails a write
                logger.warning(f"IAM audit listener failed: {exc!r}")

    def get_group(self, group_id: str) -> PrincipalRecord:
        return self._require_group("iam:GetGroup", group_id, cached=True)

    def list_groups(
        self, *, limit: int = 100, after: str | None = None, scope: str | None = None
    ) -> Page:
        """The groups the caller may list. With ``scope``, the groups it owns, and
        those of the containers above it (not the platform's), which receive
        attachments there, for whoever may list its attachments to them."""
        if scope is None:
            return self._filtered_page(
                lambda size, cursor: self.store.list_principals(
                    "group", limit=size, after=cursor
                ),
                "iam:ListGroups",
                lambda record: group_resource(record.id, record.owner_scope),
                limit,
                after,
            )
        validate_owner_scope(scope)
        above = [c for c in owner_ancestors(scope) if c != PLATFORM_SCOPE]

        def keep(groups: list[PrincipalRecord]) -> set[str]:
            own = {
                g.id: group_resource(g.id, g.owner_scope)
                for g in groups
                if g.owner_scope == scope
            }
            inherited = {
                g.id: attachment_resource("*", g.id, scope)
                for g in groups
                if g.owner_scope != scope
            }
            allowed = set(self.filter("iam:ListGroups", own.values()).allowed)
            allowed |= set(
                self.filter("iam:ListAttachments", inherited.values()).allowed
            )
            return {i for i, n in {**own, **inherited}.items() if n in allowed}

        return self._kept_page(
            lambda size, cursor: self.store.list_principals(
                "group", limit=size, after=cursor, owner_scopes=[scope, *above]
            ),
            keep,
            ("iam:ListGroups", "iam:ListAttachments"),
            limit,
            after,
        )

    def update_group(
        self, group_id: str, *, name: str | None = None, description: str | None = None
    ) -> PrincipalRecord:
        """Rename a group or change its description (what is given; an empty
        description: none), decided on its name at its owner scope like the rest
        of its CRUD. A deleted group is not found; the same values change
        nothing."""
        if name is None and description is None:
            raise ValueError("Nothing to change: give a name or a description")
        if name is not None and not name.strip():
            raise ValueError("A group needs a name")
        group = self._require_group("iam:UpdateGroup", group_id)
        if group.status == "deleted":
            raise IAMNotFoundError(f"Group {group_id} not found")
        changed = replace(
            group,
            name=group.name if name is None else name,
            description=group.description
            if description is None
            else _group_description(description),
        )
        if changed == group:
            return group
        record = self.store.update_principal(changed)
        self._changed()
        return record

    def delete_group(self, group_id: str) -> PrincipalRecord:
        group = self._require_group("iam:DeleteGroup", group_id)
        if group.status == "deleted":
            return group
        # Deleting it removes what is attached to it, its Denies included.
        self._require_lift_attachments(
            group_id, group_id, restricts_caller=lambda: self._caller_is(group_id)
        )
        return self._delete_group(group)

    def _delete_group(self, group: PrincipalRecord) -> PrincipalRecord:
        record = self.store.update_principal(replace(group, status="deleted"))
        self._unlink(record)
        return record

    def add_group_member(self, group_id: str, member_id: str) -> None:
        """Static membership. Groups cannot contain groups. A group owned by a
        container holds only users of its top container: users with an
        attachment of their own within it. The new member gets every
        attachment of the group, so the caller holds what each grants at its
        scope (``_require_held``), but for the companions IAM keeps in step with
        the group's roles (``_companions``): they follow the roles. An
        attachment at ``${my workspaces}`` is checked at each container the
        member is, or becomes, a member of; joining a membership group, so are
        the member's own (``_require_reach``). Joining a level group is allowed
        to the admins of any of the person's containers, and its attachments
        at ``${my workspaces}`` are not checked: audited (``_audit``)."""
        group, routed = self._require_member_change(
            "iam:AddGroupMember", group_id, member_id
        )
        try:
            member = self._get_principal(member_id)
        except IAMNotFoundError:
            raise IAMNotFoundError(f"Principal {member_id} not found") from None
        if member.kind == "group":
            raise ValueError("Groups cannot contain groups")
        _refuse_agent_account(member)
        if "deleted" in (group.status, member.status):
            raise IAMConflictError("Nothing joins or holds a deleted principal")
        if group.owner_scope != PLATFORM_SCOPE:
            top = top_container(as_container(group.owner_scope))
            if member.kind != "user":
                raise ValueError(
                    f"Group {group_id} belongs to {group.owner_scope}: it holds "
                    "users only (a module's account is approved by its manifest)"
                )
            # The first tie: a first-party account acting for no user (Nexus,
            # after its route authorized the change) adds a person who belongs to
            # nothing yet to a membership group, which then ties them to it.
            first_tie = group.membership_of is not None and self._old_grammar_writer()
            if not first_tie and not self._belongs_to(member_id, top):
                # Answered as for an unknown principal: whether one exists
                # outside the group's container is not the caller's to learn.
                raise IAMNotFoundError(f"Principal {member_id} not found")
        if member_id in self.store.list_group_members(group_id):
            return
        attachments = self.store.list_attachments(principal_id=group_id)
        companions = self._companions(attachments)
        held: dict[str, list[str | None]] = {}
        reaching: list[tuple[Attachment, str | None]] = []
        for attachment in attachments:
            if (attachment.policy_id, attachment.scope) in companions:
                continue
            if is_membership_scope(attachment.scope):
                if not group.level_group:  # a level group's are the exception
                    reaching.append((attachment, group_id))
                continue
            held.setdefault(attachment.policy_id, []).append(attachment.scope)
        current = self._member_containers(member_id)
        joined = group.membership_of
        with grants.budget():  # one budget for every attachment of the group
            for policy_id, scopes in sorted(held.items()):
                policy = self._load_policy(policy_id)
                if policy is not None:
                    self._require_held(
                        policy.document,
                        scopes,
                        policy_id=policy_id,
                        parents=self._parents(policy),
                    )
            self._require_reach(
                reaching, sorted({*current, *([joined] if joined else [])})
            )
            if joined is not None and joined not in current:
                self._require_reach(self._membership_attachments(member_id), [joined])
        self.store.add_group_member(group_id, member_id)
        self._changed()
        if group.level_group:
            self._audit("iam:AddGroupMember", group, member_id, routed)

    def remove_group_member(self, group_id: str, member_id: str) -> bool:
        """Leaving a level group is allowed to the admins of any of the
        person's containers, as joining it, and audited."""
        group, routed = self._require_member_change(
            "iam:RemoveGroupMember", group_id, member_id
        )
        if member_id in self.store.list_group_members(group_id):
            # Leaving the group drops what is attached to it for the member, its
            # Denies included: decided like attaching them to the member (but a
            # level group's at ${my workspaces}, the exception).
            self._require_lift_attachments(
                group_id,
                member_id,
                restricts_caller=lambda: self._is_caller(member_id),
                skip_membership_scope=group.level_group,
            )
        removed = self.store.remove_group_member(group_id, member_id)
        if removed:
            self._changed()
            if group.level_group:
                self._audit("iam:RemoveGroupMember", group, member_id, routed)
        return removed

    def list_group_members(self, group_id: str) -> list[str]:
        self._require_group("iam:GetGroup", group_id, cached=True)
        return [member for member, _ in self._cached_group_members(group_id)]

    def list_group_member_dates(self, group_id: str) -> dict[str, datetime | None]:
        self._require_group("iam:GetGroup", group_id, cached=True)
        return dict(self._cached_group_members(group_id))

    def list_principal_groups(self, principal_id: str) -> list[PrincipalRecord]:
        """The groups of ``principal_id`` the caller may read: each decided as
        ``list_group_members`` decides it, so a membership is shown to whoever
        may see the group's members, and to no one else."""
        found = self._cached_groups(self._cached_groups_of(principal_id))
        names = {g.id: group_resource(g.id, g.owner_scope) for g in found}
        allowed = set(self.filter("iam:GetGroup", names.values()).allowed)
        return [g for g in found if names[g.id] in allowed]

    # -- batch reads (#1789): one store read and one filter per batch -------------

    def _readable(
        self, action: str, ids: Sequence[str], names: Mapping[str, str]
    ) -> set[str]:
        """The ids whose resource (``names``) the caller may ``action``, decided
        in one filter. One the caller sees but may not read raises
        ``PermissionDeniedError``, in the order of ``ids``, as ``require`` does;
        one hidden from them is left out, as not found."""
        allowed = set(self.filter(action, names.values()).allowed)
        readable = set()
        for one in ids:
            if names[one] in allowed:
                readable.add(one)
            elif self.authorize(action, names[one]).visible:
                raise PermissionDeniedError(action, names[one])
        return readable

    def get_groups(self, group_ids: Sequence[str]) -> dict[str, PrincipalRecord]:
        ids = list(dict.fromkeys(group_ids))
        if not ids:
            return {}
        groups = {
            r.id: r for r in self._cached_principals(ids).values() if r.kind == "group"
        }
        names = {
            one: group_resource(
                one, groups[one].owner_scope if one in groups else PLATFORM_SCOPE
            )
            for one in ids
        }
        readable = self._readable("iam:GetGroup", ids, names)
        return {one: groups[one] for one in ids if one in readable and one in groups}

    def get_principals(
        self, principal_ids: Sequence[str]
    ) -> dict[str, PrincipalRecord]:
        ids = list(dict.fromkeys(principal_ids))
        if not ids:
            return {}
        readable = self._readable(
            "iam:GetPrincipal", ids, {one: principal_resource(one) for one in ids}
        )
        found = self._cached_principals([one for one in ids if one in readable])
        return {one: found[one] for one in ids if one in found}

    def list_groups_member_dates(
        self, group_ids: Sequence[str]
    ) -> dict[str, dict[str, datetime | None]]:
        groups = self.get_groups(group_ids)
        dates = self._cached_groups_members(list(groups))
        return {one: dict(dates.get(one, ())) for one in groups}

    def list_memberships_of(
        self, principal_ids: Sequence[str]
    ) -> dict[str, list[Membership]]:
        ids = list(dict.fromkeys(principal_ids))
        if not ids:
            return {}
        groups_of = self._cached_groups_of_members(ids)
        records = self._cached_principals(
            list(dict.fromkeys(g for one in ids for g in groups_of.get(one, [])))
        )
        # Each principal's membership groups, not deleted (``list_memberships``).
        held: dict[str, list[Membership]] = {}
        names: dict[str, str] = {}
        for one in ids:
            for group_id in groups_of.get(one, []):
                group = records.get(group_id)
                if (
                    group is None
                    or group.kind != "group"
                    or not group.membership_of
                    or group.status == "deleted"
                ):
                    continue
                held.setdefault(one, []).append(
                    Membership(group.id, group.membership_of)
                )
                names[group.id] = group_resource(group.id, group.owner_scope)
        allowed = set(self.filter("iam:GetGroup", names.values()).allowed)
        return {
            one: sorted(
                (m for m in held.get(one, []) if names[m.group_id] in allowed),
                key=lambda m: m.group_id,
            )
            for one in ids
        }

    def map_idp_group(
        self, provider: str, claim_value: str, group_id: str
    ) -> GroupMapping:
        """Members of ``claim_value`` in ``provider``'s groups claim join the group.
        The platform admin's, whatever owns the group (``_require_mapping``)."""
        if not provider or not claim_value:
            raise ValueError("A mapping names a provider and a claim value")
        self._require_mapping("iam:MapIdpGroup", group_id)
        if self._group(group_id).status == "deleted":
            raise IAMConflictError(f"Group {group_id} is deleted")
        mapping = GroupMapping(provider, claim_value, group_id)
        self.store.map_idp_group(mapping)
        self._changed()
        return mapping

    def unmap_idp_group(self, provider: str, claim_value: str, group_id: str) -> bool:
        self._require_mapping("iam:UnmapIdpGroup", group_id)
        removed = self.store.unmap_idp_group(
            GroupMapping(provider, claim_value, group_id)
        )
        if removed:
            self._changed()
        return removed

    def list_idp_group_mappings(self, group_id: str) -> list[GroupMapping]:
        self._require_group("iam:GetGroup", group_id, cached=True)
        return self.store.list_idp_group_mappings(group_id)

    def resolve_idp_groups(
        self, provider: str, claim_values: Iterable[str]
    ) -> list[str]:
        """The group ids an IdP token's groups claim maps to, for token exchange."""
        return self.store.resolve_idp_groups(provider, claim_values)

    def _find_group(
        self, group_id: str, *, cached: bool = False
    ) -> PrincipalRecord | None:
        """The group; through the cache (a read operation's) when ``cached``."""
        record: PrincipalRecord | None
        if cached:
            record = self._cached_principal(group_id)
        else:
            record = self._looked_up(group_id)
        return record if record is not None and record.kind == "group" else None

    def _require_group(
        self, action: str, group_id: str, *, cached: bool = False
    ) -> PrincipalRecord:
        """``action`` on the group as named at its owner scope. A group that does
        not exist is named at the platform, so the answer is the same as for
        one the caller may not see. ``cached``: a read, from the cached record."""
        group = self._find_group(group_id, cached=cached)
        self.require(
            action,
            group_resource(group_id, group.owner_scope if group else PLATFORM_SCOPE),
            not_found=lambda: IAMNotFoundError(f"Group {group_id} not found"),
        )
        if group is None:
            raise IAMNotFoundError(f"Group {group_id} not found")
        return group

    def _require_mapping(self, action: str, group_id: str) -> None:
        """IdP group mappings are the platform's: decided on the group's platform
        name, which no grant at a container reaches."""
        self.require(
            action,
            group_resource(group_id),
            not_found=lambda: IAMNotFoundError(f"Group {group_id} not found"),
        )

    def _group(self, group_id: str) -> PrincipalRecord:
        record = self._find_group(group_id)
        if record is None:
            raise IAMNotFoundError(f"Group {group_id} not found")
        return record

    def _belongs_to(self, principal_id: str, top: str) -> bool:
        """Whether a principal has an attachment of its own within ``top``, or
        is a member of a container within it (a membership group's)."""
        return any(
            a.scope is not None
            and not is_membership_scope(a.scope)
            and within(as_container(container_of_scope(a.scope)), top)
            for a in self.store.list_attachments(principal_id=principal_id)
        ) or any(
            within(m.container, top) for m in self.store.memberships_of(principal_id)
        )

    def _leave_groups_of(self, principal_id: str, top: str) -> None:
        """A user who no longer belongs to the top container ``top`` leaves the
        groups owned within it."""
        if top == PLATFORM_SCOPE or self._belongs_to(principal_id, top):
            return
        for group_id in self.store.groups_of(principal_id):
            group = self._find_group(group_id)
            if group is not None and group.owner_scope != PLATFORM_SCOPE:
                if within(as_container(group.owner_scope), top):
                    self.store.remove_group_member(group_id, principal_id)

    def _check_owner_known(self, owner: str) -> None:
        """A container owns something only once it is registered under that path
        (an owner of the old grammar, from a start-up move, waits for the
        rewrite of the names: ``_owner_checked``)."""
        if is_old_scope(owner):
            return
        if owner != PLATFORM_SCOPE and self._known_container(owner) != owner:
            raise ValueError(f"{owner} is not a registered container")

    def _old_grammar_writer(self) -> bool:
        """A first-party account (``engine``, ``api``) acting for no user: Nexus's
        start-up moves that predate container paths, which may still write the
        grammar before them (``AGENTS.md``, "Migrating an existing install")."""
        ctx = current_call_context()
        return ctx.on_behalf_of is None and self._first_party(ctx.principal)

    def _scope_checked(self, scope: str) -> str:
        """An attachment's scope, valid; one of the old grammar only from an old
        grammar writer, named in ``names.UNRESOLVED`` until the rewrite."""
        if is_old_scope(scope) and self._old_grammar_writer():
            return scope
        return validate_scope(scope)

    def _owner_checked(self, owner: str) -> str:
        if is_old_scope(owner) and self._old_grammar_writer():
            return owner
        return validate_owner_scope(owner)

    # =========================================================================
    # Policies
    # =========================================================================

    def create_policy(
        self,
        name: str,
        document: Mapping[str, Any] | str | PolicyDocument,
        *,
        description: str = "",
        scope: str | None = None,
        parent: str | None = None,
    ) -> Policy:
        """A customer policy, validated against the registered catalogs, owned by
        ``scope``: the platform (the default) or a registered container. Its
        name carries the owner, so whoever may ``iam:CreatePolicy`` there
        creates it. An owned policy is written for its scope: every resource
        pattern is ``${scope}`` or ``${scope}/...``. With
        ``parent``, a sub-policy of it ("Sub-policies"): owned at the parent's
        owner or below, derived only from a policy the caller holds there. The
        caller holds what it allows (``_require_held``), within the chain."""
        if not name:
            raise ValueError("A policy needs a name")
        owner = self._owner_checked(scope) if scope is not None else PLATFORM_SCOPE
        policy_id = new_id("pol")
        # Authorized before the document is read: nobody who may not write a
        # policy there has its text parsed.
        self.require("iam:CreatePolicy", policy_resource(policy_id, owner))
        parsed = parse_policy_document(document, self._registry)
        self._check_owner_known(owner)
        check_owned_document(parsed, owner)
        chain: list[Policy] = []
        if parent:
            chain = self._new_chain(policy_id, owner, parent, height=1)
            self._require_within_chain(parsed, owner, chain)
        self._require_held(
            parsed,
            _written_for(owner),
            policy_id=policy_id,
            parents=[p.document for p in chain],
        )
        if owner != PLATFORM_SCOPE:
            # Given statements: what the policy, as a bound, gives outside it.
            self._require_given_held(parsed.given, policy_id=policy_id)
        policy = self.store.create_policy(
            Policy(
                id=policy_id,
                name=name,
                description=description,
                document=parsed,
                owner_scope=owner,
                parent_id=chain[0].id if chain else None,
            )
        )
        self._changed()
        return policy

    def get_policy(self, policy_id: str) -> Policy:
        return self._require_policy("iam:GetPolicy", policy_id, cached=True)

    def list_policies(
        self, *, limit: int = 100, after: str | None = None, scope: str | None = None
    ) -> Page:
        """The policies the caller may list. With ``scope``, the policies it
        owns, plus those of the containers above it (and the platform's) that
        the caller may attach there and may know of (``_unknown_at``)."""
        if scope is None:
            return self._filtered_page(
                lambda size, cursor: self.store.list_policies(limit=size, after=cursor),
                "iam:ListPolicies",
                lambda policy: policy_resource(policy.id, policy.owner_scope),
                limit,
                after,
            )
        self._owner_checked(scope)

        def keep(found: list[Policy]) -> set[str]:
            own = {
                p.id: policy_resource(p.id, p.owner_scope)
                for p in found
                if p.owner_scope == scope
            }
            inherited = {
                p.id: attachment_resource(p.id, "*", scope)
                for p in found
                if p.owner_scope != scope and p.document.confined_or_given
            }
            # A Deny beyond ${scope}, its own or its chain's: offered only to
            # whoever may attach it unscoped too (``_require_attach``).
            unscoped = {
                p.id: attachment_resource(p.id, "*", None)
                for p in found
                if p.id in inherited and self._denies_beyond_scope(p, fresh=False)
            }
            allowed = set(self.filter("iam:ListPolicies", own.values()).allowed)
            allowed |= set(self.filter("iam:AttachPolicy", inherited.values()).allowed)
            reach = set(self.filter("iam:AttachPolicy", unscoped.values()).allowed)
            kept = {
                i
                for i, n in {**own, **inherited}.items()
                if n in allowed and (i not in unscoped or unscoped[i] in reach)
            }
            return kept - self._unknown_at(
                scope, [p for p in found if p.id in kept and p.id in inherited]
            )

        return self._kept_page(
            lambda size, cursor: self.store.list_policies(
                limit=size, after=cursor, owner_scopes=[scope, *_owners_above(scope)]
            ),
            keep,
            ("iam:ListPolicies", "iam:AttachPolicy"),
            limit,
            after,
        )

    def attachable_policies(
        self,
        scope: str | None,
        *,
        principal_id: str | None = None,
        limit: int = 100,
        after: str | None = None,
    ) -> Page:
        """The policies the caller may attach at ``scope`` (to ``principal_id``
        when given, to anyone otherwise): those owned there or above it, written
        for that scope, which the caller may attach there. At a scope: confined
        to it, one denying beyond it only for whoever may attach it unscoped,
        and one owned above it only where the caller may know of it
        (``_unknown_at``). Unscoped: the platform's whose chain never names
        ``${scope}``. Nothing for a principal the attach refuses there (unknown,
        deleted, or a group owned elsewhere, ``_check_receives``). It needs no
        permission of its own: what it lists is what the caller may attach."""
        who = principal_id or "*"
        if scope is None or is_membership_scope(scope):
            # ${my workspaces} is named at the platform: the platform's policies,
            # confined to ${scope}, for whoever may attach unscoped.
            if scope is not None:
                self._scope_checked(scope)
            owner = PLATFORM_SCOPE
            owners = [PLATFORM_SCOPE]
        else:
            scope = self._scope_checked(scope)
            owner = as_container(container_of_scope(scope))
            owners = [owner, *_owners_above(owner)]
        if principal_id is not None and not self._receives_at(principal_id, scope):
            return Page([], None)
        bound_target = principal_id is None or (
            scope is not None and self._membership_group_of(principal_id, scope)
        )

        def keep(found: list[Policy]) -> set[str]:
            if scope is None:
                fit = [p for p in found if not self._names_scope(p)]
            else:
                # A bound may hold given statements too: offered for the
                # container's membership groups (and to anyone, unnamed).
                fit = [
                    p
                    for p in found
                    if p.document.confined_to_scope
                    or (p.document.confined_or_given and bound_target)
                ]
            names = {p.id: attachment_resource(p.id, who, scope) for p in fit}
            allowed = set(self.filter("iam:AttachPolicy", names.values()).allowed)
            kept = {i for i, n in names.items() if n in allowed}
            if scope is None:
                return kept
            # A Deny beyond ${scope}, its own or its chain's (``_require_attach``).
            unscoped = {
                p.id: attachment_resource(p.id, who, None)
                for p in fit
                if p.id in kept and self._denies_beyond_scope(p, fresh=False)
            }
            reach = set(self.filter("iam:AttachPolicy", unscoped.values()).allowed)
            kept -= {i for i, n in unscoped.items() if n not in reach}
            return kept - self._unknown_at(
                owner, [p for p in fit if p.id in kept and p.owner_scope != owner]
            )

        return self._kept_page(
            lambda size, cursor: self.store.list_policies(
                limit=size, after=cursor, owner_scopes=owners
            ),
            keep,
            ("iam:AttachPolicy",),
            limit,
            after,
        )

    def _receives_at(self, principal_id: str, scope: str | None) -> bool:
        """Whether ``principal_id`` may be attached a policy at ``scope``, as
        ``_attach`` checks it: it exists, is not deleted, and is no group owned
        where ``scope`` is not."""
        try:
            principal = self._get_principal(principal_id)
        except IAMNotFoundError:
            return False
        if principal.status == "deleted":
            return False
        return principal.kind != "group" or within_owner(principal.owner_scope, scope)

    def _names_scope(self, policy: Policy) -> bool:
        """Whether the policy or a policy of its chain names ``${scope}``, its
        chain read from the cache (a list's)."""
        chain, _whole = self._chain(policy, fresh=False)
        return any(p.document.uses_scope for p in [policy, *chain])

    def _unknown_at(self, scope: str, inherited: Sequence[Policy]) -> set[str]:
        """Which of ``inherited`` (policies owned above the container ``scope``)
        a list at ``scope`` leaves out: what another container's policy allows
        is said only to whoever may list it at its owner, or where it is
        attached at ``scope`` or above (``AGENTS.md``, "Service API"). The
        built-in roles are no one's. Otherwise "<O> access", a platform policy
        confined to a scope, would name O and what it holds to the admins of
        every other organisation. One read of the store, whatever their number."""
        customer = [p for p in inherited if not p.managed]
        if not customer:
            return set()
        names = {p.id: policy_resource(p.id, p.owner_scope) for p in customer}
        listed = set(self.filter("iam:ListPolicies", names.values()).allowed)
        hidden = {p.id for p in customer if names[p.id] not in listed}
        if not hidden:
            return set()
        here = {scope, *_owners_above(scope)}
        attached = {
            a.policy_id
            for a in self.store.attachments_of(sorted(hidden))
            if a.scope is not None and _as_owner(a.scope) in here
        }
        return hidden - attached

    def update_policy(
        self,
        policy_id: str,
        *,
        expected_revision: int,
        document: Mapping[str, Any] | str | PolicyDocument | None = None,
        name: str | None = None,
        description: str | None = None,
        parent: str | None = None,
    ) -> Policy:
        """Optimistic update: ``RevisionConflictError`` when someone got there
        first. The owner scope never changes. ``parent``: None keeps it, ``""``
        removes it, an id sets it, checked as on create ("Sub-policies"). A new
        document or parent is held by the caller, within the new chain, where
        it is written for and at every scope it is attached or invited to, and
        so is each policy below it, at its own (``_require_held``)."""
        current = self._require_policy("iam:UpdatePolicy", policy_id)
        if current.managed:
            raise IAMConflictError(f"{policy_id} is managed: only IAM rewrites it")
        parent_id = current.parent_id if parent is None else (parent or None)
        updated = replace(
            current,
            name=name if name is not None else current.name,
            description=description if description is not None else current.description,
            document=parse_policy_document(document, self._registry)
            if document is not None
            else current.document,
            parent_id=parent_id,
        )
        check_owned_document(updated.document, current.owner_scope)
        self._require_keeps_own_denies(current, updated)
        attachments = self.store.list_attachments(policy_id=policy_id)
        scoped = [a for a in attachments if a.scope is not None]
        # Where it is a bound: there its given statements grant.
        bounds = (
            [a for a in scoped if self._is_bound_at(a)]
            if updated.document.given
            else []
        )
        if not updated.document.confined_to_scope and (
            not updated.document.confined_or_given or len(bounds) < len(scoped)
        ):
            # Evaluation would ignore the rest at those scopes: say so instead.
            raise ValueError(
                f"{policy_id} is attached at a scope: every Allow resource must "
                "be ${scope} or start with ${scope}/ (only a bound may also "
                "hold statements naming absolute names alone)"
            )
        reparented = parent_id != current.parent_id
        changed = reparented or updated.document != current.document
        below = self._below(policy_id) if changed else []
        if reparented and parent_id is not None:
            # Its height with those below: one more than the deepest of them.
            height = 1 + max((len(above) + 1 for _sub, above in below), default=0)
            chain = self._new_chain(
                policy_id, current.owner_scope, parent_id, height=height
            )
        else:
            chain, _whole = self._chain(updated, fresh=True)
        if reparented:
            # A new chain: the whole document is checked against it, as at create.
            self._require_within_chain(updated.document, current.owner_scope, chain)
        elif updated.document != current.document:
            # What the edit adds: names a parent narrowed since stay as they were.
            self._require_within_chain(
                updated.document,
                current.owner_scope,
                chain,
                previous=current.document,
            )
        if changed and (current.owner_scope != PLATFORM_SCOPE or bounds):
            # Given statements: only what the edit adds needs holding.
            self._require_given_held(
                self._given_added(current.document, updated.document),
                policy_id=policy_id,
            )
        if changed:
            self._check_unscoped_chain(updated, chain, below)
            self._check_new_denies(current, updated, chain, below)
            with grants.budget():  # one budget for this policy and those below
                self._require_held(
                    updated.document,
                    self._held_scopes(updated, attachments),
                    policy_id=policy_id,
                    parents=[p.document for p in chain],
                )
                for sub, its_chain in (
                    below
                    if reparented or self._widens(current.document, updated.document)
                    else ()
                ):
                    self._require_held(
                        sub.document,
                        self._held_scopes(sub),
                        policy_id=sub.id,
                        parents=[p.document for p in [*its_chain, updated, *chain]],
                    )
        policy = self.store.update_policy(updated, expected_revision)
        self._changed()
        return policy

    def list_sub_policies(self, policy_id: str) -> list[Policy]:
        """The direct sub-policies of ``policy_id`` the caller may list
        (``iam:ListPolicies`` at each's owner), after ``iam:GetPolicy`` on it."""
        self._require_policy("iam:GetPolicy", policy_id)
        found = self.store.list_sub_policies(policy_id)
        names = {p.id: policy_resource(p.id, p.owner_scope) for p in found}
        allowed = set(self.filter("iam:ListPolicies", names.values()).allowed)
        return [p for p in found if names[p.id] in allowed]

    def move_policies(self, owners: Mapping[str, str]) -> list[Policy]:
        """Give policies other owners (``{policy id: owner}``), as one change; in
        process only (the module that owns a container moves what it made there).

        The caller may update each where it is (``iam:UpdatePolicy``) and create
        it where it goes (``iam:CreatePolicy``), a container IAM knows or the
        platform. Refused, nothing moved (``ValueError``): a document not written
        for its new owner; an owner outside its parent's, as the parent will be
        owned after the move; a sub-policy, moved or not, owned outside its
        parent's new owner; an attachment or an invitation beyond the new owner.
        A managed policy never moves (``IAMConflictError``). Nothing a policy
        grants changes: no decision reads its owner, only who administers it."""
        if not owners:
            return []
        current = {pid: self._require_policy("iam:UpdatePolicy", pid) for pid in owners}
        after: dict[str, str] = {}
        for policy_id, owner in owners.items():
            policy = current[policy_id]
            if policy.managed:
                raise IAMConflictError(f"{policy_id} is managed: only IAM rewrites it")
            new_owner = self._owner_checked(owner)
            self.require("iam:CreatePolicy", policy_resource(policy_id, new_owner))
            self._check_owner_known(new_owner)
            # A platform policy's absolute Allows were never given statements:
            # moved into a container, they are refused as before.
            check_owned_document(
                policy.document,
                new_owner,
                given=policy.owner_scope != PLATFORM_SCOPE,
            )
            after[policy_id] = new_owner

        def owner_of(policy: Policy) -> str:
            return after.get(policy.id, policy.owner_scope)

        for policy_id, new_owner in after.items():
            policy = current[policy_id]
            parent = self._load_policy(policy.parent_id) if policy.parent_id else None
            if parent is not None and not within_owner(owner_of(parent), new_owner):
                raise ValueError(
                    f"A sub-policy of {parent.id} is owned by {owner_of(parent)} or "
                    f"below it: {policy_id} cannot move to {new_owner}"
                )
            for sub in self.store.list_sub_policies(policy_id):
                if not within_owner(new_owner, owner_of(sub)):
                    raise ValueError(
                        f"{sub.id}, a sub-policy of {policy_id}, is owned by "
                        f"{owner_of(sub)}, outside {new_owner}: move it with it"
                    )
            beyond = [
                a.scope
                for a in self.store.list_attachments(policy_id=policy_id)
                if not within_owner(new_owner, a.scope)
            ] + [
                g.scope
                for g in self.store.list_pending_grants(policy_id=policy_id)
                if not within_owner(new_owner, g.scope)
            ]
            if beyond:
                raise ValueError(
                    f"{policy_id} is attached or invited at {beyond[0] or 'no scope'}, "
                    f"beyond {new_owner}: it cannot belong there"
                )
        moved = self.store.move_policies(after)
        self._changed()
        return moved

    def delete_policy(self, policy_id: str) -> None:
        """``IAMConflictError`` while the policy is attached, is a parent, or
        when it is managed."""
        if self._require_policy("iam:DeletePolicy", policy_id).managed:
            raise IAMConflictError(f"{policy_id} is managed: only IAM removes it")
        subs = self.store.list_sub_policies(policy_id)
        if subs:
            # Named as far as the caller may list them; the rest are counted.
            names = {p.id: policy_resource(p.id, p.owner_scope) for p in subs}
            listed = set(self.filter("iam:ListPolicies", names.values()).allowed)
            shown = [f"{p.id} ({p.name})" for p in subs if names[p.id] in listed]
            hidden = len(subs) - len(shown)
            if hidden:
                shown.append(f"{'and ' if shown else ''}{hidden} you may not list")
            raise IAMConflictError(
                f"Policy {policy_id} has sub-policies: "
                + ", ".join(shown)
                + ". Delete them or give them another parent first"
            )
        self.store.delete_policy(policy_id)
        self._changed()

    # -- sub-policies (AGENTS.md, "Sub-policies") ----------------------------------

    def _new_chain(
        self, policy_id: str, owner: str, parent_id: str, *, height: int
    ) -> list[Policy]:
        """The chain ``policy_id`` (owned by ``owner``, ``height`` policies deep
        with those below it) would have under ``parent_id``, nearest first.
        Refuses a parent that does not exist (``IAMNotFoundError``), one the
        caller may not derive from (``_require_derivable``, before anything of
        the parent is said), a cycle, a chain deeper than ``MAX_DEPTH`` and an
        owner outside the parent's."""
        parent = self._load_policy(parent_id)
        if parent is None:
            raise IAMNotFoundError(f"Policy {parent_id} not found")
        self._require_derivable(parent, owner)
        above, whole = self._chain(parent, fresh=True)
        chain = [parent, *above]
        if any(p.id == policy_id for p in chain):
            raise ValueError(
                f"{parent_id} is {policy_id} or one of its sub-policies: "
                "a parent there would make a cycle"
            )
        if not whole or len(chain) + height > MAX_DEPTH:
            raise ValueError(
                f"Under {parent_id}, {policy_id} would sit deeper than "
                f"{MAX_DEPTH} policies"
            )
        if not within_owner(parent.owner_scope, owner):
            raise ValueError(
                f"A sub-policy of {parent_id} is owned by {parent.owner_scope} or "
                f"below it, not {owner}"
            )
        return chain

    def _below(self, policy_id: str) -> list[tuple[Policy, list[Policy]]]:
        """Every policy below ``policy_id``, read from the store, each with the
        policies between it and ``policy_id`` (nearest first), at most
        ``MAX_DEPTH`` levels down."""
        found: list[tuple[Policy, list[Policy]]] = []
        level: list[tuple[str, list[Policy]]] = [(policy_id, [])]
        seen = {policy_id}
        for _depth in range(MAX_DEPTH):
            following: list[tuple[str, list[Policy]]] = []
            for parent_id, above in level:
                for sub in self.store.list_sub_policies(parent_id):
                    if sub.id not in seen:
                        seen.add(sub.id)
                        found.append((sub, above))
                        following.append((sub.id, [sub, *above]))
            level = following
        return found

    def _held_scopes(
        self, policy: Policy, attachments: Sequence[Attachment] | None = None
    ) -> list[str | None]:
        """Where a policy's grant is checked: where it is written for, and every
        scope it is attached or invited at."""
        if attachments is None:
            attachments = self.store.list_attachments(policy_id=policy.id)
        return [
            *_written_for(policy.owner_scope),
            *(a.scope for a in attachments),
            *(g.scope for g in self.store.list_pending_grants(policy_id=policy.id)),
        ]

    def _check_unscoped_chain(
        self,
        policy: Policy,
        chain: Sequence[Policy],
        below: Sequence[tuple[Policy, list[Policy]]],
    ) -> None:
        """A policy attached unscoped never gets a chain that names ``${scope}``:
        unresolved there, its Denies would refuse nothing."""
        for held, above in [(policy, []), *below]:
            documents = [p.document for p in [held, *above, policy, *chain]]
            if any(d.uses_scope for d in documents) and any(
                a.scope is None for a in self.store.list_attachments(policy_id=held.id)
            ):
                raise ValueError(
                    f"{held.id} is attached unscoped: its chain may not name ${{scope}}"
                )

    def _check_new_denies(
        self,
        current: Policy,
        updated: Policy,
        chain: Sequence[Policy],
        below: Sequence[tuple[Policy, list[Policy]]],
    ) -> None:
        """A change that gives a policy, or one below it, a chain that denies
        beyond ``${scope}/`` is that policy attached anew where it is attached
        or invited at a scope: only whoever may attach it unscoped there (the
        platform admin) makes it (``_require_attach``)."""
        for held, above in [(updated, []), *below]:
            before = [current] if held is updated else [held, *above, current]
            after = [updated] if held is updated else [held, *above, updated]
            old_chain, _whole = self._chain(before[-1], fresh=True)
            if denies_beyond_scope(
                p.document for p in [*before, *old_chain]
            ) or not denies_beyond_scope(p.document for p in [*after, *chain]):
                continue
            targets = [
                a.principal_id
                for a in self.store.list_attachments(policy_id=held.id)
                if a.scope is not None
            ] + [
                _invitee(g.provider, g.email)
                for g in self.store.list_pending_grants(policy_id=held.id)
            ]
            for principal_id in dict.fromkeys(targets):
                self._require_unscoped_attach(held.id, principal_id)

    def _widens(self, before: PolicyDocument, after: PolicyDocument) -> bool:
        """Whether ``after`` may let through something ``before`` does not: only
        then can a change of a parent widen what the policies below it grant.
        It does when one of its Allows reaches beyond ``before``'s Allows, or when
        one of ``before``'s Denies reaches beyond ``after``'s Denies (a Deny lifted
        or narrowed lets through what it refused). Both are compared as grants
        are, written unscoped and at any scope; unproven is a widening."""

        def allowed(document: PolicyDocument, effect: str) -> list[Statement]:
            return [
                replace(statement, effect="Allow")
                for statement in document.statements
                if statement.effect == effect
            ]

        return self._beyond(
            allowed(before, "Allow"), allowed(after, "Allow")
        ) or self._beyond(allowed(after, "Deny"), allowed(before, "Deny"))

    def _beyond(self, held: list[Statement], given: list[Statement]) -> bool:
        """Whether ``given`` may reach what no statement of ``held`` does, unscoped
        or at any scope; unproven is reaching beyond."""
        if not given:
            return False
        for scope in (None, _ANY_SCOPE):
            side = grants.Side(
                tuple(
                    grants.held_statement(s, scope, principal_id="-", user_id=None)
                    for s in held
                ),
                "",
            )
            if (
                grants.Holdings([side], self._registry).first_uncovered(given, scope)
                is not None
            ):
                return True
        return False

    def _denies_beyond_scope(self, policy: Policy, *, fresh: bool = True) -> bool:
        """Whether a Deny of the policy or of its chain names anything outside
        ``${scope}/``: it refuses beyond the scope it is attached at. Read from
        the store (a write's check), or from the cache (a list's)."""
        chain, _whole = self._chain(policy, fresh=fresh)
        return denies_beyond_scope([policy.document, *(p.document for p in chain)])

    def _uses_scope(self, policy: Policy) -> bool:
        """Whether the policy or a policy of its chain names ``${scope}``, its
        chain read from the store."""
        chain, _whole = self._chain(policy, fresh=True)
        return any(p.document.uses_scope for p in [policy, *chain])

    def _parents(self, policy: Policy) -> list[PolicyDocument] | None:
        """The documents of a policy's chain, nearest first, read from the store;
        None when it cannot be read whole (``_require_held`` then refuses)."""
        chain, whole = self._chain(policy, fresh=True)
        return [p.document for p in chain] if whole else None

    def _require_derivable(self, parent: Policy, owner: str) -> None:
        """Derive only from what you hold: ``parent`` is attached to the caller,
        or to one of their groups, at ``owner`` or above, unless they hold
        ``builtin.platform_admin`` there (unscoped or at the platform). The
        caller is the call's user when there is one, plus an actor that is not
        first-party; a first-party account acting for no user is not checked."""
        ctx = current_call_context()
        if ctx.on_behalf_of is None and self._first_party(ctx.principal):
            return
        callers = [ctx.on_behalf_of or ctx.principal]
        if ctx.on_behalf_of is not None and not self._first_party(ctx.principal):
            callers.append(ctx.principal)
        for caller in callers:
            held = [
                attachment
                for attachment, _group in self._held_attachments(
                    caller, self._resolve(caller)
                )
            ]
            if any(
                a.policy_id == roles.PLATFORM_ADMIN
                and a.scope in (None, PLATFORM_SCOPE)
                for a in held
            ):
                continue
            if any(
                a.policy_id == parent.id and within_owner(_as_owner(a.scope), owner)
                for a in held
            ):
                continue
            who = "you" if caller is callers[0] else (caller.name or caller.id)
            raise PermissionDeniedError(
                "iam:CreatePolicy",
                policy_resource(parent.id, parent.owner_scope),
                message=(
                    "You derive only from a policy attached to you or to one of "
                    f"your groups at {owner} or above: {parent.id} is not"
                    + ("" if who == "you" else f" ({who}, acting for you)")
                ),
            )

    def _find_policy(self, policy_id: str, *, cached: bool = False) -> Policy | None:
        """The policy; through the cache (a read operation's) when ``cached``."""
        if cached:
            return self._cached_policy(policy_id)
        try:
            return self.store.get_policy(policy_id)
        except IAMNotFoundError:
            return None

    def _require_policy(
        self, action: str, policy_id: str, *, cached: bool = False
    ) -> Policy:
        """``action`` on the policy as named at its owner scope. A policy that
        does not exist is named at the platform, so the answer is the same as
        for one the caller may not see. ``cached``: a read, from the cached record."""
        policy = self._find_policy(policy_id, cached=cached)
        self.require(
            action,
            policy_resource(
                policy_id, policy.owner_scope if policy else PLATFORM_SCOPE
            ),
            not_found=lambda: IAMNotFoundError(f"Policy {policy_id} not found"),
        )
        if policy is None:
            raise IAMNotFoundError(f"Policy {policy_id} not found")
        return policy

    def _drop_owned(self, owners: set[str]) -> bool:
        """Delete what deleted containers own: policies with their attachments
        and invitations, and groups with their attachments, members and
        mappings. Whether anything went."""
        ordered = sorted(owners)
        changed = False
        for policy in self._deletion_order(self._all_policies(ordered)):
            for attachment in self.store.list_attachments(policy_id=policy.id):
                self.store.detach(policy.id, attachment.principal_id, attachment.scope)
            for grant in self.store.list_pending_grants(policy_id=policy.id):
                self.store.remove_pending_grant(grant.id)
            self.store.delete_policy(policy.id)
            changed = True
        after: str | None = None
        while True:
            page = self.store.list_principals(
                "group", limit=500, after=after, owner_scopes=ordered
            )
            for group in page.items:
                if group.status != "deleted":
                    self._delete_group(group)
                    changed = True
            if page.next_after is None:
                return changed
            after = page.next_after

    def _deletion_order(self, owned: list[Policy]) -> list[Policy]:
        """``owned``, every sub-policy before its parent, from the store's parent
        links. A cycle among them (concurrent writes) is cut first: they all go.
        A sub-policy owned elsewhere (only a write to the store bypassing IAM
        makes one) is refused before anything changes, so a deletion never
        stops halfway."""
        left = {p.id: p for p in owned}
        children = {i: self.store.list_sub_policies(i) for i in left}
        outside = [
            (i, c) for i, subs in children.items() for c in subs if c.id not in left
        ]
        if outside:
            raise IAMConflictError(
                "Nothing deleted: "
                + ", ".join(
                    f"{c.id}, owned by {c.owner_scope}, is a sub-policy of {i}"
                    for i, c in outside
                )
                + ". Give it another parent first"
            )
        order: list[Policy] = []
        while left:
            ready = [
                p
                for p in left.values()
                if not any(c.id in left for c in children[p.id])
            ]
            if not ready:
                for p in list(left.values()):
                    if p.parent_id in left:
                        left[p.id] = self.store.update_policy(
                            replace(p, parent_id=None), p.revision
                        )
                children = {i: [] for i in left}
                continue
            for p in sorted(ready, key=lambda p: p.id):
                order.append(p)
                del left[p.id]
        return order

    def _all_policies(self, owner_scopes: Sequence[str] | None = None) -> list[Policy]:
        found: list[Policy] = []
        after: str | None = None
        while True:
            page = self.store.list_policies(
                limit=1000, after=after, owner_scopes=owner_scopes
            )
            found += page.items
            if page.next_after is None:
                return found
            after = page.next_after

    # =========================================================================
    # Attachments
    # =========================================================================

    def attach_policy(
        self, policy_id: str, principal_id: str, scope: str | None = None
    ) -> Attachment:
        """Attach a policy to a principal, optionally at a scope. Idempotent.

        Attaching a workspace role keeps the principal's platform companion
        (``builtin.platform.member`` or ``.viewer``) in step.
        """
        if scope is not None:
            self._scope_checked(scope)
        self._require_attach(policy_id, principal_id, scope)
        self._refuse_agent_attachment(policy_id, principal_id)
        return self._attach(policy_id, principal_id, scope)

    def _refuse_agent_attachment(self, policy_id: str, principal_id: str) -> None:
        """An agent's account holds its one managed policy, which IAM attaches;
        nothing else is attached to it, and that policy to nobody else."""
        if agent_accounts.is_agent_policy(policy_id):
            raise IAMConflictError(
                f"{policy_id} is the policy of a work agent's account: IAM keeps it"
            )
        try:
            record = self._get_principal(principal_id)
        except IAMNotFoundError:
            return
        _refuse_agent_account(record)

    def _require_attach(
        self, policy_id: str, principal_id: str, scope: str | None
    ) -> None:
        """``iam:AttachPolicy`` on the attachment, for ``attach_policy``,
        ``create_pending_grant`` and ``bind_idp_group``.

        A policy confined to ``${scope}/`` but not wholly within it (a Deny
        naming anything, which a scope does not narrow) is attached at a scope
        only by whoever may attach it unscoped, the platform admin: a scope's
        admin or owner could otherwise impose that Deny on anyone, in any org.
        One with an Allow outside it is refused to everyone
        (``_check_attachable``)."""
        self.require(
            "iam:AttachPolicy",
            attachment_resource(policy_id, principal_id, scope),
            not_found=lambda: IAMNotFoundError("Policy or principal not found"),
        )
        if scope is None:
            return
        policy = self._find_policy(policy_id)
        if policy is None or not self._denies_beyond_scope(policy):
            return
        if not (
            policy.document.confined_or_given
            if self._membership_group_of(principal_id, scope)
            else policy.document.confined_to_scope
        ):
            return
        self._require_unscoped_attach(policy_id, principal_id)

    def _require_unscoped_attach(
        self, policy_id: str, principal_id: str, message: str | None = None
    ) -> None:
        """``iam:AttachPolicy`` on the unscoped attachment: what attaching, at a
        scope, a policy whose chain denies beyond ``${scope}/`` takes."""
        unscoped = attachment_resource(policy_id, principal_id, None)
        if not self.authorize("iam:AttachPolicy", unscoped).allowed:
            raise PermissionDeniedError(
                "iam:AttachPolicy",
                unscoped,
                message=message
                or (
                    f"{policy_id} denies beyond ${{scope}}, so only whoever may "
                    "attach it unscoped (the platform admin) attaches it at a scope"
                ),
            )

    def _require_lift(
        self,
        policy_id: str,
        grantee: str,
        scope: str | None,
        *,
        restricts_caller: Callable[[], bool],
    ) -> None:
        """What removing a customer policy that holds a Deny takes: the same as
        attaching it there (``iam:AttachPolicy``, and holding what its Allows
        give), and, when it restricts the caller itself, what attaching it
        unscoped takes (the platform admin). Removing it widens what its grantee
        may do, so whoever it was imposed on cannot lift it.

        ``grantee`` is the attachment's principal as its resource names it (a
        user, a group, an invitee). A built-in or managed policy's Denies come
        with its own Allows, which go with it: only ``iam:DetachPolicy``
        decides those. A first-party account acting for no user is not checked.
        """
        policy = self._find_policy(policy_id)
        if policy is None or policy.managed or not self._denies_carried(policy):
            return
        ctx = current_call_context()
        if ctx.on_behalf_of is None and self._first_party(ctx.principal):
            return
        self._require_attach(policy_id, grantee, scope)
        self._require_held(
            policy.document, [scope], policy_id=policy_id, parents=self._parents(policy)
        )
        if restricts_caller():
            self._require_unscoped_attach(
                policy_id,
                grantee,
                f"{policy_id} restricts you: only whoever may attach it unscoped "
                "(the platform admin) removes it",
            )

    def _require_lift_attachments(
        self,
        holder_id: str,
        grantee: str,
        *,
        restricts_caller: Callable[[], bool],
        skip_membership_scope: bool = False,
    ) -> None:
        """``_require_lift`` for each attachment of ``holder_id`` (a group) that
        the change removes from ``grantee`` (a member, or the group itself);
        ``skip_membership_scope``: but those at ``${my workspaces}``."""
        for attachment in self.store.list_attachments(principal_id=holder_id):
            if skip_membership_scope and is_membership_scope(attachment.scope):
                continue
            self._require_lift(
                attachment.policy_id,
                grantee,
                attachment.scope,
                restricts_caller=restricts_caller,
            )

    def _denies_carried(self, policy: Policy) -> set[Statement]:
        """The Denies a customer policy imposes on whoever holds it: its own, and
        those of the customer policies of its chain (a sub-policy's parents),
        which leave with it. A built-in or managed parent's Denies come with its
        own Allows, held through its own attachments: not counted."""
        chain, _whole = self._chain(policy, fresh=True)
        return {
            statement
            for document in (
                policy.document,
                *(p.document for p in chain if not p.managed),
            )
            for statement in document.statements
            if statement.effect == "Deny"
        }

    def _require_keeps_own_denies(self, current: Policy, updated: Policy) -> None:
        """An edit that drops or changes a Deny a customer policy carries (its
        own, or its chain's: a new or no parent) is not made by a principal it
        restricts, unless it may attach the policy unscoped: as for removing it.
        A policy's Denies reach whoever holds it and whoever holds a policy
        below it (a sub-policy, at any depth): attached to them, to a group
        they are in, or waiting for them in an invitation."""
        if current.managed:
            return
        if not self._denies_carried(current) - self._denies_carried(updated):
            return
        ctx = current_call_context()
        if ctx.on_behalf_of is None and self._first_party(ctx.principal):
            return
        for held in (current, *(sub for sub, _above in self._below(current.id))):
            for attachment in self.store.list_attachments(policy_id=held.id):
                if self._caller_is(attachment.principal_id):
                    self._refuse_lifting(current.id, attachment.principal_id)
            for grant in self.store.list_pending_grants(policy_id=held.id):
                if self._invited_caller(grant):
                    self._refuse_lifting(
                        current.id, _invitee(grant.provider, grant.email)
                    )

    def _refuse_lifting(self, policy_id: str, grantee: str) -> None:
        self._require_unscoped_attach(
            policy_id,
            grantee,
            f"{policy_id} restricts you: only whoever may attach it unscoped "
            "(the platform admin) lifts its Denies",
        )

    def _invited_caller(self, grant: PendingGrant) -> bool:
        """Whether ``grant`` invites the caller (its provider and email)."""
        return any(
            record.provider == grant.provider
            and (record.email or "").strip().lower() == grant.email
            for record in self._callers()
        )

    def _is_caller(self, principal_id: str) -> bool:
        """Whether ``principal_id`` is the caller itself (its actor or its user)."""
        return any(principal_id == record.id for record in self._callers())

    def _callers(self) -> list[PrincipalRecord]:
        """The stored principals the current call is made by: its actor, and the
        user it acts for."""
        ctx = current_call_context()
        found: list[PrincipalRecord] = []
        for principal in (ctx.principal, ctx.on_behalf_of):
            if principal is None:
                continue
            record = self._resolve(principal)
            if record is not None:
                found.append(record)
        return found

    def _caller_is(self, principal_id: str) -> bool:
        """Whether ``principal_id`` is the caller, or a group the caller is in
        (stored, or carried in its token)."""
        ctx = current_call_context()
        for principal in (ctx.principal, ctx.on_behalf_of):
            if principal is not None and principal_id in principal.groups:
                return True
        return any(
            principal_id == record.id or principal_id in self.store.groups_of(record.id)
            for record in self._callers()
        )

    def _attach(
        self,
        policy_id: str,
        principal_id: str,
        scope: str | None,
        *,
        held: bool = False,
    ) -> Attachment:
        """``held``: the caller was already found to hold what it grants."""
        policy = self.store.get_policy(policy_id)
        principal = self._get_principal(principal_id)
        if principal.status == "deleted":
            raise IAMConflictError(f"Principal {principal_id} is deleted")
        bound = _bound_target(principal, scope)
        self._check_attachable(policy, scope, bound=bound)
        self._check_receives(principal, scope)
        existing = self._find_attachment(policy_id, principal_id, scope)
        if existing is not None:
            return existing
        if not held:
            self._require_held(
                policy.document,
                self._granted_at(principal, policy, scope),
                policy_id=policy_id,
                parents=self._parents(policy),
            )
            if bound:
                # A bound's given statements grant to the container's members.
                self._require_given_held(policy.document.given, policy_id=policy_id)
        attachment = self.store.attach(
            Attachment(new_id("att"), policy_id, principal_id, scope)
        )
        if policy_id in roles.ROLES:
            self._sync_platform_roles(principal_id)
        self._changed()
        return attachment

    def _granted_at(
        self, principal: PrincipalRecord, policy: Policy, scope: str | None
    ) -> list[str | None]:
        """Where attaching ``policy`` to ``principal`` at ``scope`` grants: the
        scope; at ``${my workspaces}``, each container the principal (a group:
        each of its members) is a member of now, within the owners of the policy
        and of the principal."""
        if not is_membership_scope(scope):
            return [scope]
        members = (
            self.store.list_group_members(principal.id)
            if principal.kind == "group"
            else [principal.id]
        )
        holder = principal.id if principal.kind == "group" else None
        found: set[str] = set()
        for member_id in members:
            memberships = [
                (m.group_id, m.container)
                for m in self.store.memberships_of(member_id)
                if self._active(m.group_id)
            ]
            found.update(
                container
                for container, _group in self._membership_reach(
                    policy.id, holder, memberships, fresh=True
                )
            )
        return [*sorted(found)]

    def _check_attachable(
        self, policy: Policy, scope: str | None, *, bound: bool = False
    ) -> None:
        """``bound``: the attachment is a bound (a membership group of ``scope``
        holding the policy there), which may hold given statements too."""
        if not within_owner(policy.owner_scope, scope):
            self._outside_owner(
                "iam:GetPolicy",
                policy_resource(policy.id, policy.owner_scope),
                f"Policy {policy.id} belongs to {policy.owner_scope}: it is attached "
                "there or below, always at a scope",
            )
        if scope is None and self._uses_scope(policy):
            raise ValueError(
                f"{policy.id} uses ${{scope}}, or its chain does: attach it at a scope"
            )
        if scope is not None and not (
            policy.document.confined_or_given
            if bound
            else policy.document.confined_to_scope
        ):
            # A scope only fills ${scope}: anything else would reach past it,
            # but a bound's given statements, held-checked unscoped.
            raise ValueError(
                f"{policy.id} names resources outside ${{scope}}, and "
                "only a policy confined to its scope is attached at one"
            )

    def _check_receives(self, principal: PrincipalRecord, scope: str | None) -> None:
        """A group owned by a container receives attachments at it or below."""
        if principal.kind == "group" and not within_owner(principal.owner_scope, scope):
            self._outside_owner(
                "iam:GetGroup",
                group_resource(principal.id, principal.owner_scope),
                f"Group {principal.id} belongs to {principal.owner_scope}: it "
                "receives attachments there or below, always at a scope",
            )

    def _outside_owner(self, read: str, name: str, message: str) -> NoReturn:
        """Refuse an attachment beyond its owner: saying why to whoever may read
        the policy or the group, "not found" to anyone else."""
        if self.authorize(read, name).allowed:
            raise ValueError(message)
        raise IAMNotFoundError("Policy or principal not found")

    def detach_policy(
        self, policy_id: str, principal_id: str, scope: str | None = None
    ) -> bool:
        if scope is not None:
            self._scope_checked(scope)
        self.require(
            "iam:DetachPolicy",
            attachment_resource(policy_id, principal_id, scope),
            not_found=lambda: IAMNotFoundError("Attachment not found"),
        )
        self._refuse_agent_attachment(policy_id, principal_id)
        self._require_lift(
            policy_id,
            principal_id,
            scope,
            restricts_caller=lambda: self._caller_is(principal_id),
        )
        self._refuse_builtin_detach(policy_id, principal_id, scope)
        detached = self.store.detach(policy_id, principal_id, scope)
        if detached:
            if policy_id in roles.ROLES:
                self._sync_role_companions(principal_id)
            if scope is not None and not is_membership_scope(scope):
                self._leave_groups_of(
                    principal_id, top_container(as_container(container_of_scope(scope)))
                )
            self._changed()
        return detached

    def list_attachments(
        self, *, principal_id: str | None = None, policy_id: str | None = None
    ) -> list[Attachment]:
        found = self._cached_attachments(principal_id, policy_id)
        allowed = set(
            self.filter(
                "iam:ListAttachments",
                (
                    attachment_resource(a.policy_id, a.principal_id, a.scope)
                    for a in found
                ),
            ).allowed
        )
        return [
            a
            for a in found
            if attachment_resource(a.policy_id, a.principal_id, a.scope) in allowed
        ]

    def _find_attachment(
        self, policy_id: str, principal_id: str, scope: str | None
    ) -> Attachment | None:
        return next(
            (
                a
                for a in self.store.list_attachments(
                    principal_id=principal_id, policy_id=policy_id
                )
                if a.scope == scope
            ),
            None,
        )

    def _sync_role_companions(self, principal_id: str) -> None:
        """After a role left: the platform companion, and the retired companions
        that followed it (``_drop_retired_companions``), from one listing."""
        attachments = self.store.list_attachments(principal_id=principal_id)
        self._sync_platform_roles(principal_id, attachments)
        self._drop_retired_companions(attachments)

    def _sync_platform_roles(
        self, principal_id: str, attachments: Sequence[Attachment] | None = None
    ) -> None:
        """Hold ``builtin.platform.member`` while a member, admin or owner role is
        attached where it brings the companions (``_brings_companions``);
        ``.viewer`` with only viewer roles there."""
        attachments = (
            attachments
            if attachments is not None
            else self.store.list_attachments(principal_id=principal_id)
        )
        if any(
            a.policy_id in roles.ROLES and is_old_scope(a.scope) for a in attachments
        ):
            # A role still at a scope of the old grammar: what it brings is
            # read once the names are rewritten (``rewrite_names``).
            return
        wanted = _platform_companion(attachments, self._brings_companions)
        for companion in (roles.PLATFORM_MEMBER, roles.PLATFORM_VIEWER):
            present = self._find_attachment(companion, principal_id, None) is not None
            if companion == wanted and not present:
                self.store.attach(Attachment(new_id("att"), companion, principal_id))
            elif companion != wanted and present:
                self.store.detach(companion, principal_id, None)

    def _membership_roles_at(self, container: str) -> bool:
        """Whether a built-in role attached at ``${my workspaces}`` applies at
        ``container``: not at one whose type is marked ``no_membership_roles``
        (Nexus's organization)."""
        if container in (PLATFORM_SCOPE, UNRESOLVED) or is_below(container):
            return True
        last = parse_container(as_container(container))[-1]
        found = self._registry.resource_type(last.service, last.type)
        return found is None or not found.no_membership_roles

    def _brings_companions(self, scope: str) -> bool:
        """Whether a role at ``scope`` brings the platform companions: below a
        container, or at a container whose type is marked
        ``platform_companions`` (Nexus's workspace)."""
        if is_below(scope):
            return True
        container = as_container(scope)
        if container in (PLATFORM_SCOPE, UNRESOLVED):
            return False
        last = parse_container(container)[-1]
        found = self._registry.resource_type(last.service, last.type)
        return found is not None and found.platform_companions

    # =========================================================================
    # Grant only what you hold (AGENTS.md, "Grant only what you hold")
    # =========================================================================

    def grantable(
        self, scope: str, *, parent: str | None = None, derive: bool = False
    ) -> list[GrantableCatalog]:
        """What the caller may grant at ``scope``: per catalog, the actions they
        hold there and the resource patterns they hold them on, minus their
        Denies. About the caller only, like ``explain`` of oneself, it needs no
        ``iam:*`` action. With ``parent``, what a sub-policy of it owned at
        ``scope`` may grant: within the parent's chain (``_grantable_chain``);
        with ``derive``, for a new one, refused as ``create_policy`` would.
        At ``${my workspaces}``, what the caller holds at every container
        (``_grantable_anywhere``)."""
        validate_scope(scope)
        if is_membership_scope(scope):
            if parent is not None:
                raise ValueError(
                    f"A sub-policy is owned by a container, not {MY_CONTAINERS_SCOPE}"
                )
            return self._grantable_anywhere()
        # The parent first: a refused one costs no holdings.
        chain = self._grantable_chain(parent, scope, derive=derive) if parent else None
        holdings = self._holdings(current_call_context(), scope)
        if chain is None:
            return holdings.grantable(scope)
        return holdings.grantable(scope, parents=chain)

    def _grantable_anywhere(self) -> list[GrantableCatalog]:
        """What the caller may grant at ``${my workspaces}``, which may reach any
        container: per catalog, each action and the patterns a role writes for
        it (``${scope}/<service>:<type>/*``, and ``${scope}`` for a container
        type) that the caller holds below every container (``names.EVERYWHERE``),
        as ``_require_held`` checks such an attachment of a policy whose holder's
        containers are not known. It may say less than the caller holds, never
        more; each action is proven within a budget of its own
        (``grants.CALL_BUDGET``): past it, that action's patterns are left out."""
        holdings = self._holdings(current_call_context(), EVERYWHERE)
        found: list[GrantableCatalog] = []
        for catalog in self._registry.all():
            actions: list[GrantableAction] = []
            for spec in catalog.actions:
                action = catalog.qualified(spec.name)
                candidates: list[str] = []
                for type_name in spec.resource_types:
                    declared = catalog.resource_type(type_name)
                    if declared is None or declared.placement == "platform":
                        continue  # a scope never reaches what the platform holds
                    if declared.container and "${scope}" not in candidates:
                        candidates.append("${scope}")
                    candidates.append(f"${{scope}}/{catalog.service}:{type_name}/*")
                with grants.budget(own=True):
                    kept = tuple(
                        pattern
                        for pattern in candidates
                        if holdings.first_uncovered(
                            [Statement("Allow", (action,), (pattern,))], EVERYWHERE
                        )
                        is None
                    )
                if kept:
                    actions.append(GrantableAction(action, kept))
            if actions:
                found.append(GrantableCatalog(catalog.service, tuple(actions)))
        return found

    def _grantable_chain(
        self, parent_id: str, scope: str, *, derive: bool
    ) -> list[tuple[Statement, ...]]:
        """The statements of the chain a sub-policy of ``parent_id`` owned at
        ``scope`` would have, nearest first.

        With ``derive`` (a new sub-policy), ``_new_chain``'s verdict: a parent
        the caller may derive from there, the owner within the parent's, the
        chain not too deep; its refusal is kept. Without (an existing one being
        edited), a parent the caller may derive from or read (``iam:GetPolicy``):
        what it allows is said to no one else. One that does not exist is not
        found, as one the caller may not read."""
        owner = as_container(container_of_scope(scope))
        if derive:
            # No policy is being made yet: its id is none of the chain's.
            return [
                p.document.statements
                for p in self._new_chain("", owner, parent_id, height=1)
            ]
        parent = self._load_policy(parent_id)
        if parent is None:
            self._require_policy("iam:GetPolicy", parent_id)  # refused, or not found
            raise IAMNotFoundError(f"Policy {parent_id} not found")
        try:
            self._require_derivable(parent, owner)
        except PermissionDeniedError:
            if not (
                self.authorize(
                    "iam:GetPolicy", policy_resource(parent.id, parent.owner_scope)
                ).allowed
                or self._edits_sub_policy_of(parent.id, owner)
            ):
                raise
        above, whole = self._chain(parent, fresh=True)
        if not whole:
            raise IAMConflictError(
                f"The chain of parents of {parent.id} cannot be read whole (a "
                f"parent missing, a cycle or deeper than {MAX_DEPTH} policies)"
            )
        return [p.document.statements for p in (parent, *above)]

    def _require_within_chain(
        self,
        document: PolicyDocument,
        owner: str,
        chain: Sequence[Policy],
        *,
        previous: PolicyDocument | None = None,
    ) -> None:
        """A sub-policy names nothing its chain allows nowhere, which it would grant
        silently not at all ("Sub-policies"): an action written out (no wildcard)
        that a policy of the chain allows on nothing, or a resource written out
        (no wildcard once ``${scope}`` is its owner) that a policy of the chain
        allows for none of the statement's actions. Refused (``ValueError``),
        naming it and that policy. Only what is certain is refused: a pattern of
        the chain naming another variable, or wildcards on both sides, count as
        allowing. Attached below its owner, the sub-policy and its chain read
        ``${scope}`` at each container under it (the evaluator's ``_scopes``):
        two patterns written from ``${scope}`` meet at the owner exactly when
        they meet there, and a pattern of the chain that names no ``${scope}``
        counts as allowing a resource written from it when it may name that
        resource at some container under the owner (``grants.overlaps``). A first-party account writing for no user is not checked (the
        moves of an upgrade). With ``previous`` (an update of the document), only
        what the edit adds: an action or a resource no Allow of ``previous`` wrote,
        so a name its parent stopped allowing since never blocks an edit. A
        resource naming an encoded NUL (``%00``) names nothing that exists, the way
        a policy allows nothing (``Nothing``): never checked, nor the actions of a
        statement that names only such resources."""
        if not chain:
            return
        ctx = current_call_context()
        if ctx.on_behalf_of is None and self._first_party(ctx.principal):
            return
        values: dict[str, str | None] = {
            "scope": owner if owner != PLATFORM_SCOPE else None
        }
        levels = [
            (policy, [s for s in policy.document.statements if s.effect == "Allow"])
            for policy in chain
        ]

        def action_meets(held: str, written: str) -> bool:
            if has_wildcard(held) and has_wildcard(written):
                return True
            return matches(held, written) or matches(written, held)

        def resource_meets(held: str, name: str, rest: str | None) -> bool:
            bound = substitute(held, values)
            if bound is None or variables(bound):
                return True  # another variable, or ${scope} unknown: may allow it
            if matches(bound, name):
                return True
            if rest is None or "${scope}" in held or owner == PLATFORM_SCOPE:
                return False
            # Below the owner, ``rest`` is named at each container under it too:
            # among the names of its type that can exist (a `*` there crosses
            # container steps only).
            try:
                return grants.overlaps(bound, [f"{owner}/*/{rest}"], universe_of(name))
            except grants.Exhausted:
                return True

        def universe_of(name: str) -> grants.Universe:
            try:
                parsed = parse_resource_name(name)
            except ValueError:
                return grants.EVERYTHING
            catalog = self._registry.get(parsed.service)
            declared = (
                catalog.resource_type(parsed.type) if catalog is not None else None
            )
            return grants.universe(
                parsed.service,
                parsed.type,
                self._registry.container_types(),
                declared.parents if declared else (),
            )

        kept_actions: set[str] = set()
        kept_resources: set[str] = set()
        for old in previous.statements if previous is not None else ():
            if old.effect == "Allow":
                kept_actions.update(old.actions)
                kept_resources.update(old.resources)

        def names_nothing(pattern: str) -> bool:
            return "%00" in pattern

        for index, statement in enumerate(document.statements):
            if statement.effect != "Allow" or all(
                names_nothing(r) for r in statement.resources
            ):
                continue
            if owner != PLATFORM_SCOPE and is_given(statement):
                continue  # a bound's grant outside it: no chain bounds it
            where = f"statements[{index}]" + (
                f" ({statement.sid})" if statement.sid else ""
            )
            for action in statement.actions:
                if has_wildcard(action) or action in kept_actions:
                    continue
                for policy, allows in levels:
                    if not any(
                        action_meets(a, action) for s in allows for a in s.actions
                    ):
                        raise ValueError(
                            f"{where} allows {action}, which {policy.id} "
                            f"({policy.name}), above it, allows on nothing: it would "
                            "grant nothing"
                        )
            for pattern in statement.resources:
                if pattern in kept_resources or names_nothing(pattern):
                    continue
                name = substitute(pattern, values)
                if name is None or has_wildcard(name) or variables(name):
                    continue
                rest = (
                    pattern.removeprefix(SCOPE_PREFIX)
                    if pattern.startswith(SCOPE_PREFIX)
                    else None
                )
                for policy, allows in levels:
                    if not any(
                        action_meets(a, action) and resource_meets(r, name, rest)
                        for s in allows
                        for a in s.actions
                        for action in statement.actions
                        for r in s.resources
                    ):
                        raise ValueError(
                            f"{where} allows {name}, which {policy.id} ({policy.name}), "
                            f"above it, does not allow for {', '.join(statement.actions)}: "
                            "it would grant nothing"
                        )

    def _edits_sub_policy_of(self, parent_id: str, owner: str) -> bool:
        """Whether the caller may update a sub-policy of ``parent_id`` owned by
        ``owner``: its editor is offered what it may hold there, within the
        chain (met with what the caller holds, so nothing of the parent beyond
        that is said)."""
        return any(
            sub.owner_scope == owner
            and self.authorize(
                "iam:UpdatePolicy", policy_resource(sub.id, sub.owner_scope)
            ).allowed
            for sub in self.store.list_sub_policies(parent_id)
        )

    def _require_held(
        self,
        document: PolicyDocument,
        scopes: Iterable[str | None],
        *,
        policy_id: str,
        parents: Sequence[PolicyDocument] | None = (),
        exempt_first_party: bool = True,
    ) -> None:
        """``GrantNotHeldError`` unless the caller holds, at each scope, what
        ``document`` allows there, within ``parents`` for a sub-policy (its
        chain, nearest first; None: a chain that cannot be read whole, refused
        with ``IAMConflictError``). A write a first-party account (``engine``, ``api``)
        makes for no user is its own: the route or the boot step that made it
        authorized what it stands for (``exempt_first_party=False``: not even
        that, a view of a person being no write of its own)."""
        ctx = current_call_context()
        if (
            exempt_first_party
            and ctx.on_behalf_of is None
            and self._first_party(ctx.principal)
        ):
            return
        if parents is None:
            # Unchecked, it would grant what nobody was checked for once the
            # chain is whole again.
            raise IAMConflictError(
                f"The chain of parents of {policy_id} cannot be read whole (a "
                "parent missing, a cycle or deeper than "
                f"{MAX_DEPTH}): give it a parent that exists first"
            )
        chain = [p.statements for p in parents]
        # ``${my workspaces}`` may reach any container: held there means held at
        # every one (a caller that knows the containers passes them instead).
        scopes = [EVERYWHERE if is_membership_scope(s) else s for s in scopes]
        with grants.budget():  # one budget for every scope
            for scope in dict.fromkeys(scopes):
                holdings = self._holdings(ctx, scope)
                found = holdings.first_uncovered(
                    document.statements, scope, parents=chain
                )
                if found is not None:
                    raise GrantNotHeldError(
                        found.action,
                        found.resource,
                        policy_id=policy_id,
                        statement=found.statement,
                        sid=found.sid,
                        scope=scope,
                        reason=found.reason,
                    )

    def _require_given_held(
        self, given: Sequence[tuple[int, Statement]], *, policy_id: str
    ) -> None:
        """``GrantNotHeldError`` unless the caller holds, unscoped and with no
        chain, every given statement of ``given`` (index in its document,
        statement): a bound gives them to the container's members wherever
        they name, bounded by nothing. What the caller was only given counts
        for nothing (``_held_side``). A write a first-party account makes for
        no user is its own, as for ``_require_held``."""
        if not given:
            return
        ctx = current_call_context()
        if ctx.on_behalf_of is None and self._first_party(ctx.principal):
            return
        with grants.budget():
            found = self._holdings(ctx).first_uncovered(
                [statement for _index, statement in given], None
            )
        if found is not None:
            raise GrantNotHeldError(
                found.action,
                found.resource,
                policy_id=policy_id,
                statement=given[found.statement][0],
                sid=found.sid,
                scope=None,
                reason=found.reason,
            )

    def _given_added(
        self, before: PolicyDocument, after: PolicyDocument
    ) -> list[tuple[int, Statement]]:
        """The given statements of ``after`` that give something ``before``'s did
        not: each resource, with the statement's actions, that ``before``'s given
        statements do not cover (unproven is added). Narrowing adds nothing."""
        previous = [statement for _index, statement in before.given]
        holdings = grants.Holdings(
            [
                grants.Side(
                    tuple(
                        grants.held_statement(s, None, principal_id="-", user_id=None)
                        for s in previous
                    ),
                    "",
                )
            ],
            self._registry,
        )
        added: list[tuple[int, Statement]] = []
        with grants.budget():
            for index, statement in after.given:
                for resource in statement.resources:
                    single = replace(statement, resources=(resource,))
                    if (
                        not previous
                        or holdings.first_uncovered([single], None) is not None
                    ):
                        added.append((index, single))
        return added

    def _holdings(self, ctx: CallContext, scope: str | None = None) -> grants.Holdings:
        """What decides for the caller, side by side: the user a call acts for
        (never the first-party account acting, whose statements would stand in
        for the user's), an actor that is not first-party, the credential's
        narrowing."""
        actor = ctx.principal
        user_id = ctx.user.id if ctx.user is not None else None
        sides: list[grants.Side] = []
        if ctx.on_behalf_of is not None:
            sides.append(
                self._held_side(ctx, "user", user_id, "you do not hold it there")
            )
            if not self._first_party(actor):
                sides.append(
                    self._held_side(
                        ctx,
                        "actor",
                        user_id,
                        f"{actor.name or actor.id}, acting for you, does not hold it there",
                    )
                )
        else:
            sides.append(
                self._held_side(ctx, "actor", user_id, "you do not hold it there")
            )
        if ctx.scope is not None:
            narrowing = tuple(
                grants.held_statement(
                    statement, None, principal_id=actor.id, user_id=user_id
                )
                for statement in token_statements(ctx)
            )
            sides.append(
                grants.Side(narrowing, "the scope of your credential does not allow it")
            )
        return grants.Holdings(sides, self._registry)

    def _held_side(
        self,
        ctx: CallContext,
        side: Literal["actor", "user"],
        user_id: str | None,
        lacks: str,
    ) -> grants.Side:
        subject = self.subject(ctx, side)
        if subject is None:
            return grants.Side((), lacks, active=False)
        return grants.Side(
            tuple(
                grants.held_statement(
                    statement,
                    effective.scope,
                    principal_id=subject.principal_id,
                    user_id=user_id,
                    policy_id=effective.policy_id,
                )
                for effective in subject.statements
                # What was given to a container's members is not theirs to give.
                if not effective.given
                for statement in _unbounded(effective)
            ),
            lacks,
            active=subject.status == "active",
        )

    def _first_party(self, principal: CallPrincipal) -> bool:
        if principal.kind != "service_account":
            return False
        record = self._resolve(principal)
        return record is not None and record.name in FIRST_PARTY_ACCOUNTS

    # =========================================================================
    # Viewing as a principal (AGENTS.md, "Viewing as a principal")
    # =========================================================================

    def view_as_verdict(
        self, principal_id: str, container: str, groups: Iterable[str] = ()
    ) -> ViewAsVerdict:
        """Whether the caller may view as the person ``principal_id`` in
        ``container``: allowed, or the reason, with its code.

        The caller needs ``iam:ViewAs`` on ``<container>/iam:view_as/<person>``,
        and the person must hold no more than the caller there: every attachment
        that counts at the container, for the person or for one of their groups
        (their stored groups, and ``groups``, the ids of the identity provider's
        groups they carry), is checked as ``attach_policy`` checks a grant. In
        process only, like ``link_user``."""
        try:
            resource = view_as_resource(principal_id, container)
        except ValueError:
            return self._view_refused(
                "unknown_container",
                f"{container!r} is not a container: a view is of one container",
                "",
            )

        def refuse(code: str, message: str) -> ViewAsVerdict:
            return self._view_refused(code, message, resource)

        if not self.authorize("iam:ViewAs", resource).allowed:
            return refuse(
                "not_allowed",
                f"You may not view as {principal_id} in {container}: it needs "
                f"iam:ViewAs on {resource}",
            )
        if container == PLATFORM_SCOPE or self._known_container(container) != container:
            return refuse(
                "unknown_container",
                f"{container} is not a container of this installation: a view is "
                "of one workspace",
            )
        try:
            person = self._get_principal(principal_id)
        except IAMNotFoundError:
            return refuse("unknown_person", f"Principal {principal_id} not found")
        label = _principal_label(person)
        ctx = current_call_context()
        viewer = ctx.on_behalf_of or ctx.principal
        record = self._resolve(viewer)
        if person.id in (viewer.id, record.id if record is not None else None):
            return refuse("self", "You cannot view as yourself")
        if person.kind != "user":
            kind = "a group" if person.kind == "group" else "a service account"
            return refuse("not_a_user", f"{label} is {kind}: a view is of a person")
        if person.status != "active":
            return refuse("inactive", f"{label} is {person.status}")
        held = self._held_by(person, groups)
        if any(a.policy_id == roles.PLATFORM_ADMIN for a, _ in held):
            return refuse(
                "platform_admin",
                f"{label} holds {roles.PLATFORM_ADMIN}: nobody views as the "
                "platform admin, another platform admin included",
            )
        counted = [
            (attachment, via)
            for attachment, via in held
            if _reaches(attachment.scope, container)
        ]
        if not counted:
            return refuse("nothing_held", f"{label} holds nothing in {container}")
        # Held further than it counts as held there: a policy attached at a
        # container above (not below it) whose patterns can name something inside
        # this one (``${scope}/*``) gives the person that too.
        checked = [
            (attachment, via)
            for attachment, via in held
            if _reaches(attachment.scope, container)
            or self._reaches_inside(attachment, container)
        ]
        problem = self._first_not_held(person, label, checked)
        if problem is not None:
            return refuse("holds_more", problem)
        return ViewAsVerdict(True, resource=resource)

    @staticmethod
    def _view_refused(code: str, message: str, resource: str) -> ViewAsVerdict:
        return ViewAsVerdict(False, code, message, resource)

    def _held_by(
        self, person: PrincipalRecord, groups: Iterable[str]
    ) -> list[tuple[Attachment, str | None]]:
        """What the person holds, wherever attached: their own attachments and
        each active group's, stored or carried (``groups``), but IAM's companions
        of their roles (``_companions``, kept per holder as the role sync keeps
        them) and ``builtin.self``, which every user holds."""
        holder = CallPrincipal(id=person.id, kind="user", groups=frozenset(groups))
        found = self._held_attachments(holder, person)
        by_holder: dict[str, list[Attachment]] = {}
        for attachment, _via in found:
            by_holder.setdefault(attachment.principal_id, []).append(attachment)
        companions = {
            holder_id: self._companions(attachments)
            for holder_id, attachments in by_holder.items()
        }
        kept = [
            (attachment, via)
            for attachment, via in found
            if attachment.policy_id != roles.SELF
            and (attachment.policy_id, attachment.scope)
            not in companions[attachment.principal_id]
        ]
        # One at ${my workspaces} is held at each of the person's containers.
        memberships = self._memberships(holder, person)
        expanded: list[tuple[Attachment, str | None]] = []
        for attachment, via in kept:
            if not is_membership_scope(attachment.scope):
                expanded.append((attachment, via))
                continue
            expanded += [
                (replace(attachment, scope=container), via)
                for container, _group in self._membership_reach(
                    attachment.policy_id, via, memberships, fresh=True
                )
            ]
        return expanded

    def _first_not_held(
        self,
        person: PrincipalRecord,
        label: str,
        attachments: Sequence[tuple[Attachment, str | None]],
    ) -> str | None:
        """The first attachment the caller does not hold, as a message naming the
        policy, where it is attached and the group it came through: each policy
        at its attachment's scope and within its chain, as ``attach_policy``
        checks a grant, the budget of "Grant only what you hold" shared by all."""
        ordered = sorted(
            attachments,
            key=lambda item: (
                item[1] or "",
                item[0].policy_id,
                item[0].scope or "",
            ),
        )
        with grants.budget():
            for attachment, via in ordered:
                policy = self._load_policy(attachment.policy_id)
                if policy is None:
                    continue
                what = (
                    f"{label} holds {_policy_label(policy)}, attached "
                    f"{_attached(attachment.scope)}{self._through(via)}, "
                    "which you do not hold"
                )
                if is_old_scope(attachment.scope):
                    return (
                        f"{what}: its scope is of the grammar before container "
                        "paths, so it is not proven"
                    )
                try:
                    self._require_held(
                        policy.document,
                        [attachment.scope],
                        policy_id=policy.id,
                        parents=self._parents(policy),
                        exempt_first_party=False,
                    )
                except GrantNotHeldError as error:
                    return (
                        f"{what}: it allows {error.action} on {error.resource}, "
                        f"and {error.reason}"
                    )
                except IAMConflictError as error:
                    return f"{what}: {error}"
        return None

    def _reaches_inside(self, attachment: Attachment, container: str) -> bool:
        """Whether an attachment at a container above ``container``, not below
        it, may name something inside it: some Allow pattern of its policy, its
        ``${scope}`` filled and its other variables free, shares a name with
        ``<container>/*`` among those of its actions (``${scope}/*``,
        ``${scope}/*/<type>/x``). A role stays at its level and never does. Not
        proven is yes."""
        scope = attachment.scope
        if (
            scope is None
            or scope == PLATFORM_SCOPE
            or is_below(scope)
            or scope == container
            or not within(container, scope)
        ):
            return False
        policy = self._load_policy(attachment.policy_id)
        if policy is None:
            return False
        inside = f"{container}/*"
        holdings = grants.Holdings((), self._registry)
        with grants.budget():
            for raw in policy.document.statements:
                if raw.effect != "Allow":
                    continue
                statement = within_scope(raw)
                if statement is None:
                    continue
                for pattern in statement.resources:
                    bound = substitute(
                        _FREE_VARIABLE.sub("*", pattern), {"scope": scope}
                    )
                    if bound is not None and holdings.may_name(
                        statement.actions, bound, inside
                    ):
                        return True
        return False

    def _through(self, group_id: str | None) -> str:
        if group_id is None:
            return ""
        group = self._find_group(group_id)
        name = group.name if group is not None and group.name else group_id
        return f", through the group {name} ({group_id})"

    # =========================================================================
    # Companions: what IAM keeps in step with the roles.
    # =========================================================================

    def _companions(
        self, attachments: Sequence[Attachment]
    ) -> set[tuple[str, str | None]]:
        """The (policy, scope) of ``attachments`` IAM's role sync keeps there:
        the platform companion their roles bring, and a retired policy an older
        version attached beside a role (until it is moved and retired: it
        follows the role, ``_drop_retired_companions``). A platform policy
        attached by hand is not one of them."""
        found: set[tuple[str, str | None]] = set(_retired_companions(attachments))
        platform = _platform_companion(attachments, self._brings_companions)
        if platform is not None:
            found.add((platform, None))
        return found

    # =========================================================================
    # Invitations and IdP group bindings
    # =========================================================================

    def create_pending_grant(
        self, provider: str, email: str, policy_id: str, scope: str | None = None
    ) -> PendingGrant:
        """Attach ``policy_id`` at ``scope`` to whoever first signs in through
        ``provider`` with ``email`` verified.

        Authorized exactly as attaching it to a user would be: the invitee is
        named in the attachment's resource, so a workspace admin can invite to
        that workspace and no further, and the owner rules of the roles hold.
        """
        provider, email = _grantee(provider, email)
        if scope is not None:
            self._scope_checked(scope)
            _refuse_membership_scope(scope, "An invitation")
        self._require_attach(policy_id, _invitee(provider, email), scope)
        policy = self.store.get_policy(policy_id)
        self._check_attachable(policy, scope)
        existing = next(
            (
                g
                for g in self.store.list_pending_grants(
                    provider=provider, email=email, policy_id=policy_id
                )
                if g.scope == scope
            ),
            None,
        )
        if existing is not None:
            return existing
        self._require_held(
            policy.document, [scope], policy_id=policy_id, parents=self._parents(policy)
        )
        try:
            grant = self.store.add_pending_grant(
                PendingGrant(
                    new_id("pgr"),
                    provider,
                    email,
                    policy_id,
                    scope,
                    created_by=self.current_user_or_actor(),
                )
            )
        except IAMConflictError:
            # The same invitation, made at the same time.
            return next(
                g
                for g in self.store.list_pending_grants(
                    provider=provider, email=email, policy_id=policy_id
                )
                if g.scope == scope
            )
        self._changed()
        return grant

    def list_pending_grants(
        self,
        *,
        provider: str | None = None,
        email: str | None = None,
        policy_id: str | None = None,
    ) -> list[PendingGrant]:
        if email is not None:
            email = email.strip().lower()
        found = self.store.list_pending_grants(
            provider=provider, email=email, policy_id=policy_id
        )
        allowed = set(
            self.filter(
                "iam:ListAttachments", (_grant_resource(g) for g in found)
            ).allowed
        )
        return [g for g in found if _grant_resource(g) in allowed]

    def revoke_pending_grant(self, grant_id: str) -> bool:
        grant = self.store.get_pending_grant(grant_id)
        if grant is None:
            return False
        self.require(
            "iam:DetachPolicy",
            _grant_resource(grant),
            not_found=lambda: IAMNotFoundError("Pending grant not found"),
        )
        self._require_lift(
            grant.policy_id,
            _invitee(grant.provider, grant.email),
            grant.scope,
            restricts_caller=lambda: self._invited_caller(grant),
        )
        removed = self.store.remove_pending_grant(grant_id)
        if removed:
            self._changed()
        return removed

    def claim_pending_grants(self, principal_id: str) -> list[Attachment]:
        """The grants the user's provider and verified email were invited with.

        Never by a supplied email: the user's own record says which provider
        vouched for which address, so a grant reaches that person on that
        provider only, and nobody who merely typed the address.
        """
        self.require(
            "iam:ClaimPendingGrants",
            principal_resource(principal_id),
            not_found=lambda: IAMNotFoundError(f"Principal {principal_id} not found"),
        )
        user = self._get_principal(principal_id)
        if (
            user.kind != "user"
            or user.status != "active"
            or not user.email_verified
            or not user.email
            or not user.provider
        ):
            return []
        email = user.email.strip().lower()
        # Every sign-in asks: the common answer (no invitation for this person)
        # costs one read of the revision, the index of who has pending grants
        # being rebuilt only when the store changed.
        if (user.provider, email) not in self._pending_keys():
            return []
        claimed: list[Attachment] = []
        for grant in self.store.list_pending_grants(
            provider=user.provider, email=email
        ):
            attachment = self.store.claim_pending_grant(
                grant.id, principal_id, new_id("att")
            )
            if attachment is None:
                continue  # another sign-in of this user claimed it first
            claimed.append(attachment)
        if any(a.policy_id in roles.ROLES for a in claimed):
            # The roles' companions, as for attached ones: once for them all.
            self._sync_platform_roles(principal_id)
        if claimed:
            self._changed()
        return claimed

    def _pending_keys(self) -> frozenset[tuple[str, str]]:
        revision = self.store.revision()
        held = self._pending_index
        if held is None or held[0] != revision:
            held = (
                revision,
                frozenset(
                    (g.provider, g.email) for g in self.store.list_pending_grants()
                ),
            )
            self._pending_index = held
        return held[1]

    def bind_idp_group(
        self, provider: str, claim_value: str, policy_id: str, scope: str | None = None
    ) -> IdpBinding:
        """Give the members of ``provider``'s group ``claim_value`` the policy at
        ``scope``. The ABI group that carries it is created and mapped here, as
        part of the one operation the caller was authorized for: attaching that
        policy at that scope, which is all the binding can ever grant."""
        provider, claim_value = _grantee(provider, claim_value, email=False)
        if scope is not None:
            validate_scope(scope)
            _refuse_membership_scope(scope, "An IdP group binding")
        self._require_attach(policy_id, _bound_group(provider, claim_value), scope)
        policy = self.store.get_policy(policy_id)
        self._check_attachable(policy, scope)
        group = self._find_binding_group(provider, claim_value, scope)
        if group is None or self._find_attachment(policy_id, group.id, scope) is None:
            # Re-binding what is bound grants nothing new. Otherwise, before the
            # group is made: a refused binding leaves nothing behind.
            self._require_held(
                policy.document,
                [scope],
                policy_id=policy_id,
                parents=self._parents(policy),
            )
            group = self._binding_group(provider, claim_value, scope)
        attachment = self._attach(policy_id, group.id, scope, held=True)
        return IdpBinding(
            provider, claim_value, group.id, policy_id, scope, attachment.id
        )

    def _binding_group(
        self, provider: str, claim_value: str, scope: str | None
    ) -> PrincipalRecord:
        """The group of a claim value for the top container of ``scope`` (the
        platform's for a platform or unscoped binding), made when there is none:
        it belongs to that container, so it holds attachments within it only."""
        found = self._find_binding_group(provider, claim_value, scope)
        if found is not None:
            return found
        owner = _binding_owner(scope)
        name = _bound_group(provider, claim_value)
        group = self.store.create_principal(
            PrincipalRecord(
                id=new_id("grp"), kind="group", name=name, owner_scope=owner
            )
        )
        self.store.map_idp_group(GroupMapping(provider, claim_value, group.id))
        self._changed()
        return group

    def _find_binding_group(
        self, provider: str, claim_value: str, scope: str | None
    ) -> PrincipalRecord | None:
        owner = _binding_owner(scope)
        for group_id in self._binding_groups(provider, claim_value):
            record = self.store.get_principal(group_id)
            if record.owner_scope == owner:
                return record
        return None

    def unbind_idp_group(
        self, provider: str, claim_value: str, policy_id: str, scope: str | None = None
    ) -> bool:
        provider, claim_value = _grantee(provider, claim_value, email=False)
        if scope is not None:
            validate_scope(scope)
        self._require_detach_binding(policy_id, provider, claim_value, scope)
        bound = self._binding_groups(provider, claim_value)
        self._require_lift(
            policy_id,
            _bound_group(provider, claim_value),
            scope,
            restricts_caller=lambda: any(self._caller_is(g) for g in bound),
        )
        # Only the groups bindings made: the caller was authorized for these, not
        # for a hand-made group that maps the same claim.
        removed = False
        for group_id in self._binding_groups(provider, claim_value):
            if self.store.detach(policy_id, group_id, scope):
                self._sync_role_companions(group_id)
                removed = True
        if removed:
            self._changed()
        return removed

    def _binding_groups(self, provider: str, claim_value: str) -> list[str]:
        name = _bound_group(provider, claim_value)
        found: list[str] = []
        for group_id in self.store.resolve_idp_groups(provider, [claim_value]):
            record = self.store.get_principal(group_id)
            if (
                record.kind == "group"
                and record.status == "active"
                and record.name == name
            ):
                found.append(group_id)
        return found

    def _require_detach_binding(
        self, policy_id: str, provider: str, claim_value: str, scope: str | None
    ) -> None:
        self.require(
            "iam:DetachPolicy",
            attachment_resource(policy_id, _bound_group(provider, claim_value), scope),
            not_found=lambda: IAMNotFoundError("Binding not found"),
        )

    def list_idp_bindings(
        self, *, provider: str | None = None, policy_id: str | None = None
    ) -> list[IdpBinding]:
        found: list[IdpBinding] = []
        after: str | None = None
        while True:
            page = self.store.list_principals("group", limit=500, after=after)
            for group in page.items:
                # Only the groups bindings made (hand-made groups that map a claim
                # are managed as groups). Following up: a store query for them,
                # instead of one read of the mappings per group.
                if group.status != "active" or not (group.name or "").startswith(
                    "idp:"
                ):
                    continue
                mappings = [
                    m
                    for m in self.store.list_idp_group_mappings(group.id)
                    if provider in (None, m.provider)
                    and group.name == _bound_group(m.provider, m.claim_value)
                ]
                if not mappings:
                    continue
                for attachment in self.store.list_attachments(
                    principal_id=group.id, policy_id=policy_id
                ):
                    if attachment.scope is None and attachment.policy_id in (
                        roles.PLATFORM_MEMBER,
                        roles.PLATFORM_VIEWER,
                    ):
                        continue  # IAM's companions of the roles, not bindings
                    found += [
                        IdpBinding(
                            m.provider,
                            m.claim_value,
                            group.id,
                            attachment.policy_id,
                            attachment.scope,
                            attachment.id,
                        )
                        for m in mappings
                    ]
            if page.next_after is None:
                break
            after = page.next_after
        allowed = set(
            self.filter(
                "iam:ListAttachments",
                (attachment_resource(b.policy_id, b.group_id, b.scope) for b in found),
            ).allowed
        )
        return [
            b
            for b in found
            if attachment_resource(b.policy_id, b.group_id, b.scope) in allowed
        ]

    # =========================================================================
    # Tokens: the engine signs, everyone verifies with the JWKS.
    # =========================================================================

    def jwks(self) -> dict[str, Any]:
        """The public signing keys and the issuer. Public: no action needed."""
        return self.tokens.jwks()

    def verifier(self, audiences: Iterable[str] = KERNEL_AUDIENCES) -> JWKSVerifier:
        """A verifier reading this process's JWKS, with no NATS hop. By default
        it accepts what every kernel endpoint does: a service's own token and a
        module's delegation for a user. It refuses what was revoked."""
        return JWKSVerifier(self.jwks, audiences=audiences, revoked=self.token_revoked)

    def token_revoked(self, claims: TokenClaims) -> bool:
        """Whether ``revoke_tokens`` cut this token off: it was issued at or
        before the floor of its subject or of its actor. The issue instant is
        ``abi_iat_us``; a token without it (signed by an older engine) is
        judged by its whole-second ``iat``."""
        issued_at_us = (
            claims.issued_at_us
            if claims.issued_at_us is not None
            else claims.issued_at * 1_000_000
        )
        return any(
            self._revoked_since(principal_id, issued_at_us)
            for principal_id in (claims.subject, claims.actor)
            if principal_id
        )

    def revoked_since(self, principal_id: str, issued_at: float) -> bool:
        """Whether ``revoke_tokens`` cut off what was issued to or for
        ``principal_id`` (the id a call names it by) at ``issued_at`` (seconds
        since the epoch, to the microsecond): for the sessions a service signs
        itself, and the delegations a token source keeps."""
        return self._revoked_since(principal_id, seconds_us(issued_at))

    def _revoked_since(self, principal_id: str, issued_at_us: int) -> bool:
        """Whether an instant (whole microseconds) is at or before the floor of
        ``principal_id``: a tie is refused."""
        floor = self._token_floors().get(principal_id)
        return floor is not None and issued_at_us <= epoch_us(floor)

    def _token_floors(self) -> dict[str, datetime]:
        return self._floors.get("floors", self._load_floors)

    def _load_floors(self) -> dict[str, datetime]:
        """Floors by the id calls name a principal by: its own, and for a user
        of the old Nexus login not yet linked, the Nexus id its tokens carry.
        One store read; where two names meet, the later floor holds."""
        floors: dict[str, datetime] = {}

        def hold(name: str, floor: datetime) -> None:
            held = floors.get(name)
            floors[name] = floor if held is None else max(held, floor)

        for record in self.store.list_token_floors():
            hold(record.principal_id, record.not_before)
            if record.issuer == LEGACY_NEXUS_ISSUER and record.subject:
                hold(record.subject, record.not_before)
        return floors

    def issue_service_token(
        self, name: str, *, audience: str = NATS_AUDIENCE
    ) -> IssuedToken:
        """A token for the engine's own service account ``name`` (``engine``,
        ``api``), for code running in this process. Not exposed over NATS:
        remote callers exchange a key."""
        if not issuable_audience(audience):
            raise ValueError(f"No tokens for audience {audience!r}")
        record = self.store.find_service_account(name)
        if record is None or not record.active:
            raise IAMNotFoundError(f"No active service account {name!r}")
        return self.tokens.issue(
            record.id,
            kind="service_account",
            audience=audience,
            name=record.name,
        )

    def exchange_key(self, value: str, audience: str = NATS_AUDIENCE) -> IssuedToken:
        """A service account's key for an access token: ``abi:nats``
        for the kernel services, or ``abi:host:<recipient>`` for one module
        host it calls (the host forwards it to discovery, which accepts it from
        that host only, and no kernel service accepts it).

        The key is the credential: no caller is checked. ``KeyRefusedError``
        for every refusal, whatever its cause.
        """
        principal, _ = self.authenticate_key(value)
        if not issuable_audience(audience):
            raise ValueError(f"No tokens for audience {audience!r}")
        return self.tokens.issue(
            principal.id,
            kind="service_account",
            audience=audience,
            name=principal.name,
        )

    def issue_host_token(
        self,
        caller: CallPrincipal,
        recipient: str,
        on_behalf_of: CallPrincipal | None = None,
        scope: Sequence[Mapping[str, Any]] | None = None,
    ) -> IssuedToken:
        """A token for one host (``recipient``: its subject token) for an
        already verified ``caller``: what the engine stores with a job trigger
        or cancel, in place of the caller's own ``abi:nats`` token that the
        job's host would otherwise hold. With ``on_behalf_of`` the token names
        that user and ``caller`` as the one acting for them, as a delegation
        does, but is addressed to the host alone: no kernel service accepts it.
        ``scope`` is the limit the caller's own credential carried (a key's),
        which what the job runs for the user stays within. In process only."""
        if on_behalf_of is None:
            return self.tokens.issue(
                caller.id,
                kind=caller.kind,
                audience=host_audience(recipient),
                name=caller.name if caller.kind == "service_account" else None,
            )
        return self.tokens.issue(
            on_behalf_of.id,
            kind="user",
            audience=host_audience(recipient),
            actor=caller.id,
            actor_name=caller.name if caller.kind == "service_account" else None,
            groups=self.active_groups(on_behalf_of.groups),
            scope=scope,
        )

    def authenticate_key(self, value: str) -> tuple[PrincipalRecord, KeyRecord]:
        """The active service account a valid ``abi_sk_`` key belongs to.

        Revocation, expiry and suspension take effect at once: nothing here is
        cached. Records the key's last use, at most once a minute: a storm of
        reconnects or exchanges writes nothing to the store.
        """
        record, principal = self._authenticate(value, ("service",), "service_account")
        return principal, record

    def authenticate_user_key(self, value: str) -> tuple[KeyRecord, PrincipalRecord]:
        """The key and the active user of a valid ``abi_pk_`` or ``abi_gk_`` key.
        ``KeyRefusedError``, one message, for every refusal."""
        return self._authenticate(value, ("personal", "grant"), "user")

    def _authenticate(
        self, value: str, kinds: tuple[KeyKind, ...], owner_kind: PrincipalKind
    ) -> tuple[KeyRecord, PrincipalRecord]:
        try:
            presented = keys.parse(value)
            record = self.store.get_key(presented.key_id)
            principal = self.store.get_principal(record.principal_id)
        except (ValueError, IAMNotFoundError):
            raise KeyRefusedError() from None
        now = datetime.now(UTC)
        if (
            presented.kind not in kinds
            or record.kind != presented.kind
            or not presented.matches(record.secret_hash)
            or not record.usable(now)
            or principal.kind != owner_kind
            or not principal.active
        ):
            raise KeyRefusedError()
        if (
            record.last_used_at is None
            or now - record.last_used_at >= _LAST_USED_RESOLUTION
        ):
            self.store.touch_key(record.key_id, now)
        return record, principal

    # =========================================================================
    # Token exchange and revocation
    # =========================================================================

    def exchange_token(self, request: TokenExchange) -> IssuedToken:
        return self._exchanger.exchange(request)

    def revoke_tokens(self, principal_id: str, *, include_keys: bool = False) -> None:
        """Every token issued so far to or for ``principal_id`` stops working
        (the next verification refuses it), and so do its links, coding keys
        and agent sessions' MCP keys, which would otherwise mint new ones. Personal API keys are kept
        unless ``include_keys``: changing a password is no reason to break a
        script. Needs ``iam:RevokeTokens``, which every user holds on
        themselves.

        The floor is the issuer's clock as this runs, to the microsecond: every
        token whose issue instant is at or before it is refused, and one made
        after it is past it by the clock itself. Nothing waits, and concurrent
        revocations of one principal need no lock: the store keeps the later
        floor, which covers what was issued before either."""
        self.require(
            "iam:RevokeTokens",
            principal_resource(principal_id),
            not_found=lambda: IAMNotFoundError(f"Principal {principal_id} not found"),
        )
        record = self._user_or_account(principal_id, create=True)
        now = self.tokens.now()
        self.store.set_token_floor(record.id, now)
        revoked = 0
        for key in self.store.list_keys(record.id):
            ends = (
                include_keys
                or key.kind == "grant"
                or (key.kind == "personal" and key.audience in _ENDED_WITH_TOKENS)
            )
            if ends and key.revoked_at is None:
                self.store.revoke_key(key.key_id, now)
                revoked += 1
        self._changed()
        own_events.emit(
            self.events,
            lambda: own_events.token_revocation(
                record.id, include_keys=include_keys, keys_revoked=revoked
            ),
        )

    def resolve_user(self, user_id: str) -> PrincipalRecord | None:
        """The stored user a call names by ``user_id``: its principal id, or for
        a user of the old Nexus login not yet linked, the Nexus id."""
        return self._resolve(CallPrincipal(id=user_id, kind="user"))

    def resolve_principal(self, principal: CallPrincipal) -> PrincipalRecord | None:
        return self._resolve(principal)

    @staticmethod
    def user_name(record: PrincipalRecord) -> str:
        """The id calls name ``record`` by: its principal id, or for a user of
        the old Nexus login not yet linked the Nexus id its sessions carry."""
        if record.issuer == LEGACY_NEXUS_ISSUER and record.subject:
            return record.subject
        return record.id

    def _user_or_account(self, principal_id: str, *, create: bool) -> PrincipalRecord:
        """The principal named ``principal_id``; a built-in login user IAM has
        no record of yet is recorded (as engine) when ``create``."""
        try:
            return self._get_principal(principal_id)
        except IAMNotFoundError:
            pass
        legacy = self.store.find_user(LEGACY_NEXUS_ISSUER, principal_id)
        if legacy is not None:
            return legacy
        if create and not _PRINCIPAL_ID.match(principal_id):
            with as_service_account("engine"):
                return self.ensure_user(LEGACY_NEXUS_ISSUER, principal_id)
        raise IAMNotFoundError(f"Principal {principal_id} not found")

    # =========================================================================
    # Job trigger seals
    # =========================================================================

    def seal_trigger(self, fields: Sequence[Any]) -> str:
        """The seal of a job trigger the engine stores: an HMAC over
        ``fields`` (its subject, kind, body hash and claim-check headers, as
        the broker control lists them), with a key in ``IAMSecrets``. A job
        host stores no key: it asks the engine whether a seal is its own
        (``trigger_sealed``). In process only."""
        import base64
        import hashlib
        import hmac
        import json

        digest = hmac.new(
            self._trigger_seal_key(),
            json.dumps(list(fields), separators=(",", ":")).encode(),
            hashlib.sha256,
        ).digest()
        return f"{TRIGGER_SEAL_VERSION}.{base64.urlsafe_b64encode(digest).decode()}"

    def trigger_sealed(self, fields: Sequence[Any], seal: str) -> bool:
        """Whether ``seal`` is this engine's over ``fields``."""
        import hmac

        return bool(seal) and hmac.compare_digest(self.seal_trigger(fields), seal)

    def _trigger_seal_key(self) -> bytes:
        import base64
        import secrets as random

        with self._seal_lock:
            if self._seal_key is None:
                stored = self.secrets.get(TRIGGER_SEAL_SECRET)
                if not stored:
                    self.secrets.put(
                        TRIGGER_SEAL_SECRET,
                        base64.urlsafe_b64encode(random.token_bytes(32)).decode(),
                    )
                    # Another engine may have written it meanwhile: the stored one wins.
                    stored = self.secrets.get(TRIGGER_SEAL_SECRET)
                self._seal_key = base64.urlsafe_b64decode(str(stored))
            return self._seal_key

    def engine_service_key(self) -> str:
        """The engine's own key, kept in ``IAMSecrets`` for client-role engines
        of this deployment, created on first use. In process only."""
        stored = self.secrets.get(ENGINE_KEY_SECRET)
        if stored:
            try:
                self.authenticate_key(stored)
                return stored
            except KeyRefusedError:
                logger.info("The stored engine service key is no longer valid")
        engine = self.store.find_service_account("engine")
        if engine is None:
            raise IAMNotFoundError("IAM is not bootstrapped")
        # One such key at a time: a process that never saw the stored key (its
        # secret service read before another wrote it) replaces it.
        now = datetime.now(UTC)
        for earlier in self.store.list_keys(engine.id):
            if earlier.description == ENGINE_KEY_DESCRIPTION and earlier.usable(now):
                self.store.revoke_key(earlier.key_id, now)
        created = self._create_key(engine, description=ENGINE_KEY_DESCRIPTION)
        self.secrets.put(ENGINE_KEY_SECRET, created.value)
        return created.value

    def provision_first_party_module(
        self,
        project: str,
        module_id: str,
        *,
        key: str | None = None,
        manifest: Mapping[str, Any] | str | None = None,
    ) -> PrincipalRecord:
        """Ready a module that ships with the engine (the built-in IdP), at boot.

        In process only, unchecked like ``bootstrap`` (the root of trust); no
        NATS endpoint reaches it.

        * The account ``module/<project>/<module_id>`` is created when missing,
          with the module bootstrap every module account holds.
        * ``key``: a service key the deployment generated (``abi deploy``
          writes it to ``.env``). Its hash is stored for the account when IAM
          does not know it yet; a key seeded earlier is revoked then, so a new
          value in ``.env`` replaces the old one. A key of another principal,
          a revoked one or one whose secret does not match is refused.
        * ``manifest``: the manifest this engine's own copy of the module
          submits, computed from the installed package, never received from
          the module. That exact version is approved; anything else the
          module submits waits for review as usual. A version an operator
          rejected stays rejected.
        """
        modules.check_module(project, module_id)
        name = modules.account_name(project, module_id)
        account = self.store.find_service_account(name)
        if account is None:
            account = self.store.create_principal(
                PrincipalRecord(id=new_id("sa"), kind="service_account", name=name)
            )
            self.store.attach(
                Attachment(new_id("att"), roles.MODULE_BOOTSTRAP, account.id)
            )
            logger.info(f"Service account {name} created for a first-party module")
        refused = self._module_id_refused(account)
        if refused is not None:
            raise IAMConflictError(refused)
        if not account.active:
            raise IAMConflictError(f"{name} is {account.status}")
        if key:
            self._seed_service_key(account, key)
        if manifest is not None:
            self._approve_first_party_manifest(account, project, module_id, manifest)
        self._changed()
        return account

    def _seed_service_key(self, account: PrincipalRecord, value: str) -> None:
        presented = keys.parse(value)
        if presented.kind != "service":
            raise ValueError(f"The key of {account.name} is not a service key")
        try:
            known: KeyRecord | None = self.store.get_key(presented.key_id)
        except IAMNotFoundError:
            known = None
        if known is not None:
            if known.principal_id != account.id or not presented.matches(
                known.secret_hash
            ):
                raise IAMConflictError(
                    f"The key given for {account.name} is another principal's, "
                    "or its secret does not match: generate a new one"
                )
            if not known.usable(datetime.now(UTC)):
                raise IAMConflictError(
                    f"The key given for {account.name} is revoked or expired: "
                    "generate a new one"
                )
            return
        now = datetime.now(UTC)
        for earlier in self.store.list_keys(account.id):
            if earlier.description == SEEDED_KEY_DESCRIPTION and earlier.usable(now):
                self.store.revoke_key(earlier.key_id, now)
        spec = _key_spec(account.kind, None, None, None, None, None)
        self._store_key(
            account,
            keys.NewKey(presented.key_id, keys.hash_secret(presented.secret), value),
            spec,
            SEEDED_KEY_DESCRIPTION,
            None,
        )
        logger.info(f"Service key {presented.key_id} of {account.name} registered")

    def _approve_first_party_manifest(
        self,
        account: PrincipalRecord,
        project: str,
        module_id: str,
        manifest: Mapping[str, Any] | str,
    ) -> None:
        parsed, raw, sha256 = self._normalized_manifest(project, module_id, manifest)
        try:
            record: ManifestRecord | None = self.store.get_manifest(account.id, sha256)
        except IAMNotFoundError:
            record = None
        if record is not None and record.status == "approved":
            return
        if record is not None and record.status == "rejected":
            logger.warning(
                f"Manifest {sha256[:12]} of {account.name} was rejected: "
                "the engine leaves it so"
            )
            return
        if record is None:
            record = self.store.put_manifest(
                ManifestRecord(
                    principal_id=account.id,
                    sha256=sha256,
                    module_id=module_id,
                    project=project,
                    document=raw,
                )
            )
        self._approve(record, parsed, decided_by=FIRST_PARTY_DECIDER)

    # =========================================================================
    # Keys
    # =========================================================================

    def create_key(
        self,
        principal_id: str,
        *,
        description: str = "",
        expires_at: datetime | None = None,
        kind: KeyKind | None = None,
        audience: str | None = None,
        resource: str | None = None,
        scope: Sequence[Mapping[str, Any]] | None = None,
    ) -> CreatedKey:
        """A new key; its value is in the result only.

        * A service account's key is ``service``: at most five active;
          ``ci/*`` and ``machine/*`` keys expire in 90 days unless told
          otherwise, module keys never do.
        * A user's key is ``personal`` (default): an API key for
          ``abi:delegated:api-key``, a coding environment's with
          ``audience=abi:delegated:coding`` and the environment as ``resource``,
          or an agent session's MCP key with
          ``audience=abi:delegated:agent-session`` and the session as
          ``resource``. It always expires, in a year at most (the default); an
          agent session's key says when, a day at most. Five active API keys,
          fifty coding keys, fifty agent session keys.
        * ``kind="grant"``: the link of an app or a preview (audience app or
          preview), always expiring, in 8 hours at most.

        ``scope`` narrows every token the key buys.
        """
        named = principal_id
        found = self._find_key_owner(principal_id)
        owner_kind = found.kind if found is not None else self._unrecorded_kind(named)
        spec = _key_spec(owner_kind, kind, audience, resource, scope, expires_at)
        new = keys.generate_key(spec.kind)
        self.require(
            "iam:CreateKey",
            key_resource(named, new.key_id),
            not_found=lambda: IAMNotFoundError(f"Principal {principal_id} not found"),
        )
        owner = (
            found if found is not None else self._user_or_account(named, create=True)
        )
        if owner.status == "deleted":
            raise IAMConflictError(f"Principal {principal_id} is deleted")
        if owner.kind == "service_account" and agent_accounts.is_agent_account(
            owner.name
        ):
            # It acts only through a delegation the engine makes in process.
            raise IAMConflictError(
                f"{owner.name} is the account of a work agent: it holds no key"
            )
        return self._store_key(owner, new, spec, description, expires_at)

    def _create_key(
        self,
        principal: PrincipalRecord,
        *,
        description: str = "",
        expires_at: datetime | None = None,
    ) -> CreatedKey:
        """A service key made by the engine itself (its own, the engine's)."""
        spec = _key_spec(principal.kind, None, None, None, None, expires_at)
        return self._store_key(
            principal, keys.generate_key("service"), spec, description, expires_at
        )

    def _store_key(
        self,
        principal: PrincipalRecord,
        new: keys.NewKey,
        spec: _KeySpec,
        description: str,
        expires_at: datetime | None,
    ) -> CreatedKey:
        now = datetime.now(UTC)
        expires_at = spec.expiry(now, expires_at, principal.name)
        bucket = spec.bucket
        held = self.store.list_keys(principal.id)
        if spec.kind == "grant":
            held = self._prune_grants(held, now)
        active = [k for k in held if k.usable(now) and _bucket(k) == bucket]
        if len(active) >= spec.limit:
            raise IAMConflictError(
                f"{principal.id} holds {spec.limit} active keys of this kind: "
                "revoke one first"
            )
        record = self.store.create_key(
            KeyRecord(
                key_id=new.key_id,
                principal_id=principal.id,
                secret_hash=new.secret_hash,
                kind=spec.kind,
                description=description,
                created_at=now,
                expires_at=expires_at,
                audience=spec.audience,
                resource=spec.resource,
                scope=spec.scope,
            )
        )
        self._changed()
        return CreatedKey(record, new.value)

    def _prune_grants(self, held: list[KeyRecord], now: datetime) -> list[KeyRecord]:
        """``held`` without the grants (links) that ended more than a day ago,
        expired or revoked: nothing can use them, and a user who opens many
        links would otherwise keep them, and have them listed at every mint,
        for good. Within the day they stay, for whoever looks into a link."""
        cutoff = now - _GRANT_RETENTION
        dead = [
            k.key_id
            for k in held
            if k.kind == "grant"
            and not k.usable(now)
            and min(t for t in (k.revoked_at, k.expires_at) if t is not None) < cutoff
        ]
        if not dead:
            return held
        self.store.delete_keys(dead)
        return [k for k in held if k.key_id not in set(dead)]

    def _find_key_owner(self, principal_id: str) -> PrincipalRecord | None:
        try:
            return self._get_principal(principal_id)
        except IAMNotFoundError:
            return self.store.find_user(LEGACY_NEXUS_ISSUER, principal_id)

    @staticmethod
    def _unrecorded_kind(principal_id: str) -> PrincipalKind | None:
        """A principal IAM has no record of: only a user of the built-in login
        (a Nexus id) is recorded on demand."""
        return None if _PRINCIPAL_ID.match(principal_id) else "user"

    def list_keys(self, principal_id: str) -> list[KeyRecord]:
        owner = self._find_key_owner(principal_id)
        if owner is None:
            return []
        found = self.store.list_keys(owner.id)
        allowed = set(
            self.filter(
                "iam:ListKeys", (key_resource(principal_id, k.key_id) for k in found)
            ).allowed
        )
        return [k for k in found if key_resource(principal_id, k.key_id) in allowed]

    def revoke_key(self, principal_id: str, key_id: str) -> KeyRecord:
        """Takes effect at the next exchange and the next broker connection;
        tokens already issued expire within ten minutes."""
        missing = lambda: IAMNotFoundError(f"Key {key_id} not found")
        self.require(
            "iam:RevokeKey", key_resource(principal_id, key_id), not_found=missing
        )
        owner = self._find_key_owner(principal_id)
        try:
            record = self.store.get_key(key_id)
        except IAMNotFoundError:
            raise missing() from None
        if owner is None or record.principal_id != owner.id:
            raise missing()
        revoked = self.store.revoke_key(key_id, datetime.now(UTC))
        self._changed()
        return revoked

    # =========================================================================
    # Module permission manifests
    # =========================================================================

    def submit_manifest(
        self,
        module_id: str,
        project: str,
        document: Mapping[str, Any] | str | PolicyDocument,
    ) -> ManifestSubmission:
        """The calling module's manifest: pending until an admin approves it.

        The caller must be the service account ``module/<project>/<module_id>``:
        that binds the module's logical name to its credential. Submitting the
        approved version again changes nothing; a new version is pending while
        the approved policy stays in force, unless ``modules.auto_approve``.
        """
        modules.check_module(project, module_id)
        account = self._calling_module_account(project, module_id)
        refused = self._module_id_refused(account)
        if refused is not None:
            raise IAMConflictError(refused)
        self.require(
            "iam:SubmitManifest",
            manifest_resource(account.id),
            not_found=lambda: IAMNotFoundError(f"Manifest of {account.id} not found"),
        )
        parsed, raw, sha256 = self._normalized_manifest(project, module_id, document)
        try:
            existing: ManifestRecord | None = self.store.get_manifest(
                account.id, sha256
            )
        except IAMNotFoundError:
            existing = None
        in_force = bool(self.store.list_manifests(account.id, "approved"))
        if existing is not None and existing.status in ("approved", "rejected"):
            return ManifestSubmission(existing, in_force=in_force)
        if existing is not None and existing.status == "superseded":
            # A rollback to an earlier version: it waits for approval again,
            # like a new one (the version in force stays in force).
            existing = self.store.put_manifest(
                replace(existing, status="pending", decided_at=None, decided_by=None)
            )
            if not self.auto_approve:
                logger.info(
                    f"Module {account.name} submitted manifest {sha256[:12]} again: "
                    f"approve it with `abi iam module approve {account.name}`"
                )
                self._changed()
                self._emit_manifest_submitted(existing)
                return ManifestSubmission(existing, in_force=in_force)
        record = existing or self.store.put_manifest(
            ManifestRecord(
                principal_id=account.id,
                sha256=sha256,
                module_id=module_id,
                project=project,
                document=raw,
            )
        )
        if not self.auto_approve:
            if existing is None:
                logger.info(
                    f"Module {account.name} submitted manifest {sha256[:12]}: "
                    f"approve it with `abi iam module approve {account.name}`"
                )
                self._changed()
                self._emit_manifest_submitted(record)
            return ManifestSubmission(record, in_force=in_force)
        approved = self._approve(record, parsed, decided_by="auto_approve")
        self._emit_manifest_submitted(approved)
        return ManifestSubmission(approved, approved_now=True, in_force=True)

    def _emit_manifest_submitted(self, record: ManifestRecord) -> None:
        """A manifest IAM had not decided on, now pending or approved at once
        (``iam:ManifestSubmitted``): its module and version, not its policy."""
        own_events.emit(
            self.events,
            lambda: own_events.manifest_submitted(
                record.principal_id,
                record.module_id,
                record.project,
                record.sha256,
                record.status,
            ),
        )

    def _normalized_manifest(
        self,
        project: str,
        module_id: str,
        document: Mapping[str, Any] | str | PolicyDocument,
    ) -> tuple[PolicyDocument, dict[str, Any], str]:
        """A manifest as IAM records it: its policy, the stored document and its
        sha256. The same for a module's submission and a first-party one."""
        policy, declared = modules.split_manifest(document)
        parsed = parse_policy_document(policy)
        _refuse_reserved_topics(modules.bind(parsed, project, module_id))
        catalog = self._manifest_catalog(declared, module_id, project)
        raw = modules.manifest_document(parsed, catalog)
        return parsed, raw, modules.manifest_sha256(raw)

    def _manifest_catalog(
        self, declared: Mapping[str, Any] | None, module_id: str, project: str
    ) -> ActionCatalog | None:
        """The catalog a manifest declares, checked as the module's own: refused
        when it names a reserved service or one another module registered.

        A catalog's service comes from the module id alone, so the same module id
        in two projects would share one: the module of another project whose
        approved manifest declares it keeps it, and this one is refused."""
        if declared is None:
            return None
        catalog = module_scopes.module_catalog(declared, module_id)
        current = self._registry.get(catalog.service)
        if current is not None and current.module != catalog.module:
            raise IAMConflictError(
                f"Catalog {catalog.service} is "
                + (f"module {current.module!r}'s" if current.module else "reserved")
            )
        for other in self.store.list_manifests(None, "approved"):
            if (
                other.module_id == module_id
                and other.project != project
                and modules.split_manifest(other.document)[1] is not None
            ):
                raise IAMConflictError(
                    f"Catalog {catalog.service} is module {module_id!r}'s of project "
                    f"{other.project!r}: one module id declares a catalog in one project"
                )
        return catalog

    def get_manifest(
        self, principal_id: str, sha256: str | None = None
    ) -> ManifestRecord:
        """A manifest version, by default the latest one submitted."""
        missing = lambda: IAMNotFoundError(f"Manifest of {principal_id} not found")
        self.require(
            "iam:GetManifest", manifest_resource(principal_id), not_found=missing
        )
        return self._manifest(principal_id, sha256, missing)

    def list_manifests(
        self, *, principal_id: str | None = None, status: ManifestStatus | None = None
    ) -> list[ManifestRecord]:
        found = self.store.list_manifests(principal_id, status)
        allowed = set(
            self.filter(
                "iam:ListManifests", (manifest_resource(m.principal_id) for m in found)
            ).allowed
        )
        return [m for m in found if manifest_resource(m.principal_id) in allowed]

    def approve_manifest(
        self,
        principal_id: str,
        sha256: str | None = None,
        *,
        document: Mapping[str, Any] | str | PolicyDocument | None = None,
    ) -> ManifestRecord:
        """Approve a module's manifest as submitted, or narrowed to ``document``.

        Without ``sha256``, the latest pending version, and none other: a
        rejected or superseded version is approved by naming its ``sha256``.
        The approved document becomes the managed policy
        ``module.<project>.<module_id>``, attached unscoped: the approver holds
        what it allows, its module variables bound (``_require_held``).
        """
        missing = lambda: IAMNotFoundError(f"Manifest of {principal_id} not found")
        self.require(
            "iam:ApproveManifest", manifest_resource(principal_id), not_found=missing
        )
        record = self._manifest(principal_id, sha256, missing, pending_only=True)
        # A narrowing names the policy alone: the catalog is the record's.
        submitted, _catalog = modules.split_manifest(record.document)
        parsed = parse_policy_document(
            modules.split_manifest(document)[0] if document is not None else submitted
        )
        self._require_held(
            modules.bind(parsed, record.project, record.module_id),
            [None],
            policy_id=modules.policy_id(record.project, record.module_id),
        )
        current = self.current_user_or_actor()
        return self._approve(record, parsed, decided_by=current)

    def reject_manifest(
        self, principal_id: str, sha256: str | None = None, *, reason: str = ""
    ) -> ManifestRecord:
        """Refuse a version; an approved policy in force stays in force."""
        missing = lambda: IAMNotFoundError(f"Manifest of {principal_id} not found")
        self.require(
            "iam:RejectManifest", manifest_resource(principal_id), not_found=missing
        )
        record = self._manifest(principal_id, sha256, missing, pending_only=True)
        if record.status == "approved":
            raise IAMConflictError(
                f"Manifest {record.sha256[:12]} is approved: approve another "
                "version, or suspend the service account"
            )
        rejected = self.store.put_manifest(
            replace(
                record,
                status="rejected",
                decided_at=datetime.now(UTC),
                decided_by=self.current_user_or_actor(),
                reason=reason,
            )
        )
        self._changed()
        return rejected

    def current_user_or_actor(self) -> str:
        current = current_call_context()
        user = current.user
        return (user or current.principal).id

    def _calling_module_account(self, project: str, module_id: str) -> PrincipalRecord:
        caller = current_call_context().principal
        record = self._resolve(caller) if caller.kind == "service_account" else None
        if record is None or record.name != modules.account_name(project, module_id):
            raise PermissionDeniedError(
                "iam:SubmitManifest",
                manifest_resource(record.id if record else caller.id),
                message=(
                    f"Module {module_id!r} of project {project!r} runs as the service "
                    f"account {modules.account_name(project, module_id)!r}, not "
                    f"{(record.name if record else caller.name) or caller.id!r}"
                ),
            )
        return record

    def _module_id_refused(self, account: PrincipalRecord) -> str | None:
        """Why the module account ``account`` may not hold its module id, or
        None (also for an account that is not a module's).

        A module id names one module of the platform, whose namespaces it
        names: refused when the core reserves it, when an engine module has it
        (its jobs' account ``job/<module_id>`` holds ``builtin.job``, which the
        serving engine drops when the module leaves its configuration), or when
        an older account of another project holds it. A deleted account holds
        nothing."""
        parsed = modules.parse_account(account.name)
        if parsed is None or account.kind != "service_account":
            return None
        project, module_id = parsed
        if modules.reserved_module_id(module_id):
            return f"Module id {module_id!r} is reserved"
        engine_module = self.store.find_service_account(
            roles.job_account_name(module_id)
        )
        if (
            engine_module is not None
            and engine_module.status != "deleted"
            and self._find_attachment(roles.JOB, engine_module.id, None) is not None
        ):
            return f"Module id {module_id!r} is an engine module's"
        holder = self._module_id_holder(module_id)
        if holder is not None and holder.id != account.id:
            return (
                f"Module id {module_id!r} is held by {holder.name!r}: one module "
                f"id runs in one project, not also in {project!r}"
            )
        return None

    def _module_id_holder(self, module_id: str) -> PrincipalRecord | None:
        """The account that holds ``module_id``: of the module accounts of that
        id not deleted, the one created first."""
        cached = self._module_id_holders.get(module_id)
        if cached is not None:
            try:
                record = self.store.get_principal(cached)
            except IAMNotFoundError:
                record = None
            if record is not None and record.status != "deleted":
                return record
        found: list[PrincipalRecord] = []
        after: str | None = None
        while True:
            page = self.store.list_principals(
                "service_account", limit=500, after=after, text=f"/{module_id}"
            )
            for record in page.items:
                parsed = modules.parse_account(record.name)
                if (
                    parsed is not None
                    and parsed[1] == module_id
                    and record.status != "deleted"
                ):
                    found.append(record)
            if page.next_after is None:
                break
            after = page.next_after
        if not found:
            return None
        holder = min(
            found,
            key=lambda r: (
                r.created_at.timestamp() if r.created_at else float("inf"),
                r.id,
            ),
        )
        self._module_id_holders[module_id] = holder.id
        return holder

    def _manifest(
        self,
        principal_id: str,
        sha256: str | None,
        missing: Callable[[], BaseException],
        *,
        pending_only: bool = False,
    ) -> ManifestRecord:
        """The version ``sha256``; without it the latest one, or with
        ``pending_only`` the latest pending one (``IAMNotFoundError`` when
        nothing waits for a decision)."""
        if sha256:
            try:
                return self.store.get_manifest(principal_id, sha256)
            except IAMNotFoundError:
                raise missing() from None
        found = self.store.list_manifests(principal_id)
        if pending_only:
            found = [m for m in found if m.status == "pending"]
            if not found:
                raise IAMNotFoundError(
                    f"No manifest of {principal_id} waits for a decision: "
                    "name a version (sha256) to decide on another one"
                )
        if not found:
            raise missing()
        return found[-1]

    def _approve(
        self, record: ManifestRecord, document: PolicyDocument, *, decided_by: str
    ) -> ManifestRecord:
        # One approval at a time in this process: the nested-topic check reads
        # what earlier approvals wrote. (Engines and abi iam sharing a store can
        # still race; the broker then grants both topics, JetStream refuses the
        # second queue stream.)
        with self._approve_lock:
            return self._approve_now(record, document, decided_by=decided_by)

    def _approve_now(
        self, record: ManifestRecord, document: PolicyDocument, *, decided_by: str
    ) -> ManifestRecord:
        account = self._get_principal(record.principal_id)
        refused = self._module_id_refused(account)
        if refused is not None:
            raise IAMConflictError(refused)
        bound = modules.bind(document, record.project, record.module_id)
        _refuse_reserved_topics(bound)
        self._refuse_nested_topics(account.id, bound)
        # The module's own catalog is part of what is approved: registered with
        # it, and the module's side of its declared actions joins its policy.
        declared = modules.split_manifest(record.document)[1]
        catalog = self._manifest_catalog(declared, record.module_id, record.project)
        if catalog is not None:
            self._register_catalog(catalog)
            bound = replace(
                bound,
                statements=(*bound.statements, modules.own_catalog_statement(catalog)),
            )
        policy_id = modules.policy_id(record.project, record.module_id)
        self.store.put_managed_policy(
            Policy(
                id=policy_id,
                name=f"Module {record.project}/{record.module_id}",
                description=f"The approved permission manifest of {account.name}.",
                document=bound,
                managed=True,
            )
        )
        if self._find_attachment(policy_id, account.id, None) is None:
            self.store.attach(Attachment(new_id("att"), policy_id, account.id))
        for other in self.store.list_manifests(account.id, "approved"):
            if other.sha256 != record.sha256:
                self.store.put_manifest(replace(other, status="superseded"))
        placed = {(p.service, p.id_key) for p in self.store.list_placements()}
        for service, id_key in modules.namespace_placements(
            record.project, record.module_id
        ):
            if (service, id_key) not in placed:
                self.store.put_placement(Placement(service, id_key))
        approved = self.store.put_manifest(
            replace(
                record,
                status="approved",
                decided_at=datetime.now(UTC),
                decided_by=decided_by,
                reason="",
            )
        )
        logger.info(f"Manifest {record.sha256[:12]} of {account.name} approved")
        self._changed()
        return approved

    def _refuse_nested_topics(
        self, principal_id: str, document: PolicyDocument
    ) -> None:
        """No granted topic may sit inside another (``broker.nested_topic_problems``):
        the topics the Allow statements of every policy attached to another
        principal name, managed (approved manifests) or not."""
        others: list[str] = []
        policies = {
            a.policy_id
            for a in self.store.list_attachments()
            if a.principal_id != principal_id
        }
        for policy_id in sorted(policies):
            policy = self._load_policy(policy_id)
            if policy is not None:
                others += broker.topics_of(policy.document.statements)
        problems = broker.nested_topic_problems(
            broker.topics_of(document.statements), others
        )
        if problems:
            raise PolicyValidationError(problems)

    # =========================================================================
    # Broker permissions
    # =========================================================================

    def broker_permissions(
        self, principal: PrincipalRecord, key: KeyRecord
    ) -> broker.BrokerPermissions:
        """The subjects a connection authenticated by ``key`` may use.

        Computed from the store, never from the cache: an approval made a
        moment ago counts at the next connection.
        """
        return self._derive(principal, key.key_id)

    def connection_permissions(
        self, principal_id: str, key_id: str
    ) -> broker.BrokerPermissions:
        """What a connection the broker admitted with key ``key_id`` of
        ``principal_id`` may use now, for the engine to check it after a
        change without the key itself. ``KeyRefusedError`` when the key is
        unknown, revoked, expired or not that account's, or the account is no
        longer an active service account: the connection must end. From the
        store, never from the cache."""
        try:
            key = self.store.get_key(key_id)
            principal = self.store.get_principal(principal_id)
        except IAMNotFoundError:
            raise KeyRefusedError() from None
        if (
            key.principal_id != principal.id
            or key.kind != "service"
            or not key.usable(datetime.now(UTC))
            or principal.kind != "service_account"
            or not principal.active
        ):
            raise KeyRefusedError()
        return self._derive(principal, key.key_id)

    def broker_grants(self, principal_id: str) -> broker.BrokerPermissions:
        """What ``principal_id``'s connections are granted, for the engine's
        broker control to check a request against (no inbox: no key). In
        process only; from the store, never from the cache. A principal that
        is not active is granted nothing (``IAMNotFoundError`` when unknown)."""
        principal = self._get_principal(principal_id)
        if principal.status != "active":
            raise PermissionDeniedError(
                "broker", principal_resource(principal.id), message="not active"
            )
        return self._derive(principal, "-")

    def _derive(
        self, principal: PrincipalRecord, key_id: str
    ) -> broker.BrokerPermissions:
        ctx = CallContext(principal=_call_principal(principal))
        subject = self._compute_subject(ctx.principal, fresh=True)
        # What a module holds only for the actor side of a delegation opens no
        # subject (``roles.DELEGATION_SIDS``).
        statements = [
            effective
            for effective in subject.statements
            if not (
                effective.policy_id == roles.MODULE_BOOTSTRAP
                and effective.statement.sid in roles.DELEGATION_SIDS
            )
            # A module's declared actions are checked in process: no subject.
            and effective.statement.sid != modules.OWN_CATALOG
        ]
        # A sub-policy's Allow opens what is shown within its chain, no more.
        statements = [
            replace(effective, statement=statement, bounds=())
            for effective in statements
            for statement in _unbounded(effective)
        ]
        return broker.derive(
            principal_id=principal.id,
            key_id=key_id,
            statements=statements,
            catalogs=self._registry,
            module=modules.parse_account(principal.name),
            machine=machines.is_machine_account(principal.name),
        )

    # =========================================================================
    # Boot
    # =========================================================================

    def bootstrap(self) -> None:
        """Seed what every other grant rests on. In process, at engine boot only.

        This is the root of trust, so it runs unchecked: IAM's catalog, the
        managed policies, the built-in service accounts (``engine``, ``api``,
        ``idp``) and their policies (``builtin.engine`` and ``builtin.api`` are
        enumerated statements), and it retires the managed policies an older
        version stored.
        """
        self._register_catalog(CATALOG)
        self._refresh_builtin_policies()
        self._retire_policies()
        for name, policy_id in roles.SERVICE_ACCOUNTS.items():
            record = self.store.find_service_account(name)
            if record is not None and not self._made_by_iam(record, policy_id):
                # Someone made an account of this name before it was built in: it gets
                # none of the built-in account's rights, and gives the name up.
                self._rename_previous(record)
                record = None
            if record is None:
                record = self._make_builtin_account(name)
            if self._find_attachment(policy_id, record.id, None) is None:
                try:
                    self.store.attach(Attachment(new_id("att"), policy_id, record.id))
                except IAMConflictError:
                    pass  # another engine that boots now attached it
        self._rewrite_agent_policies()
        self._changed()

    def _rewrite_agent_policies(self) -> None:
        """The active accounts of the work agents get their managed policy as this
        version writes it, on the reach they have. IAM writes it else at a switch-on
        and at a start alone: a coordinator that stays on would keep the policy of
        the version that made it. Nothing else of an account changes; one that is
        suspended gets it when it is made active again."""
        stored = [
            policy
            for policy in self._all_policies([PLATFORM_SCOPE])
            if policy.managed and agent_accounts.is_agent_policy(policy.id)
        ]
        if not stored:
            return
        records = {
            agent_accounts.policy_id(record.id): record
            for record in self._all_service_accounts()
            if record.status == "active"
        }
        for policy in stored:
            record = records.get(policy.id)
            account = (
                agent_accounts.parse_account(record.name)
                if record is not None
                else None
            )
            if record is None or account is None:
                continue
            try:
                new = agent_accounts.rewritten(account, record.id, policy)
                if new.document == policy.document:
                    continue
                # Read again: its reach may have changed since the list was read.
                now = self.store.get_policy(policy.id)
                new = agent_accounts.rewritten(account, record.id, now)
            except (ValueError, IAMNotFoundError) as exc:
                logger.warning(
                    f"IAM: the policy of {record.name} is not written again: {exc}"
                )
                continue
            self.store.put_managed_policy(new)

    def _all_service_accounts(self) -> list[PrincipalRecord]:
        found: list[PrincipalRecord] = []
        after: str | None = None
        while True:
            page = self.store.list_principals(
                "service_account", limit=1000, after=after
            )
            found += page.items
            if page.next_after is None:
                return found
            after = page.next_after

    def _made_by_iam(self, record: PrincipalRecord, policy_id: str) -> bool:
        """An account of a built-in name that IAM made: one the first boot made, one
        with the built-in id, or one that holds its built-in policy (no one detaches it
        from the built-in account: ``detach_policy``)."""
        return (
            record.name in roles.FIRST_BOOT_ACCOUNTS
            or record.id == roles.builtin_account_id(record.name or "")
            or self._find_attachment(policy_id, record.id, None) is not None
        )

    def _make_builtin_account(self, name: str) -> PrincipalRecord:
        """Its id is the same in every engine: when two engines boot at once, one makes
        it and the other reads it."""
        try:
            return self.store.create_principal(
                PrincipalRecord(
                    id=roles.builtin_account_id(name), kind="service_account", name=name
                )
            )
        except IAMConflictError:
            found = self.store.find_service_account(name)
            if found is None or found.id != roles.builtin_account_id(name):
                raise
            return found

    def _refuse_builtin_detach(
        self, policy_id: str, principal_id: str, scope: str | None
    ) -> None:
        """A built-in account keeps its built-in policy: boot reads it as the mark of
        the account IAM made (``_made_by_iam``)."""
        if scope is not None:
            return
        try:
            record = self._get_principal(principal_id)
        except IAMNotFoundError:
            return
        if (
            record.kind == "service_account"
            and roles.SERVICE_ACCOUNTS.get(record.name or "") == policy_id
        ):
            raise IAMConflictError(
                f"The built-in service account {record.name!r} keeps {policy_id}"
            )

    def _rename_previous(self, record: PrincipalRecord) -> None:
        """An account that holds a name before it was built in: boot renames it to
        ``<name>-previous-<id>`` and keeps it as it was (its id, rights and keys go
        with it). Callers that reach it by its id still do; the name is the built-in
        account's from now on. An admin deletes the renamed account, or keeps it."""
        base = f"{record.name}-previous-{record.id}"
        renamed, n = base, 1
        while self.store.find_service_account(renamed) is not None:
            n += 1
            renamed = f"{base}-{n}"
        self.store.update_principal(replace(record, name=renamed))
        logger.warning(
            f"IAM: the service account {record.name!r} ({record.id}) was not made by "
            f"IAM, and {record.name!r} is now a built-in account: it is renamed "
            f"{renamed!r}, with its rights and keys, and the built-in account is made."
        )

    def _retire_policies(self) -> None:
        for policy_id in roles.RETIRED_POLICIES:
            self._drop_retired(policy_id)

    def _drop_retired(self, policy_id: str) -> bool:
        try:
            self.store.get_policy(policy_id)
        except IAMNotFoundError:
            return False
        for attachment in self.store.list_attachments(policy_id=policy_id):
            self.store.detach(policy_id, attachment.principal_id, attachment.scope)
        return self._delete_managed(policy_id)

    def retired_policies(self) -> list[Policy]:
        """The stored managed policies an older version generated by prefix
        (``roles.RETIRED_POLICY_PREFIXES``) and that are still in force: what
        they grant is moved by whoever made them before they go
        (``retire_policies``). In process only; needs ``iam:ListPolicies``."""
        return [
            p
            for p in self._all_policies()
            if p.managed
            and p.id.startswith(roles.RETIRED_POLICY_PREFIXES)
            and self.authorize(
                "iam:ListPolicies", policy_resource(p.id, p.owner_scope)
            ).allowed
        ]

    def retire_policies(self, policy_ids: Iterable[str]) -> list[str]:
        """Drop retired managed policies with what is attached to them, as boot
        does for ``roles.RETIRED_POLICIES``. Only those an older version made by
        prefix (``roles.RETIRED_POLICY_PREFIXES``), once what they granted was
        moved: they stay in force until then, so no grant is lost on the way.
        Needs ``iam:DeletePolicy`` on each. Returns the ones dropped."""
        # Every id is checked before any goes: a refusal drops nothing.
        found: list[str] = []
        for policy_id in dict.fromkeys(policy_ids):
            if not policy_id.startswith(roles.RETIRED_POLICY_PREFIXES):
                raise ValueError(f"{policy_id} is not a retired policy")
            policy = self._find_policy(policy_id)
            if policy is None:
                continue
            if not policy.managed:
                raise ValueError(f"{policy_id} is not a managed policy")
            self.require(
                "iam:DeletePolicy", policy_resource(policy_id, policy.owner_scope)
            )
            found.append(policy_id)
        dropped = [policy_id for policy_id in found if self._drop_retired(policy_id)]
        if dropped:
            self._changed()
        return dropped

    def legacy_scope_sets(self) -> list[LegacyScopeSet]:
        """The org and workspace sets an older version recorded, as stored, until
        whoever recorded them moved what they said into policies and dropped
        them (``drop_legacy_scope_sets``). IAM decides nothing with them. In
        process only; needs ``iam:DeleteScope`` on each one's scope (whoever may
        forget a scope reads what it had); the others are left out."""
        return [
            found
            for found in self.store.legacy_scope_sets()
            if self.authorize(
                "iam:DeleteScope", _legacy_scope_resource(found.org, found.workspace)
            ).allowed
        ]

    def drop_legacy_scope_sets(self) -> bool:
        """Drop the legacy sets once they were moved. Needs ``iam:DeleteScope``
        on the scope of every one, checked before anything goes."""
        for found in self.store.legacy_scope_sets():
            self.require(
                "iam:DeleteScope", _legacy_scope_resource(found.org, found.workspace)
            )
        dropped = self.store.drop_legacy_scope_sets()
        if dropped:
            self._changed()
        return dropped

    def _drop_retired_companions(self, attachments: Sequence[Attachment]) -> None:
        """A retired policy attached beside a role (an older version's
        companion, until it is moved and retired) follows its own role out: it
        is detached where that role is no longer held, whatever else is
        (an admin made viewer loses the admin's)."""
        kept = _retired_companions(attachments)
        for attachment in attachments:
            if (
                roles.retired_role(attachment.policy_id) is not None
                and (attachment.policy_id, attachment.scope) not in kept
            ):
                self.store.detach(
                    attachment.policy_id, attachment.principal_id, attachment.scope
                )

    def _delete_managed(self, policy_id: str) -> bool:
        """Delete a managed policy IAM no longer generates, once detached. One
        that is a parent stays, so its sub-policies stay bounded by it rather
        than lose their chain: an administrator re-parents them first."""
        subs = self.store.list_sub_policies(policy_id)
        if subs:
            logger.warning(
                f"IAM keeps {policy_id}, which it no longer generates: it is the "
                f"parent of {', '.join(p.id for p in subs)}. Give them another "
                "parent, then it goes."
            )
            return False
        self.store.delete_policy(policy_id)
        return True

    def set_platform_grants(self, grants: Sequence[roles.PlatformGrant]) -> None:
        """The deployment's own platform-level resources every workspace member
        reaches by role level (``roles.PlatformGrant``: Nexus's shared repository).
        Replaces the previous set. The grants live in the stored platform policies
        (``builtin.platform.viewer`` / ``member``), which every regeneration of the
        managed policies, by any instance, reads them back from
        (``roles.stored_platform_grants``). Needs ``iam:RegisterCatalog`` on ``nexus``."""
        self.require("iam:RegisterCatalog", catalog_resource("nexus"))
        self._refresh_builtin_policies(tuple(grants))
        self._changed()

    def set_self_grants(self, grants: Sequence[roles.SelfGrant]) -> None:
        """What the deployment gives every user beyond the catalogs' ``self_`` rows
        (``roles.SelfGrant``: Nexus's personal workspaces). Replaces the previous
        set. Stored in ``builtin.self`` (``GrantSelf…`` statements), which every
        regeneration of the managed policies reads them back from
        (``roles.stored_self_grants``). Needs ``iam:RegisterCatalog`` on the
        catalog of each action granted."""
        # Who changes a grant must register its catalog: those set and those withdrawn.
        changed = (*grants, *self._stored_self_grants())
        for service in sorted({grant.action.partition(":")[0] for grant in changed}):
            self.require("iam:RegisterCatalog", catalog_resource(service))
        self._refresh_builtin_policies(self_grants=tuple(grants))
        self._changed()

    def _stored_self_grants(self) -> tuple[roles.SelfGrant, ...]:
        try:
            stored = self.store.get_policy(roles.SELF)
        except IAMNotFoundError:
            return ()
        return tuple(roles.stored_self_grants(stored))

    def _stored_platform_grants(self) -> tuple[roles.PlatformGrant, ...]:
        def stored(policy_id: str) -> Policy | None:
            try:
                return self.store.get_policy(policy_id)
            except IAMNotFoundError:
                return None

        return tuple(
            roles.stored_platform_grants(
                stored(roles.PLATFORM_VIEWER), stored(roles.PLATFORM_MEMBER)
            )
        )

    def _refresh_builtin_policies(
        self,
        grants: tuple[roles.PlatformGrant, ...] | None = None,
        *,
        self_grants: tuple[roles.SelfGrant, ...] | None = None,
    ) -> None:
        """Regenerate the managed policies. ``grants`` replaces the platform grants
        (``set_platform_grants``) and ``self_grants`` the self grants
        (``set_self_grants``); otherwise the ones already stored are kept."""
        if grants is None:
            grants = self._stored_platform_grants()
        if self_grants is None:
            self_grants = self._stored_self_grants()
        for policy in roles.builtin_policies(self._registry, grants, self_grants):
            self.store.put_managed_policy(policy)

    # =========================================================================
    # Changes
    # =========================================================================

    def add_change_listener(self, listener: Callable[[int], None]) -> None:
        """``listener(revision)`` after every change made through this service."""
        self._listeners.append(listener)

    def remove_change_listener(self, listener: Callable[[int], None]) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def invalidate(self) -> None:
        """Drop every cached policy, subject, placement, principal, attachment and
        group membership."""
        self._subjects.clear()
        self._policies.clear()
        self._placements.clear()
        self._floors.clear()
        self._principals.clear()
        self._attachments.clear()
        self._group_members.clear()
        self._member_groups.clear()
        self._container_groups.clear()

    def authorization_revision(self) -> int:
        """A fresh store revision, after dropping any stale authorization state.

        Unlike the periodic revision check this never skips or trusts a change
        notice. A response cache calls it before and after its read/fill: it may
        reuse an answer only while this revision and its verified caller match.
        Store failures propagate and discard cached subjects/policies.
        """
        with self._revision_check_lock:
            try:
                self.refresh_if_changed()
            except Exception:
                self.invalidate()
                raise
            assert self._seen_revision is not None
            return self._seen_revision

    def _check_revision(self) -> None:
        """Drop the caches when another process changed the store: the store's
        revision is read at most every ``revision_check_seconds``, by one thread
        (the others keep what is cached meanwhile). One that cannot be read
        drops them: nothing cached is trusted then."""
        now = time.monotonic()
        if now - self._revision_checked_at < self._revision_check_seconds:
            return
        if not self._revision_check_lock.acquire(blocking=False):
            return
        try:
            if now - self._revision_checked_at < self._revision_check_seconds:
                return
            try:
                self.refresh_if_changed()
            except Exception as exc:  # noqa: BLE001 - fail fresh, never stale
                logger.warning(f"IAM store revision unreadable: {exc!r}")
                self.invalidate()
            self._revision_checked_at = time.monotonic()
        finally:
            self._revision_check_lock.release()

    def refresh_if_changed(self) -> bool:
        """Drop the caches when the store's revision differs from the last one
        this service saw (another process wrote, or the store was restored to
        an older revision). A change notice is only a hint: its number is
        never trusted."""
        revision = self.store.revision()
        if revision == self._seen_revision:
            return False
        self.invalidate()
        # Catalogs another process registered (a module's, at its approval).
        for catalog in self.store.list_catalogs():
            self._registry.register(catalog)
        # Publish only after stale state is gone. A concurrent fresh revision
        # read must never mistake a notice's in-progress refresh for completion.
        self._seen_revision = revision
        return True

    def _changed(self) -> None:
        # The revision first: a write of another process between the two would
        # otherwise be recorded as seen, and its notice ignored.
        revision = self.store.revision()
        self.invalidate()
        self._seen_revision = revision
        for listener in list(self._listeners):
            try:
                listener(revision)
            except Exception as exc:  # noqa: BLE001 - a listener never fails a write
                logger.warning(f"IAM change listener failed: {exc!r}")

    # =========================================================================
    # Helpers
    # =========================================================================

    def _filtered_page(
        self,
        fetch: Callable[[int, str | None], Page],
        action: str,
        name: Callable[[Any], str],
        limit: int,
        after: str | None,
    ) -> Page:
        """A page of allowed items; paging applies after filtering."""

        def keep(items: list[Any]) -> set[str]:
            allowed = set(self.filter(action, (name(i) for i in items)).allowed)
            return {i.id for i in items if name(i) in allowed}

        return self._kept_page(fetch, keep, (action,), limit, after)

    def _kept_page(
        self,
        fetch: Callable[[int, str | None], Page],
        keep: Callable[[list[Any]], set[str]],
        actions: Sequence[str],
        limit: int,
        after: str | None,
    ) -> Page:
        """A page of the items ``keep`` admits (it returns their ids), which it
        decides with ``actions``; paging applies after it."""
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        if not any(self.filter(action, ()).prefix_hints for action in actions):
            # No Allow of the caller's can admit an item: nothing to scan for.
            return Page([], None)
        items: list[Any] = []
        cursor = after
        while True:
            page = fetch(limit, cursor)
            kept = keep(page.items)
            for item in page.items:
                if item.id in kept:
                    items.append(item)
                    if len(items) == limit:
                        more = item is not page.items[-1] or page.next_after is not None
                        return Page(items, item.id if more else None)
            if page.next_after is None:
                return Page(items, None)
            cursor = page.next_after

    def close(self) -> None:
        self.store.close()


# Where a platform policy's ``${scope}`` may be filled: any container or the
# platform, as a pattern (below the platform).
_ANY_SCOPE = EVERYWHERE


def _bind_bounds(
    bounds: tuple[Bound, ...], values: Mapping[str, str | None]
) -> tuple[Bound, ...]:
    """A chain's Allows with the module variables bound, as the sub-policy's
    own: a statement left naming nothing bounds nothing through."""
    return tuple(
        Bound(
            bound.policy_id,
            tuple(
                (index, kept)
                for index, statement in bound.allows
                if (kept := bind_variables(statement, values)) is not None
            ),
        )
        for bound in bounds
    )


def _bound_target(principal: PrincipalRecord, scope: str | None) -> bool:
    """Whether attaching to ``principal`` at ``scope`` makes a bound: a
    membership group of that container (AGENTS.md, "Bounds")."""
    return (
        scope is not None
        and principal.kind == "group"
        and principal.membership_of == scope
    )


def _unbounded(effective: EffectiveStatement) -> list[Statement]:
    """A statement as what it holds with no chain: an Allow of a sub-policy
    narrowed to what is shown within its chain (``grants.within_chain``)."""
    if not effective.bounds:
        return [effective.statement]
    return grants.within_chain(
        effective.statement,
        [
            [statement for _index, statement in bound.allows]
            for bound in effective.bounds
        ],
        effective.scope,
    )


def _refuse_membership_scope(scope: str, what: str) -> None:
    """``${my workspaces}`` is an attachment's scope only."""
    if is_membership_scope(scope):
        raise ValueError(
            f"{what} is made at a container or the platform, not at "
            f"{MY_CONTAINERS_SCOPE}: attach the policy to a group there"
        )


def _binding_owner(scope: str | None) -> str:
    """The owner of a binding's group: the top container of its scope, the
    platform for a platform or unscoped binding."""
    if scope is None:
        return PLATFORM_SCOPE
    return top_container(as_container(container_of_scope(scope)))


def _legacy_scope_resource(*fields: str) -> str:
    """The scope a legacy set was recorded for, named as ``iam:DeleteScope``
    decides it: ``abi:iam:scope/<field>/<field>``."""
    return resource_name("iam", "scope", [f for f in fields if f != "-"], kind="path")


def _owners_above(scope: str) -> list[str]:
    """The owners above ``scope`` whose policies a list there offers; none for
    an owner of the old grammar (a start-up move lists its own only)."""
    return [] if is_old_scope(scope) else owner_ancestors(scope)


def _as_owner(scope: str | None) -> str:
    """The owner level an attachment at ``scope`` reaches from: unscoped and the
    platform's the platform, one below a container that container."""
    if scope is None:
        return PLATFORM_SCOPE
    return as_container(container_of_scope(scope))


def _written_for(owner: str) -> list[str | None]:
    """The scopes a policy is held at when it is written: its owner, a
    container's or the platform's (``abi:``), and unscoped for the platform's,
    which may be attached there. Never below the owner: wherever it is
    attached, invited or bound, it is checked there, so it is held where it
    applies, not in every container it might one day apply in (a Deny of the
    writer in another organisation's workspace never stops an organisation's
    access policy, #1519)."""
    return [owner] if owner != PLATFORM_SCOPE else [None, PLATFORM_SCOPE]


def _companion_roles(
    attachments: Iterable[Attachment], brings: Callable[[str], bool]
) -> Iterator[tuple[str, str]]:
    """The (role, scope) attached where a role brings the platform companions
    (``brings``): below a container, or at a container whose type says so."""
    for attachment in attachments:
        if attachment.policy_id not in roles.ROLES or attachment.scope is None:
            continue
        if brings(attachment.scope):
            yield attachment.policy_id, attachment.scope


def _principal_label(person: PrincipalRecord) -> str:
    return person.display_name or person.email or person.name or person.id


def _policy_label(policy: Policy) -> str:
    return (
        policy.id if policy.name in ("", policy.id) else f"{policy.name} ({policy.id})"
    )


def _attached(scope: str | None) -> str:
    """Where an attachment is, as a message says it."""
    if scope is None:
        return "unscoped"
    if scope == PLATFORM_SCOPE:
        return "at the platform"
    if is_below(scope):
        return f"below {container_of_scope(scope)}"
    return f"at {scope}"


def _reaches(scope: str | None, container: str) -> bool:
    """Whether an attachment at ``scope`` counts as the person's holding something
    at ``container`` (``nothing_held``): unscoped, at the platform, at the container
    itself, or below it or below a container above it. One at a container above, not
    below it, does not count: a role there stays at its level, and an org-level role
    alone makes no one viewable. What such an attachment may still give inside the
    container is checked all the same (``IAMService._reaches_inside``). A scope of
    the grammar before container paths is not understood, so it counts everywhere
    (``_first_not_held`` refuses it)."""
    if scope is None or scope == PLATFORM_SCOPE or is_old_scope(scope):
        return True
    if is_below(scope):
        return within(container, container_of_scope(scope))
    return scope == container


def _retired_companions(
    attachments: Sequence[Attachment],
) -> set[tuple[str, str | None]]:
    """The (policy, scope) of the retired companions still held beside their
    own role (``roles.retired_role``) at the same scope: an older version kept
    them in step with that role, so they stay only while it does."""
    held = {(a.policy_id, a.scope) for a in attachments if a.policy_id in roles.ROLES}
    return {
        (a.policy_id, a.scope)
        for a in attachments
        if (role := roles.retired_role(a.policy_id)) is not None
        and (role, a.scope) in held
    }


def _platform_companion(
    attachments: Iterable[Attachment], brings: Callable[[str], bool]
) -> str | None:
    """``builtin.platform.member`` while a member, admin or owner role is
    attached where it brings the companions; ``.viewer`` with only viewer roles
    there."""
    held = {role for role, _scope in _companion_roles(attachments, brings)}
    if held & roles.PLATFORM_MEMBER_ROLES:
        return roles.PLATFORM_MEMBER
    if roles.VIEWER in held:
        return roles.PLATFORM_VIEWER
    return None


# Keys a principal may hold at once, per bucket: a service account's keys, a
# user's API keys, coding keys (one per environment), grants (one per open link).
_KEY_LIMITS = {
    "service": 5,
    "api-key": 5,
    "coding": 50,
    "agent-session": 50,
    "grant": 1000,
}
_PERSONAL_YEAR = timedelta(days=365)
# An agent session's MCP key: its runner renews it long before this.
_AGENT_SESSION_KEY_LIFE = timedelta(days=1)
# The personal keys that ``revoke_tokens`` ends with the tokens: each would
# otherwise buy new tokens for an agent that acts for the user.
_ENDED_WITH_TOKENS = (CODING_AUDIENCE, AGENT_SESSION_AUDIENCE)
_GRANT_LIFE = timedelta(hours=8)
_GRANT_RETENTION = timedelta(days=1)


@dataclass(frozen=True)
class _KeySpec:
    kind: KeyKind
    audience: str | None
    resource: str | None
    scope: tuple[dict[str, Any], ...] | None

    @property
    def bucket(self) -> str:
        if self.kind == "service":
            return "service"
        if self.kind == "grant":
            return "grant"
        if self.audience == CODING_AUDIENCE:
            return "coding"
        if self.audience == AGENT_SESSION_AUDIENCE:
            return "agent-session"
        return "api-key"

    @property
    def limit(self) -> int:
        return _KEY_LIMITS[self.bucket]

    def expiry(
        self, now: datetime, requested: datetime | None, name: str | None
    ) -> datetime | None:
        """When the key expires: what was asked for within the kind's limit,
        else the kind's default."""
        if requested is not None and requested <= now:
            raise ValueError("A key cannot expire in the past")
        if self.kind == "service":
            if requested is None and (name or "").startswith(_ROTATED_KEY_PREFIXES):
                return now + _ROTATED_KEY_EXPIRY
            # A machine makes its own keys (``builtin.machine``): a stolen key
            # must not mint one that outlives the rotation.
            if (
                requested is not None
                and (name or "").startswith(machines.PREFIX)
                and requested > now + _ROTATED_KEY_EXPIRY
            ):
                raise ValueError("A machine key lasts 90 days at most")
            return requested
        if self.kind == "grant":
            if requested is None:
                raise ValueError("A grant always expires: say when")
            if requested > now + _GRANT_LIFE:
                raise ValueError("A grant lasts at most 8 hours")
            return requested
        if self.audience == AGENT_SESSION_AUDIENCE:
            if requested is None:
                raise ValueError("An agent session's key always expires: say when")
            if requested > now + _AGENT_SESSION_KEY_LIFE:
                raise ValueError("An agent session's key lasts one day at most")
            return requested
        if requested is None:
            return now + _PERSONAL_YEAR
        if requested > now + _PERSONAL_YEAR + timedelta(days=1):
            raise ValueError("A personal key lasts one year at most")
        return requested


def _bucket(key: KeyRecord) -> str:
    return _KeySpec(key.kind, key.audience, key.resource, key.scope).bucket  # type: ignore[arg-type]


def _key_spec(
    owner_kind: PrincipalKind | None,
    kind: KeyKind | None,
    audience: str | None,
    resource: str | None,
    scope: Sequence[Mapping[str, Any]] | None,
    expires_at: datetime | None,
) -> _KeySpec:
    """What a key is, checked: the kinds an owner may hold, the audience each
    reaches and what it names."""
    if owner_kind == "service_account":
        if kind not in (None, "service") or audience or resource or scope is not None:
            raise ValueError(
                "A service account's key is a service key: no kind, audience, "
                "resource or scope"
            )
        return _KeySpec("service", None, None, None)
    if owner_kind != "user":
        raise IAMNotFoundError("Only users and service accounts hold keys")
    kind = kind or "personal"
    if kind == "service":
        raise ValueError("A user holds personal keys and grants: not kind service")
    narrowed = normalize_scope(scope)
    if kind == "grant":
        if audience not in (APP_AUDIENCE, PREVIEW_AUDIENCE):
            raise ValueError("A grant's audience is app or preview")
        return _KeySpec("grant", audience, resource, narrowed)
    audience = audience or API_KEY_AUDIENCE
    if audience not in (API_KEY_AUDIENCE, CODING_AUDIENCE, AGENT_SESSION_AUDIENCE):
        raise ValueError(
            "A personal key's audience is api-key, coding or agent-session"
        )
    if audience == CODING_AUDIENCE and not resource:
        raise ValueError("A coding key names its environment: say the resource")
    if audience == AGENT_SESSION_AUDIENCE and not resource:
        raise ValueError("An agent session's key names its session: say the resource")
    return _KeySpec("personal", audience, resource, narrowed)


def _named_by_nexus(principal: CallPrincipal, record: PrincipalRecord | None) -> bool:
    """A user Nexus names on a call by its Nexus id: IAM's user of issuer
    ``urn:abi:nexus``, or a Nexus id IAM has no record of."""
    if record is not None:
        return record.issuer == LEGACY_NEXUS_ISSUER
    return not _PRINCIPAL_ID.match(principal.id)


def _call_principal(record: PrincipalRecord) -> CallPrincipal:
    return CallPrincipal(id=record.id, kind=record.kind, name=record.name)  # type: ignore[arg-type]


def _refuse_agent_account(record: PrincipalRecord) -> None:
    """An agent's account is the work service's: only its own operations
    (``create_agent_account`` and the others) change it."""
    if record.kind == "service_account" and agent_accounts.is_agent_account(
        record.name
    ):
        raise IAMConflictError(
            f"{record.name} is the account of a work agent: only the work service "
            "changes it"
        )


def _check_service_account_name(name: str) -> None:
    if not name or len(name) > 255 or name != name.strip():
        raise ValueError(f"Invalid service account name {name!r}")
    if name in roles.SERVICE_ACCOUNTS:
        raise ValueError(f"{name!r} is the name of a built-in service account")
    if _PRINCIPAL_ID.match(name) or any(
        name.startswith(prefix + "_") for prefix in KIND_PREFIXES.values()
    ):
        raise ValueError(f"A service account name cannot look like an id: {name!r}")
    machines.check_account_name(name)


def _check_placement(placement: Placement) -> None:
    resource_name(placement.service, "placement", "x", container=placement.container)
    key = placement.id_key
    if not key or "*" in key[:-1] or "?" in key:
        raise ValueError(f"A placement key is an id or a prefix ending in '*': {key!r}")


def _refuse_reserved_topics(document: PolicyDocument) -> None:
    """A manifest naming a bus topic under a platform root (``abi``, ``evt``,
    ``_INBOX``, ``triple_store``, ``agent_session``, ``nexus``, ``$...``) would
    reach those subjects through the broker; one
    naming a variable its module variables do not fill (``${principal.id}``)
    would be granted it as written. ``document`` has its module variables bound."""
    errors = [
        f"statement {index}: {problem}"
        for index, statement in enumerate(document.statements)
        for problem in broker.reserved_topic_problems(statement.resources)
    ]
    if errors:
        raise PolicyValidationError(errors)


class _Fallback(listing.ResourceLister):
    """``primary``, else ``fallback`` when it fails (logged)."""

    def __init__(
        self, primary: listing.ResourceLister, fallback: listing.ResourceLister
    ) -> None:
        self._primary, self._fallback = primary, fallback

    def list_resources(self, query: listing.ListingQuery) -> listing.ListedPage:
        try:
            return self._primary.list_resources(query)
        except Exception as exc:  # noqa: BLE001 - the registry answers instead
            logger.warning(
                f"Listing {query.service}:{query.type}: its lister failed, "
                f"the registry answers: {exc}"
            )
            return self._fallback.list_resources(query)
