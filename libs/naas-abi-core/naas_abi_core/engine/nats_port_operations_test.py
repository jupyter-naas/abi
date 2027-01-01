"""Each method of a port that is reached over NATS has a NATS operation, for each service that the work service uses.

In production a service reaches another through the other's NATS client. A method that is added to a port and not to its
client and its primary passes every test of the owner, and fails there only. So here each public method of the port is
called on the client, and the subject that it sends (for a stream, the operation of its `transfer.open` too) must be one
that the primary serves.

`IN_PROCESS` lists the methods that have no operation on purpose, each with its reason: a new method is either served or
listed here. `FACADE` does the same for the public methods of the domain services that a NATS-mode engine gives as facades
(`SourceControlService(<NATS client>)`) and that are not methods of the port.

No broker: nothing is sent. The calls that cross a real one are in the services' own contract tests.
"""

from __future__ import annotations

import asyncio
import dataclasses
import enum
import functools
import importlib
import inspect
import io
import types
import typing
from collections import abc
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any, get_args, get_origin
from unittest.mock import AsyncMock, MagicMock

import pytest
from naas_abi_core.engine import nats_rpc
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from pydantic import BaseModel

SERVICES = "naas_abi_core.services"


@dataclasses.dataclass(frozen=True)
class Route:
    """A port, the NATS client that implements it, and the primary that serves it. Dotted names under `services`."""

    port: str
    client: str
    primary: str
    # The client's attribute that implements the port, when the client itself does not.
    part: str | None = None
    # Modules whose names the port's annotations use, but imports for type checks only.
    names: tuple[str, ...] = ()


AGENT_SESSION = (
    "agent_session.adapters.secondary.AgentSessionSecondaryAdapterNATSClient:AgentSessionSecondaryAdapterNATSClient",
    "agent_session.adapters.primary.agent_session__primary_adapter__NATS:AgentSessionPrimaryAdapterNATS",
)
WORK = (
    "work.adapters.secondary.WorkSecondaryAdapterNATSClient:WorkSecondaryAdapterNATSClient",
    "work.adapters.primary.work__primary_adapter__NATS:WorkPrimaryAdapterNATS",
)
ROUTES = {
    "secret": Route(
        "secret.SecretPorts:ISecretAdapter",
        "secret.adaptors.secondary.SecretSecondaryAdapterNATSClient:SecretSecondaryAdapterNATSClient",
        "secret.adaptors.primary.secret__primary_adapter__NATS:SecretPrimaryAdapterNATS",
    ),
    "source_control": Route(
        "source_control.SourceControlPorts:ISourceControlAdapter",
        "source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient:SourceControlSecondaryAdapterNATSClient",
        "source_control.adapters.primary.source_control__primary_adapter__NATS:SourceControlPrimaryAdapterNATS",
    ),
    "document": Route(
        "document.DocumentPort:IDocumentAdapter",
        "document.adapters.secondary.DocumentSecondaryAdapterNATSClient:DocumentSecondaryAdapterNATSClient",
        "document.adapters.primary.document__primary_adapter__NATS:DocumentPrimaryAdapterNATS",
    ),
    "object_storage": Route(
        "object_storage.ObjectStoragePort:IObjectStorageAdapter",
        "object_storage.adapters.secondary.ObjectStorageSecondaryAdapterNATSClient:ObjectStorageSecondaryAdapterNATSClient",
        "object_storage.adapters.primary.object_storage__primary_adapter__NATS:ObjectStoragePrimaryAdapterNATS",
    ),
    "notification": Route(
        "notification.NotificationPorts:INotificationDomain",
        "notification.adapters.secondary.NotificationSecondaryAdapterNATSClient:NotificationSecondaryAdapterNATSClient",
        "notification.adapters.primary.notification__primary_adapter__NATS:NotificationPrimaryAdapterNATS",
    ),
    "events": Route(
        "event.EventPort:IEventAdapter",
        "event.adapters.secondary.EventSecondaryAdapterNATSClient:EventSecondaryAdapterNATSClient",
        "event.adapters.primary.event__primary_adapter__NATS:EventPrimaryAdapterNATS",
    ),
    "activity_log": Route(
        "activity_log.ActivityLogPort:IActivityLogAdapter",
        "activity_log.adapters.secondary.ActivityLogSecondaryAdapterNATSClient:ActivityLogSecondaryAdapterNATSClient",
        "activity_log.adapters.primary.activity_log__primary_adapter__NATS:ActivityLogPrimaryAdapterNATS",
    ),
    "coding_environment": Route(
        "coding_environment.CodingEnvironmentPorts:ICodingEnvironmentAdapter",
        "coding_environment.adapters.secondary.CodingEnvironmentSecondaryAdapterNATSClient:CodingEnvironmentSecondaryAdapterNATSClient",
        "coding_environment.adapters.primary.coding_environment__primary_adapter__NATS:CodingEnvironmentPrimaryAdapterNATS",
    ),
    "iam": Route(
        "iam.IAMPorts:IIAMService",
        "iam.adapters.secondary.IAMSecondaryAdapterNATSClient:IAMSecondaryAdapterNATSClient",
        "iam.adapters.primary.iam__primary_adapter__NATS:IAMPrimaryAdapterNATS",
    ),
    "agent_session": Route(
        "agent_session.AgentSessionPorts:AgentSessions",
        *AGENT_SESSION,
        names=(
            "agent_session.ProfilePorts",
            "agent_session.sandbox_policy.SandboxPolicyPorts",
            "agent_session.access_requests.AccessRequestPorts",
        ),
    ),
    "agent_session_machines": Route(
        "agent_session.MachinePorts:Machines", *AGENT_SESSION, part="machines"
    ),
    "agent_session_logins": Route(
        "agent_session.LoginPorts:Logins", *AGENT_SESSION, part="logins"
    ),
    "work": Route(
        "work.WorkPorts:Work", *WORK, names=("agent_session.AgentSessionPorts",)
    ),
    "work_schedules": Route("work.WorkPorts:WorkSchedules", *WORK),
    "work_coordinators": Route("work.WorkPorts:WorkCoordinators", *WORK),
}

