"""Connections end to end over a real IAM, DuckLake and the real routes: who reads what, how
far a password reaches, what stops it, and the feed a client reads (types, pages)."""

from __future__ import annotations

import base64
import xml.etree.ElementTree as ET
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.api_keys.handlers import router as api_keys_router
from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (
    get_auth_service,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.testing import session_token
from naas_abi.apps.nexus.apps.api.app.services.connections.adapters.primary import (
    connections__primary_adapter__FastAPI as connections_api,
)
from naas_abi.apps.nexus.apps.api.app.services.connections.adapters.primary import (
    odata__primary_adapter__FastAPI as odata_api,
)
from naas_abi.apps.nexus.apps.api.app.services.connections.handlers import odata_router, router
from naas_abi.apps.nexus.apps.api.app.services.connections.service import (
    ConnectionService,
    DatasetTable,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets.adapters.primary.datasets__primary_adapter__dependencies import (  # noqa: E501
    get_dataset_service,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ, AuthzDenied
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import CONTAINER_DEFAULTS
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    offer_of,
    with_offer,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_events.middleware import (
    RequestIdentityMiddleware,
)
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    inside,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.dataset.adapters.secondary.DatasetSecondaryAdapterDuckLake import (
    DatasetSecondaryAdapterDuckLake,
)
from naas_abi_core.services.dataset.DatasetPort import ColumnSpec, DatasetSpec
from naas_abi_core.services.dataset.DatasetService import DatasetService
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError

PUBLIC = "https://api.example.com"
COLUMNS = {
    "id": "integer",
    "big": "bigint",
    "amount": "double",
    "paid": "boolean",
    "day": "date",
    "at": "timestamp",
    "lines": "json",
    "customer": "string",
}
ROWS = [
    {
        "id": 1,
        "big": 9007199254740993,
        "amount": 12.5,
        "paid": True,
        "day": "2026-01-31",
        "at": "2026-01-31T10:20:30.123456+02:00",
        "lines": {"sku": ["a", 1]},
        "customer": 'Zoé\'s "shop"',
    },
    dict.fromkeys(COLUMNS),
    {**dict.fromkeys(COLUMNS), "id": 3, "amount": 0.1, "paid": False, "customer": "acme"},
]


@pytest.fixture
def world(tmp_path, monkeypatch):
    """``sales`` is ws-1's own namespace (orders, secret); ann and bob are its members."""
    nexus = NexusIam(features_with_roles=False)
    with nexus.installed():
        record = nexus.grouped_workspace(None, "ws-1", "One", offer=Offer.of(features=["datasets"]))
        nexus.container, nexus.record = record.container, record
        for person in ("ann", "bob", "stranger"):
            nexus.user(person)
        datasets = DatasetService(
            DatasetSecondaryAdapterDuckLake(
                catalog=f"sqlite:{tmp_path / 'datasets.sqlite'}",
                data_path=str(tmp_path / "warehouse"),
                max_retries=10,
                retry_base_delay_seconds=0.01,
            )
        )
        datasets.set_services(IEngine.Services(iam=nexus.iam))
        nexus.datasets = datasets
        with as_service_account("engine"), inside(record.container):
            for name in ("orders", "secret"):
                columns = tuple(ColumnSpec(name=n, type=t) for n, t in COLUMNS.items())
                datasets.create(DatasetSpec(name=name, namespace="sales", columns=columns))
                datasets.write(name, ROWS, namespace="sales")
        previous = credentials.configure_iam(lambda: nexus.iam)
        monkeypatch.setattr(connections_api, "public_api_host", lambda: PUBLIC)
        yield nexus
        credentials.configure_iam(previous)
    CONTAINER_DEFAULTS.forget_grouped()


@pytest.fixture
def attempts(monkeypatch):
    seen: list[str] = []

    async def ensure(identifier: str, endpoint: str, limit: int) -> None:
        if seen.count(identifier) >= limit:
            raise HTTPException(status_code=429, detail="Too many attempts.")

    async def record(identifier: str, endpoint: str) -> None:
        seen.append(identifier)

    monkeypatch.setattr(odata_api, "ensure_under_limit", ensure)
    monkeypatch.setattr(odata_api, "record_attempt", record)
    return seen


@pytest.fixture
def client(world, attempts):
    app = FastAPI()
    app.add_middleware(RequestIdentityMiddleware)

    @app.exception_handler(AuthzDenied)
    async def denied(request: Request, exc: AuthzDenied):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

    app.include_router(router, prefix="/api/iam")
    app.include_router(api_keys_router, prefix="/api/iam")
    app.include_router(odata_router, prefix="/api/odata")

    @app.api_route("/api/datasets/{path:path}", methods=["GET", "POST", "DELETE"])
    async def another_route(path: str, request: Request):
        await get_user(request)
        return {}

    async def get_user(request: Request):
        credential = getattr(request.state, "nexus_credential", None)
        if credential is None:
            raise HTTPException(401)
        return person(credential.user_id)

    def person(user_id: str):
        return SimpleNamespace(id=user_id, email=f"{user_id}@example.com")

    adapter = AsyncMock()
    adapter.get_user_by_id.side_effect = person
    app.dependency_overrides[get_auth_service] = lambda: SimpleNamespace(adapter=adapter)
    app.dependency_overrides[get_current_user_required] = get_user
    app.dependency_overrides[get_dataset_service] = lambda: world.datasets
    return TestClient(app)


@pytest_asyncio.fixture
async def members(world):
    for person in ("ann", "bob"):
        await MEMBERSHIPS.grant(person, "member", world.container)


def session(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {session_token(credentials.IAM(), user_id)}"}


def basic(password: str, name: str = "ann@example.com") -> dict[str, str]:
    return {"Authorization": "Basic " + base64.b64encode(f"{name}:{password}".encode()).decode()}


def connect(client, person="ann", table="orders"):
    return client.post(
        "/api/iam/connections",
        json={"workspace_id": "ws-1", "namespace": "sales", "table": table},
        headers=session(person),
    )


def path_of(address: str) -> str:
    assert address.startswith(f"{PUBLIC}/")
    parts = urlsplit(address)
    return parts.path + (f"?{parts.query}" if parts.query else "")


@pytest.fixture
def orders(client, members):
    """``read(suffix)`` of ann's connection to sales/orders."""
    made = connect(client)
    assert made.status_code == 201, made.text
    body = made.json()
    root = path_of(body["connection"]["address"])

    def read(suffix: str = "/orders", **changed):
        headers = changed.pop("headers", basic(body["password"]))
        return client.get(root + suffix, headers=headers, **changed)

    read.made, read.root, read.password = body, root, body["password"]
    return read


# -- the values to paste -------------------------------------------------------------------


def test_a_table_gives_an_address_a_user_name_and_a_password_shown_once(client, orders):
    connection = orders.made["connection"]
    assert connection["address"] == f"{PUBLIC}/api/odata/datasets/ws-1/sales/orders"
    assert connection["username"] == "ann@example.com"
    expires = datetime.fromisoformat(connection["expires_at"]) - datetime.now(UTC)
    assert timedelta(days=364) < expires <= timedelta(days=365)
    listed = client.get("/api/iam/connections", headers=session("ann"))
    assert [c["id"] for c in listed.json()] == [connection["id"]]
    assert listed.json()[0]["last_read_at"] is None
    assert orders.password not in listed.text
    # Again: the same connection, and no password to show.
    again = connect(client)
    assert again.status_code == 200
    assert again.json() == {"connection": connection, "password": None}
    # It is none of the API keys, and no one else's.
    assert client.get("/api/iam/api-keys", headers=session("ann")).json() == []
    assert client.get("/api/iam/connections", headers=session("bob")).json() == []
    assert orders().status_code == 200
    listed = client.get("/api/iam/connections", headers=session("ann")).json()
    assert listed[0]["last_read_at"] is not None


def test_only_who_reads_a_table_connects_it(client, members):
    assert connect(client, "stranger").status_code == 403
    assert connect(client, table="missing").status_code == 404
    assert connect(client, table="no-name").status_code == 422


# -- how far a password reaches --------------------------------------------------------------


def test_a_password_opens_its_table_and_nothing_else(client, world, orders):
    header = basic(orders.password)
    assert orders("").status_code == 200
    # Another table of the same namespace, which ann reads herself.
    other = orders.root.replace("/orders", "/secret")
    assert client.get(f"{other}/secret", headers=header).status_code == 401
    # No other route, in either scheme; no write.
    for headers in (header, {"Authorization": f"Bearer {orders.password}"}):
        for path in ("/api/datasets/sales/orders", "/api/iam/connections", "/api/iam/api-keys"):
            assert client.get(path, headers=headers).status_code == 401, path
        assert client.post("/api/datasets/sales/orders", headers=headers).status_code == 401
        assert client.delete("/api/datasets/sales/orders", headers=headers).status_code == 401
    assert client.post(orders.root + "/orders", headers=header, json={}).status_code == 405
    # The feed takes nothing else either: not a session, not an API key.
    assert orders(headers=session("ann")).status_code == 401
    key = client.post("/api/iam/api-keys", json={"name": "k"}, headers=session("ann")).json()
    assert orders(headers=basic(key["secret"])).status_code == 401


def test_its_scope_keeps_the_kernel_to_the_table(client, world, orders):
    from naas_abi_core.services.dataset.DatasetPort import DatasetNotFoundError
    from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError

    with use_call_context(CallContext(principal=service_account("api"), on_behalf_of=user("ann"))):
        # Herself, she reads both.
        assert world.datasets.query("SELECT id FROM secret", namespace="sales").rows
    credential = credentials._key_credential(orders.password)
    context = CallContext(
        principal=service_account("api"), on_behalf_of=user("ann"), scope=credential.scope
    )
    with use_call_context(context):
        assert world.datasets.query("SELECT id FROM orders", namespace="sales").rows
        for sql in ("SELECT id FROM secret", "SELECT o.id FROM orders o JOIN secret s USING (id)"):
            with pytest.raises((DatasetNotFoundError, PermissionDeniedError)):
                world.datasets.query(sql, namespace="sales")
        with pytest.raises((DatasetNotFoundError, PermissionDeniedError)):
            world.datasets.write("orders", ROWS[:1], namespace="sales")


# -- what stops it ---------------------------------------------------------------------------


def test_every_refusal_is_the_same_401(client, world, orders):
    refused = [
        client.get(orders.root),
        client.get(orders.root + "/$metadata"),
        orders(headers=basic("wrong")),
        orders(headers=basic(orders.password + "x")),
        orders(headers=basic(orders.password, "bob@example.com")),
        client.get(orders.root.replace("orders", "nothing"), headers=basic(orders.password)),
    ]
    with as_service_account("engine"):
        world.datasets.drop("orders", namespace="sales")
    refused.append(orders())
    assert {r.status_code for r in refused} == {401}
    assert len({r.text for r in refused}) == 1
    assert all(r.headers["www-authenticate"].startswith("Basic ") for r in refused)
    assert orders.password not in "".join(r.text for r in refused)


def test_the_user_name_is_the_email_in_any_case(orders):
    assert orders(headers=basic(orders.password, " Ann@Example.com")).status_code == 200


def test_a_new_password_stops_the_old_one(client, orders):
    url = f"/api/iam/connections/{orders.made['connection']['id']}/password"
    assert client.post(url, headers=session("bob")).status_code == 404
    made = client.post(url, headers=session("ann"))
    assert made.status_code == 200, made.text
    assert made.json()["connection"]["address"] == orders.made["connection"]["address"]
    assert orders().status_code == 401
    assert orders(headers=basic(made.json()["password"])).status_code == 200
    assert len(client.get("/api/iam/connections", headers=session("ann")).json()) == 1


def test_a_new_password_that_cannot_stop_the_old_one_is_not_made(
    client, world, orders, monkeypatch
):
    revoke, asked = world.iam.revoke_key, []

    def fails_once(*args, **kwargs):
        asked.append(args)
        if len(asked) == 1:
            raise RuntimeError("the store is down")
        return revoke(*args, **kwargs)

    monkeypatch.setattr(world.iam, "revoke_key", fails_once)
    url = f"/api/iam/connections/{orders.made['connection']['id']}/password"
    with pytest.raises(RuntimeError):
        client.post(url, headers=session("ann"))
    left = client.get("/api/iam/connections", headers=session("ann")).json()
    assert [c["id"] for c in left] == [orders.made["connection"]["id"]]
    assert orders().status_code == 200


def test_a_table_connected_twice_at_once_has_one_password(world, orders, monkeypatch):
    """The second request read the list before the first had made its connection."""
    service = ConnectionService(lambda: world.iam)
    listed, real = [], service.list
    monkeypatch.setattr(
        service, "list", lambda user: listed.append(user) or (real(user) if len(listed) > 1 else [])
    )
    table = DatasetTable("ws-1", "sales", "orders")
    found, password = service.connect("ann", table, world.container)
    assert (found.id, password) == (orders.made["connection"]["id"], None)
    assert len(real("ann")) == 1


def test_a_credential_with_a_limit_makes_no_connection(world, orders):
    service = ConnectionService(lambda: world.iam)
    (old,) = service.list("ann")
    scope = ({"effect": "Allow", "actions": ["*"], "resources": ["*"]},)
    with use_call_context(CallContext(user("ann"), scope=scope)):
        with pytest.raises(PermissionDeniedError):
            service.connect("ann", DatasetTable("ws-1", "sales", "secret"), world.container)
        with pytest.raises(PermissionDeniedError):
            service.regenerate("ann", old, world.container)


def test_a_deleted_connection_stops(client, orders):
    url = f"/api/iam/connections/{orders.made['connection']['id']}"
    assert client.delete(url, headers=session("bob")).status_code == 404
    assert client.delete(url, headers=session("ann")).status_code == 204
    assert orders().status_code == 401
    assert client.get("/api/iam/connections", headers=session("ann")).json() == []
    assert connect(client).status_code == 201


def test_an_expired_connection_stops_and_connecting_again_replaces_it(
    client, orders, world, monkeypatch
):
    key_id = orders.made["connection"]["id"]
    record = world.iam.store.get_key(key_id)
    past = datetime.now(UTC) - timedelta(minutes=1)
    world.iam.store._keys[key_id] = replace(record, expires_at=past)
    assert orders().status_code == 401
    assert client.get("/api/iam/connections", headers=session("ann")).json()[0]["expired"] is True
    again = connect(client)
    assert again.status_code == 201 and again.json()["password"]
    assert len(client.get("/api/iam/connections", headers=session("ann")).json()) == 1


@pytest.mark.asyncio
async def test_losing_the_workspace_stops_it_and_coming_back_opens_it(world, orders):
    assert orders().status_code == 200
    await MEMBERSHIPS.revoke("ann", world.container)
    assert orders().status_code == 401
    await MEMBERSHIPS.grant("ann", "member", world.container)
    assert orders().status_code == 200


def test_an_offer_that_closes_datasets_stops_it(world, orders):
    with as_service_account("api"):
        policy = world.iam.get_policy(world.record.access_policy_id)
        offer = replace(offer_of(policy.document), features=frozenset({"files"}))
        world.iam.update_policy(
            policy.id,
            expected_revision=policy.revision,
            document=with_offer(policy.document, offer),
        )
    AUTHZ.forget_offers()
    assert orders().status_code == 401


def test_a_deactivated_account_stops_it(world, orders):
    with as_service_account("engine"):
        world.iam.suspend_principal(world.iam.resolve_user("ann").id)
    assert orders().status_code == 401


def test_wrong_passwords_are_limited_without_locking_the_right_one_out(orders, attempts):
    limit = odata_api.settings.rate_limit_ip_attempts
    wrong = basic(orders.password[:-1] + ("a" if orders.password[-1] != "a" else "b"))
    other = basic("abi_pk_" + "a" * 16 + "_old")
    for _ in range(limit):
        assert orders(headers=other).status_code == 401
    assert orders(headers=other).status_code == 429
    assert orders().status_code == 200
    for _ in range(limit):
        assert orders(headers=wrong).status_code == 401
    assert orders(headers=wrong).status_code == 429
    # Asking without a password is how a client learns it needs one: never counted.
    before = len(attempts)
    assert orders(headers={}).status_code == 401
    assert len(attempts) == before


# -- the feed ----------------------------------------------------------------------------------


def test_the_service_document_and_the_metadata_say_what_there_is(orders):
    root = f"{PUBLIC}/api/odata/datasets/ws-1/sales/orders"
    document = orders("")
    assert document.headers["odata-version"] == "4.0"
    assert document.json() == {
        "@odata.context": f"{root}/$metadata",
        "value": [{"name": "orders", "kind": "EntitySet", "url": "orders"}],
    }
    metadata = orders("/$metadata")
    assert metadata.headers["content-type"].startswith("application/xml")
    edm = "{http://docs.oasis-open.org/odata/ns/edm}"
    document = ET.fromstring(metadata.text)  # nosec B314 - the feed's own answer
    found = {p.get("Name"): p.get("Type") for p in document.iter(f"{edm}Property")}
    assert found == {
        "id": "Edm.Int32",
        "big": "Edm.Int64",
        "amount": "Edm.Double",
        "paid": "Edm.Boolean",
        "day": "Edm.Date",
        "at": "Edm.DateTimeOffset",
        "lines": "Edm.String",
        "customer": "Edm.String",
        "_row": "Edm.Int64",
    }


def test_every_type_arrives_as_the_metadata_says(orders):
    first, empty, _ = orders().json()["value"]
    row = first.pop("_row")
    assert isinstance(row, int)
    assert first == {
        "id": 1,
        "big": 9007199254740993,
        "amount": 12.5,
        "paid": True,
        "day": "2026-01-31",
        "at": "2026-01-31T08:20:30.123456Z",
        "lines": '{"sku":["a",1]}',
        "customer": 'Zoé\'s "shop"',
    }
    assert {k: v for k, v in empty.items() if k != "_row"} == dict.fromkeys(COLUMNS)
    text = orders(
        headers={**basic(orders.password), "Accept": "application/json;IEEE754Compatible=true"}
    )
    assert text.json()["value"][0]["big"] == "9007199254740993"


def pages(client, read, suffix: str, between=lambda: None) -> tuple[list[dict], int]:
    rows, count, answer = [], 0, read(suffix)
    while True:
        assert answer.status_code == 200, answer.text
        body = answer.json()
        rows += body["value"]
        count += 1
        following = body.get("@odata.nextLink")
        if following is None:
            return rows, count
        between()
        answer = client.get(path_of(following), headers=basic(read.password))


@pytest.fixture
def many(world, monkeypatch):
    monkeypatch.setattr(odata_api, "PAGE_ROWS", 10)
    with as_service_account("engine"):
        world.datasets.write(
            "orders",
            [{**dict.fromkeys(COLUMNS), "id": i, "customer": f"c{i % 3}"} for i in range(100, 135)],
            namespace="sales",
        )


def test_a_table_larger_than_a_page_arrives_whole_while_it_changes(client, world, orders, many):
    def change():
        with as_service_account("engine"):
            world.datasets.write("orders", ROWS[:1], namespace="sales")
            world.datasets.flush("orders", namespace="sales")
            world.datasets.compact("orders", namespace="sales")

    rows, count = pages(client, orders, "/orders", change)
    assert count == 4 and len(rows) == 38
    assert len({r["_row"] for r in rows}) == 38
    assert [r["id"] for r in rows[3:]] == list(range(100, 135))
    # The next refresh has the new rows.
    assert len(pages(client, orders, "/orders")[0]) == 41


def test_a_table_made_again_with_other_columns_ends_the_refresh(client, world, orders, many):
    """Its next pages would lack columns, or hold some the reader was not told of."""
    following = orders("/orders").json()["@odata.nextLink"]
    with as_service_account("engine"), inside(world.container):
        world.datasets.drop("orders", namespace="sales")
        columns = tuple(ColumnSpec(name=n, type=t) for n, t in COLUMNS.items() if n != "customer")
        world.datasets.create(DatasetSpec(name="orders", namespace="sales", columns=columns))
    gone = client.get(path_of(following), headers=basic(orders.password))
    assert gone.status_code == 410 and gone.json()["error"]["code"] == "Gone"
    assert orders().status_code == 200


def test_a_version_the_store_does_not_read_is_gone(client, orders, many):
    following = orders("/orders").json()["@odata.nextLink"]
    version, _, rest = following.partition("$skiptoken=")[2].partition(".")
    for other in ("999999", "0"):
        gone = orders("/orders", params={"$skiptoken": f"{other}.{rest}"})
        assert version != other and gone.status_code == 410, gone.text


def test_options_hold_across_pages(client, orders, many):
    rows, count = pages(client, orders, "/orders?$top=25&$skip=2&$select=id")
    assert count == 3 and [r["id"] for r in rows] == [3, *range(100, 124)]
    assert set(rows[0]) == {"id"}
    rows, count = pages(client, orders, "/orders?$filter=customer eq 'c0'&$orderby=id desc")
    assert count == 2 and [r["id"] for r in rows] == list(range(132, 99, -3))
    assert len(orders("/orders?$top=10").json()["value"]) == 10
    assert "@odata.nextLink" not in orders("/orders?$top=10").json()
    counted = orders("/orders?$count=true&$top=0&$filter=id ge 100").json()
    assert counted["@odata.count"] == 35 and counted["value"] == []
    assert orders("/orders/$count").text == "38"
    assert orders("/orders/$count?$filter=customer eq 'c1'").text == "12"


FILTERS = [
    ("id eq 1", [1]),
    ("id ne 1", [None, 3]),
    ("id eq null", [None]),
    ("not (id eq 1)", [None, 3]),
    ("not (id gt 1)", [1, None]),  # OData: null gt 1 is false
    ("amount gt 0.05 and paid eq false", [3]),
    ("paid", [1]),
    ("day ge 2026-01-01 and day lt 2026-02-01", [1]),
    ("at eq 2026-01-31T10:20:30.123456+02:00", [1]),
    ("at gt 2026-01-31T08:20:30Z", [1]),
    ("year(at) eq 2026 or year(day) eq 2025", [1]),
    ("customer eq 'Zoé''s \"shop\"'", [1]),
    ("contains(tolower(customer),'ACME') or startswith(customer,'ac')", [3]),
    ("big eq 9007199254740993", [1]),
    ("customer eq 'x'' OR 1=1 --'", []),
]


def test_a_filter_is_applied_whole(orders):
    for filter_, ids in FILTERS:
        answer = orders("/orders", params={"$filter": filter_})
        assert answer.status_code == 200, (filter_, answer.text)
        assert [r["id"] for r in answer.json()["value"]] == ids, filter_


REFUSED = [
    ("$expand=lines", 501),
    ("$search=acme", 501),
    ("$apply=aggregate(id with sum as t)", 501),
    ("$format=atom", 501),
    ("$filter=concat(customer,'x') eq 'y'", 501),
    ("$filter=id add 1 eq 2", 501),
    ("$filter=lines eq 'x'", 501),
    ("$filter=id eq 'x'", 400),
    ("$filter=nothing eq 1", 400),
    ("$filter=id eq", 400),
    ("$filter=id", 400),
    ("$select=nothing", 400),
    ("$orderby=length(customer)", 501),
    ("$top=-1", 400),
    ("top=1", 400),
    ("$top=1&$top=2", 400),
    ("$skiptoken=1", 400),
    ("$filter=" + " or ".join(["paid"] * 400), 400),
]


def test_what_is_not_supported_is_an_error_never_a_wrong_result(orders):
    for query, status in REFUSED:
        answer = orders("/orders", params=parse_qs(query))
        assert answer.status_code == status, (query, answer.text)
        assert set(answer.json()["error"]) == {"code", "message"}
        assert answer.headers["odata-version"] == "4.0"