SERVING_ENGINE = "the serving engine's own IAM, as it starts"
OWNER_READS_FORGE = "the owner compares the forge with IAM, on the engine that holds the forge's credentials"
PLACES = "the owner of the resource asks its engine's IAM: a NATS-mode engine gives IAM itself, never a facade"
CONNECTION = "ends the client's own connection"

# A method of a port with no operation, and why no call of another engine needs one.
IN_PROCESS: dict[str, dict[str, str]] = {
    "source_control": {
        "find_user": "names a principal: the client has `own_forge_user`, for the verified caller only",
        "find_repo": OWNER_READS_FORGE,
        "half_taken": OWNER_READS_FORGE,
        "leave_teams": OWNER_READS_FORGE,
        "list_forge_users": OWNER_READS_FORGE,
        "name_held": OWNER_READS_FORGE,
        "opened_by": "the owner's check of a proposal, with a person's forge account",
        "present_name": "the engine that serves the forges reads it for the sandboxes it runs",
        "permission_of": "the owner's check before it acts with a person's forge account",
        "take_repo": OWNER_READS_FORGE,
    },
    "document": {"close": CONNECTION},
    "object_storage": {
        "folders": "reads the names of a listing that the caller has already"
    },
    "coding_environment": {
        "find_user": "names a principal: the owner finds the environment user of the verified caller"
    },
    "agent_session": {
        "authorize_add_file": "the owner's check of an upload, before its first byte",
        "read_file": "only the engine that runs the sandbox reads its files, for an agent's tools",
    },
    "iam": {
        "allows_every": "a short cut of the owner's lists: False, so the caller checks each item",
        "authorization_revision": "for a cache in the process that holds IAM: it refuses anywhere else",
        "call_container": PLACES,
        "close": CONNECTION,
        "drop_legacy_scope_sets": SERVING_ENGINE,
        "identity_at": "the engine that holds IAM reads a person's identities",
        "legacy_scope_sets": SERVING_ENGINE,
        "link_user": "the engine that holds IAM joins two identities, at a sign-in",
        "list_group_member_dates": "the web app's member page, in the engine that holds IAM",
        "list_groups_member_dates": "the web app's member page, in the engine that holds IAM",
        "placement_of": PLACES,
        "require_view_as": "a check of the web app, in the engine that holds IAM",
        "resolve_placement": PLACES,
        "retire_policies": SERVING_ENGINE,
        "retired_policies": SERVING_ENGINE,
        "set_platform_grants": SERVING_ENGINE,
        "set_self_grants": SERVING_ENGINE,
        "view_as_verdict": "a check of the web app, in the engine that holds IAM",
    },
}

# The methods whose first operation is the same one, and why. A method that makes several calls shows its first here.
SHARED: dict[str, dict[frozenset[str], str]] = {
    "object_storage": {
        frozenset(
            {"get_object", "get_object_stream"}
        ): "one transfer, read whole or in parts",
        frozenset(
            {"list_objects_recursive", "list_objects_recursive_summaries"}
        ): "one listing: its answer has the sizes",
    },
    "events": {
        frozenset(
            {"max_seq", "query_stream"}
        ): "a stream reads up to the newest event at its start"
    },
    "activity_log": {
        frozenset(
            {"query", "query_stream"}
        ): "a stream reads its snapshot with a query first"
    },
    "iam": {
        frozenset(
            {"authorize", "require"}
        ): "`require` raises what `authorize` decides",
        frozenset(
            {"authorize_declared", "require_declared"}
        ): "`require_declared` raises what `authorize_declared` decides",
        frozenset(
            {"claim_placement", "list_placements"}
        ): "a claim reads the placement first",
        frozenset({"get_group", "get_groups"}): "each group is read alone",
        frozenset({"get_principal", "get_principals"}): "each principal is read alone",
        frozenset({"list_keys", "rotate_key"}): "a rotation reads the old key first",
        frozenset(
            {"list_memberships", "list_memberships_of"}
        ): "the memberships of each principal are read alone",
    },
}

COMPOSED = "made of the port's own methods, which have their operations"
FORGE_ACCESS = "the owner ends an access that IAM does not give any more, on the engine that holds the forge"
LISTERS = "the owner's own list, for IAM's pages"
IN_THIS_ENGINE = (
    "the caller's engine asks its own secret service (`Secret(routes, use_in=owner)`)"
)
SANDBOX = "about a sandbox's process and credentials: only the engine that runs it, which gives its modules the owner itself"

# The domain services that a NATS-mode engine gives as facades: the class, and its public methods that the port does not
# have, each with how it reaches the owner or why it does not.
FACADE: dict[str, tuple[str, dict[str, str]]] = {
    "source_control": (
        "source_control.SourceControlService:SourceControlService",
        {
            "own_forge_user": "`find_user` for the verified caller, which has its operation",
            "end_git_token": FORGE_ACCESS,
            "keep_access": FORGE_ACCESS,
            "record_reduced_access": FORGE_ACCESS,
            "reduce_access": FORGE_ACCESS,
            "take_repository": FORGE_ACCESS,
            "iam_listers": LISTERS,
        },
    ),
    "secret": (
        "secret.Secret:Secret",
        {"scan": IN_THIS_ENGINE, "usable": IN_THIS_ENGINE, "use": IN_THIS_ENGINE},
    ),
    "document": (
        "document.DocumentService:DocumentService",
        {
            **dict.fromkeys(
                ("delete_many", "exists", "find_one", "iterate", "put_many"), COMPOSED
            ),
            "for_namespace": "a view of the same facade: it sends nothing",
            "iam_listers": LISTERS,
        },
    ),
    "object_storage": (
        "object_storage.ObjectStorageService:ObjectStorageService",
        {
            "authorize_put_stream": "the owner's check of an upload, before its first byte",
            "iam_listers": LISTERS,
        },
    ),
    "events": (
        "event.EventService:EventService",
        {
            **dict.fromkeys(
                (
                    "append_stored",
                    "append_stored_many",
                    "emit",
                    "event_types",
                    "get_stored",
                    "iter_query",
                    "iter_query_for_consumer",
                    "publish",
                    "publish_many",
                    "query_stored",
                    "query_stored_for_consumer",
                    "query_stored_stream",
                    "seek_consumer_to_end",
                ),
                COMPOSED,
            ),
            "subscribe": "reads the bus, which has no owner: the broker itself",
            "iam_listers": LISTERS,
        },
    ),
    "activity_log": (
        "activity_log.ActivityLogService:ActivityLogService",
        {"record_checked": COMPOSED},
    ),
    "coding_environment": (
        "coding_environment.CodingEnvironmentService:CodingEnvironmentService",
        {
            **dict.fromkeys(
                (
                    "borrow",
                    "credential_grants",
                    "credential_placeholder",
                    "git_credential_held",
                    "give_back",
                    "grant_credential",
                    "grant_login",
                    "grant_secret",
                    "held_git_tokens",
                    "hold",
                    "lend_git_credential",
                    "open_process",
                    "release",
                    "renew_git_credentials",
                    "revoke_credential",
                    "revoke_git_credential",
                    "rotate_credential",
                    "sandbox_policy_writer",
                    "set_git_identity",
                    "use_mcp_endpoint",
                    "use_repository_names",
                    "use_sandbox_policy",
                ),
                SANDBOX,
            ),
            "clones_from_params": "a fact of the backend that the facade has: it sends nothing",
            "get_runtime_binding": "an option of a backend, with a secret: None on a facade",
            "get_workspace_ui_url": "an option of a backend: None on a facade",
            "may": "asks IAM in the engine that calls it, and sends nothing",
            "wait_until_ready": COMPOSED,
            "iam_listers": LISTERS,
        },
    ),
}
# Of every domain service (`ServiceBase`): how the engine wires it.
WIRING = {"set_services", "wired_iam"}


def load(name: str) -> Any:
    module, _, attribute = name.partition(":")
    found = importlib.import_module(f"{SERVICES}.{module}")
    return getattr(found, attribute) if attribute else found


def public(cls: type) -> set[str]:
    return {
        name
        for name in dir(cls)
        if not name.startswith("_") and inspect.isroutine(getattr(cls, name))
    }


# -- arguments ------------------------------------------------------------------------------------------------------


def value(hint: Any, names: Mapping[str, Any], depth: int = 0) -> Any:
    """A small valid value for an annotation: the required fields of a dataclass, one item in a list."""
    if isinstance(hint, str):
        holder = type("Holder", (), {"__annotations__": {"hint": hint}})
        hint = typing.get_type_hints(holder, dict(names), {}, include_extras=True)[
            "hint"
        ]
    if hint in (inspect.Parameter.empty, Any, str):
        return "x"
    if isinstance(hint, typing.TypeVar):
        return "x"
    simple: dict[Any, Any] = {
        bool: True,
        int: 1,
        float: 1.0,
        bytes: b"x",
        datetime: datetime.now(UTC),
        date: datetime.now(UTC).date(),
        timedelta: timedelta(seconds=1),
        dict: {},
        list: [],
        type(None): None,
    }
    if hint in simple:
        return simple[hint]
    origin, args = get_origin(hint), get_args(hint)
    if origin is typing.Annotated:
        return value(args[0], names, depth)
    if origin in (typing.Union, types.UnionType):
        return None if type(None) in args else value(args[0], names, depth)
    if origin is typing.Literal:
        return args[0]
    if origin in (list, abc.Sequence, abc.Iterable, abc.Collection, abc.Iterator):
        return [value(args[0], names, depth + 1)] if depth < 3 else []
    if origin is tuple:
        return tuple(value(a, names, depth + 1) for a in args if a is not Ellipsis)
    if origin in (set, frozenset, abc.Set):
        return frozenset([value(args[0], names, depth + 1)])
    if origin in (dict, abc.Mapping):
        return {}
    if inspect.isclass(hint) and issubclass(hint, enum.Enum):
        return next(iter(hint))
    if dataclasses.is_dataclass(hint):
        own = {**names, **vars(importlib.import_module(hint.__module__))}
        return typing.cast(Any, hint)(
            **{
                field.name: value(field.type, own, depth + 1)
                for field in dataclasses.fields(hint)
                if field.init
                and field.default is dataclasses.MISSING
                and field.default_factory is dataclasses.MISSING
            }
        )
    if inspect.isclass(hint) and issubclass(hint, BaseModel):
        return hint(
            **{
                name: value(field.annotation, names, depth + 1)
                for name, field in hint.model_fields.items()
                if field.is_required()
            }
        )
    if hint is typing.BinaryIO:
        return io.BytesIO(b"x")
    raise TypeError(f"no value for {hint}: add it to ARGUMENTS")


# The arguments of a method for which `value` makes none that the client takes.
ARGUMENTS: dict[tuple[str, str], Callable[[], dict[str, Any]]] = {
    ("iam", "register_catalog"): lambda: {
        "catalog": load("secret.iam_catalog:CATALOG")
    },
}


def arguments(
    service: str, route: Route, name: str
) -> tuple[list[Any], dict[str, Any]]:
    method = getattr(load(route.port), name)
    names: dict[str, Any] = {}
    for module in route.names:
        names.update(vars(load(module)))
    names.update(vars(importlib.import_module(method.__module__)))
    given = ARGUMENTS.get((service, name), dict)()
    positional, named = [], {}
    for parameter in list(inspect.signature(method).parameters.values())[1:]:
        if parameter.kind in (parameter.VAR_KEYWORD, parameter.VAR_POSITIONAL):
            continue
        if parameter.name in given:
            argument = given[parameter.name]
        elif parameter.default is not parameter.empty:
            continue
        else:
            argument = value(parameter.annotation, names)
        if parameter.kind is parameter.KEYWORD_ONLY or parameter.name in given:
            named[parameter.name] = argument
        else:
            positional.append(argument)
    return positional, named


# -- the two ends ---------------------------------------------------------------------------------------------------


class Sent(BaseException):
    """What a client would send. A `BaseException`: no client takes it for a fault and goes on."""

    def __init__(self, operation: str) -> None:
        super().__init__(operation)
        self.operation = operation


def operation_of(subject: str, request: Any) -> str:
    if subject.endswith(".transfer.open"):
        return f"{subject} {request.operation}"
    return subject


@functools.cache
def served(primary_name: str) -> frozenset[str]:
    """What the primary answers once it started: its subjects, and the operations of its transfers."""
    subjects: list[str] = []

    async def subscribe(subject: str, *_: Any, **__: Any) -> Any:
        subjects.append(subject)
        return AsyncMock()

    async def start() -> Any:
        nc = AsyncMock()
        nc.subscribe = subscribe
        nc.max_payload = 1024 * 1024
        nc._nuid.next = lambda: bytearray(b"id")
        primary = load(primary_name)(MagicMock(), TEST_TOKENS.verifier)
        await primary.start(nc)
        return primary

    primary = asyncio.run(start())
    transfer = getattr(primary, "_transfer", None)
    return frozenset(subjects) | {
        f"{subject} {operation}"
        for subject in subjects
        if subject.endswith(".transfer.open")
        for operation in (transfer.operations if transfer is not None else ())
    }


@pytest.fixture
def no_broker(monkeypatch) -> Iterator[None]:
    """Each call of a client ends where it would leave the process."""

    def call(self: Any, subject: str, request: Any, *_: Any, **__: Any) -> Any:
        raise Sent(operation_of(subject, request))

    def run(self: Any, coro: Any, timeout: float | None = None) -> Any:
        coro.close()
        return MagicMock(max_payload=1024 * 1024, inbox="_INBOX.x")

    monkeypatch.setattr(nats_rpc.NatsRPCClient, "_call", call)
    monkeypatch.setattr(nats_rpc.NatsRPCClient, "_run_coro", run)
    yield


def sends(service: str, route: Route, name: str) -> str | None:
    """The operation that the client's method sends; None: it sends nothing."""
    client = load(route.client)(
        nats_url="nats://127.0.0.1:1", credentials=TEST_TOKENS.source("engine")
    )
    if route.part is not None:
        client = getattr(client, route.part)
    positional, named = arguments(service, route, name)
    try:
        result = getattr(client, name)(*positional, **named)
        if hasattr(result, "__enter__"):
            result = result.__enter__()
        if hasattr(result, "__next__"):
            next(result)
    except Sent as sent:
        return sent.operation
    except NotImplementedError:
        return None
    return None


def methods() -> Iterator[Any]:
    for service, route in ROUTES.items():
        for name in sorted(public(load(route.port))):
            if name not in IN_PROCESS.get(service, {}):
                yield pytest.param(service, name, id=f"{service}.{name}")


@pytest.mark.usefixtures("no_broker")
@pytest.mark.parametrize(("service", "name"), methods())
def test_a_method_of_the_port_has_an_operation(service: str, name: str):
    route = ROUTES[service]
    operation = sends(service, route, name)
    assert operation is not None, (
        f"{route.port}.{name} has no NATS operation. A NATS-mode engine cannot call it: add it to the client and the "
        "primary, or list it in IN_PROCESS with the reason."
    )
    assert operation in served(route.primary), (
        f"{route.primary} does not serve {operation}"
    )


@pytest.mark.usefixtures("no_broker")
@pytest.mark.parametrize("service", sorted(ROUTES))
def test_two_methods_send_one_operation_only_on_purpose(service: str):
    """A client method that sends the operation of another one does something else than its name says."""
    senders: dict[str | None, set[str]] = {}
    for name in public(load(ROUTES[service].port)) - set(IN_PROCESS.get(service, {})):
        senders.setdefault(sends(service, ROUTES[service], name), set()).add(name)
    shared = {frozenset(names) for names in senders.values() if len(names) > 1}
    assert shared == set(SHARED.get(service, {}))


def _named(method: Any) -> dict[str, Any]:
    """Its parameters by name, with how each can be given."""
    return {
        parameter.name: parameter.kind
        for parameter in inspect.signature(method).parameters.values()
        if parameter.name != "self"
    }


@pytest.mark.parametrize("service", sorted(ROUTES))
def test_a_client_takes_each_parameter_of_its_port(service: str):
    """The optional ones too: a client without one raises a `TypeError` in production only."""
    route = ROUTES[service]
    client = load(route.client)(
        nats_url="nats://127.0.0.1:1", credentials=TEST_TOKENS.source("engine")
    )
    if route.part is not None:
        client = getattr(client, route.part)
    port = load(route.port)
    for name in sorted(public(port)):
        asked, taken = (
            _named(getattr(port, name)),
            _named(getattr(client, name)),
        )
        assert asked.items() <= taken.items(), f"{route.client}.{name}"


@pytest.mark.parametrize("service", sorted(IN_PROCESS))
def test_each_method_kept_in_process_is_still_one_of_the_port(service: str):
    """A reason for a method that is gone, or is served now, hides the next method of that name."""
    assert set(IN_PROCESS[service]) <= public(load(ROUTES[service].port))


@pytest.mark.usefixtures("no_broker")
@pytest.mark.parametrize(
    ("service", "name"),
    [(service, name) for service in IN_PROCESS for name in IN_PROCESS[service]],
)
def test_a_method_kept_in_process_sends_nothing(service: str, name: str):
    assert sends(service, ROUTES[service], name) is None


@pytest.mark.parametrize("service", sorted(FACADE))
def test_each_method_of_a_facade_reaches_the_owner_or_says_why_not(service: str):
    cls, reasons = FACADE[service]
    only_here = public(load(cls)) - public(load(ROUTES[service].port)) - WIRING
    assert only_here == set(reasons)
