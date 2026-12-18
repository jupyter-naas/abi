from __future__ import annotations

from types import SimpleNamespace

import pytest
from naas_abi_core.services.agent.context import agent_container, agent_user_id

from naas_abi.agents.feature.context import nexus_feature_context
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.tools import datasets_tools, files_tools, graph_tools, maps_tools


@pytest.fixture(autouse=True)
def _request_context():
    tokens = (
        agent_user_id.set("user-1"),
        agent_container.set(workspace_container(None, "ws-1")),
        nexus_feature_context.set(None),
    )
    yield
    agent_user_id.reset(tokens[0])
    agent_container.reset(tokens[1])
    nexus_feature_context.reset(tokens[2])


def _open(key: str, kind: str, resource_id: str) -> None:
    nexus_feature_context.set(
        {"key": key, "resource": {"kind": kind, "id": resource_id}}
    )


# ── Knowledge Graph: only graphs the workspace lists ─────────────────────────

_GRAPHS = [
    SimpleNamespace(id="sales", uri="http://x/graph/sales", label="Sales"),
    SimpleNamespace(id="hr", uri="http://x/graph/hr", label="HR"),
]


def test_graph_resolves_by_id_uri_or_label() -> None:
    assert graph_tools._resolve_graph("sales", _GRAPHS).id == "sales"
    assert graph_tools._resolve_graph("http://x/graph/hr", _GRAPHS).id == "hr"
    assert graph_tools._resolve_graph("sales", _GRAPHS).uri == "http://x/graph/sales"
    assert graph_tools._resolve_graph("hr", _GRAPHS).label == "HR"


def test_graph_refuses_a_graph_outside_the_workspace() -> None:
    out = graph_tools._resolve_graph("http://other-tenant/graph/secret", _GRAPHS)
    assert "not in this workspace" in out["error"]


def test_graph_defaults_to_the_open_graph() -> None:
    _open("graph", "graph", "hr")
    assert graph_tools._resolve_graph("", _GRAPHS).id == "hr"


class _FakeGraphService:
    """GraphService stand-in: refuses reads without a scope, like the real one."""

    def __init__(self, scope=None, read_model="the API's pool") -> None:
        self.access_scope = scope
        self.read_model = read_model

    def _get_catalog_store(self) -> str:
        return "catalog"

    def for_scope(self, scope) -> _FakeGraphService:
        return _FakeGraphService(scope, self.read_model)

    async def list_graphs(self, *, workspace_id: str):
        if self.access_scope is None:
            raise RuntimeError("A workspace graph scope is required")
        assert workspace_id == self.access_scope.workspace_id
        return [SimpleNamespace(role_label="Workspace", graphs=_GRAPHS)]


def _patch_graph_scope(monkeypatch, role="member"):
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary import (
        workspace_policy,
    )

    loads: list[tuple] = []

    async def _member(db, user_id, workspace_id):
        return role

    async def _load(db, store, workspace_id, user):
        loads.append((store, workspace_id, user))
        return SimpleNamespace(workspace_id=workspace_id)

    monkeypatch.setattr(graph_tools, "_service", _FakeGraphService)
    monkeypatch.setattr(graph_tools, "require_member", _member)
    monkeypatch.setattr(graph_tools, "run_db", lambda fn: asyncio.run(fn(None)))
    monkeypatch.setattr(graph_tools, "run", asyncio.run)
    monkeypatch.setattr(workspace_policy, "load_workspace_scope", _load)
    return loads


def test_graph_tools_read_through_the_callers_workspace_scope(monkeypatch) -> None:
    loads = _patch_graph_scope(monkeypatch)
    tools = {t.name: t for t in graph_tools.graph_tools()}

    out = tools["list_workspace_graphs"].invoke({})

    assert loads == [("catalog", "ws-1", "user-1")]
    assert [g["id"] for g in out["packs"][0]["graphs"]] == ["sales", "hr"]


def test_graph_tools_never_reach_the_read_model_from_their_own_loop(
    monkeypatch,
) -> None:
    # The read model runs on the API's database pool, bound to the API's event loop;
    # a tool runs its coroutines on a loop of its own (`run`).
    _patch_graph_scope(monkeypatch)

    service = graph_tools._scoped_service("user-1", "ws-1")

    assert service.read_model is None


def _patch_overview(monkeypatch, metrics: dict, classes: list) -> list[tuple]:
    asked: list[tuple] = []

    async def _overview(self, workspace_id, graph_uris):
        if self.access_scope is None:
            raise RuntimeError("A workspace graph scope is required")
        asked.append((workspace_id, graph_uris))
        return {
            "graph_metrics": [{"uri": graph_uris[0], **metrics}],
            "classes": classes,
        }

    async def _catalog(self, workspace_id, graph_uris):
        asked.append(("catalog", workspace_id, graph_uris))
        # The labels the page shows: the catalog's (rdfs:label), not local names.
        return {"classes": [{"uri": "urn:Role", "label": "Executive role"}]}

    monkeypatch.setattr(
        _FakeGraphService, "explorer_overview", _overview, raising=False
    )
    monkeypatch.setattr(_FakeGraphService, "explorer_catalog", _catalog, raising=False)
    return asked


def test_graph_stats_are_the_counts_the_explorer_shows(monkeypatch) -> None:
    # The graph's page reads the explorer overview. The legacy KPIs count other
    # things: 0 individuals where the page shows 249 instances.
    _patch_graph_scope(monkeypatch)
    asked = _patch_overview(
        monkeypatch,
        {
            "triples": 1881,
            "instances": 249,
            "named_individuals": 0,
            "labeled_instances": 249,
            "classes": 27,
            "predicates": 40,
            "relations": 545,
            "literal_values": 900,
            "computed_at": "2026-12-18T10:00:00+00:00",
        },
        [
            {"uri": "urn:Person", "label": "Person", "count": 29, "parents": []},
            {"uri": "urn:Role", "label": "Role", "count": 58, "parents": []},
        ],
    )
    tools = {t.name: t for t in graph_tools.graph_tools()}

    out = tools["get_graph_stats"].invoke({"graph": "sales"})

    assert asked == [
        ("ws-1", ["http://x/graph/sales"]),
        ("catalog", "ws-1", ["http://x/graph/sales"]),
    ]
    assert out["counts"] == {
        "triples": 1881,
        "instances": 249,
        "named_individuals": 0,
        "classes": 27,
        "relations": 545,
    }
    assert [c["label"] for c in out["top_classes"]] == ["Executive role", "Person"]
    assert out["computed_at"] == "2026-12-18T10:00:00+00:00"


def test_graph_stats_say_when_a_graph_is_still_being_counted(monkeypatch) -> None:
    _patch_graph_scope(monkeypatch)
    _patch_overview(monkeypatch, {"triples": None, "pending": True}, [])
    tools = {t.name: t for t in graph_tools.graph_tools()}

    out = tools["get_graph_stats"].invoke({"graph": "sales"})

    assert out["pending"] is True
    assert "counts" not in out


def test_graph_tools_stop_at_the_membership_check(monkeypatch) -> None:
    loads = _patch_graph_scope(
        monkeypatch, role={"error": "You do not have access to this workspace."}
    )
    tools = {t.name: t for t in graph_tools.graph_tools()}

    out = tools["search_graph"].invoke({"query": "Tesla"})

    assert out == {"error": "You do not have access to this workspace."}
    assert loads == []


# ── Files: drive comes from the open item, never guessed wrong ───────────────


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("my_drive:notes/a.md", ("my_drive", "notes/a.md")),
        (
            "naas_abi/my-drive/user-1/a.md",
            ("my_drive", "naas_abi/my-drive/user-1/a.md"),
        ),
        ("docs/a.md", ("workspace", "docs/a.md")),
        ("", ("workspace", "")),
    ],
)
def test_files_split_drive(value: str, expected: tuple[str, str]) -> None:
    assert files_tools._split_drive(value) == expected


def test_files_scope_stays_in_the_callers_workspace() -> None:
    other = files_tools._scoped(
        "naas_abi/workspace-drive/ws-2/secret.txt", "workspace", "user-1", "ws-1"
    )
    assert "error" in other
    mine = files_tools._scoped("docs/a.md", "workspace", "user-1", "ws-1")
    assert mine == "naas_abi/workspace-drive/ws-1/docs/a.md"
    my_drive = files_tools._scoped("a.md", "my_drive", "user-1", "ws-1")
    assert my_drive == "naas_abi/my-drive/user-1/a.md"


# ── Datasets: namespace/name from the open dataset ──────────────────────────


def test_datasets_split_uses_the_open_dataset() -> None:
    assert "No dataset is open" in datasets_tools._split("")["error"]
    _open("datasets", "dataset", "sales/orders")
    assert datasets_tools._split("") == ("sales", "orders")
    assert datasets_tools._split("hr/people") == ("hr", "people")
    assert "namespace/name" in datasets_tools._split("orders")["error"]


# ── Maps: the TypeScript catalog parses ─────────────────────────────────────


def test_maps_catalog_parser() -> None:
    text = """
const MAPS_BUILTIN_DATASETS: MapsDataset[] = [
  {
    id: 'earthquakes',
    title: 'Earthquakes',
    description: 'USGS GeoJSON feed.',
    category: 'public',
  },
  {
    id: 'wildfires',
    title: 'Wildfires',
    description:
      'EONET wildfires. It\\'s optional FIRMS.',
    category: 'public',
  },
];
"""
    layers = maps_tools.parse_maps_catalog(text)
    assert [layer["id"] for layer in layers] == ["earthquakes", "wildfires"]
    assert layers[1]["description"] == "EONET wildfires. It's optional FIRMS."


def test_maps_real_catalog_has_the_builtin_layers() -> None:
    if not maps_tools.CATALOG_PATH.is_file():
        pytest.skip("web sources not shipped")
    ids = {
        layer["id"]
        for layer in maps_tools.parse_maps_catalog(maps_tools.CATALOG_PATH.read_text())
    }
    assert {"earthquakes", "wildfires", "presence"} <= ids


# ── Settings: secret values never reach the model ───────────────────────────


def test_secret_listing_returns_names_only(monkeypatch) -> None:
    from naas_abi.tools import settings_tools

    secret = SimpleNamespace(
        key="OPENAI_API_KEY",
        category="ai",
        description="",
        masked_value="sk-...abcd",
        updated_at=None,
    )

    class _Service:
        def __init__(self, adapter):
            del adapter

        async def list_secrets(self, workspace_id):
            return [secret]

    async def _allowed(user_id, workspace_id, action, **_):
        assert action == "ListSecrets"

    monkeypatch.setattr(settings_tools, "require_action", _allowed)
    monkeypatch.setattr(
        settings_tools, "run_db", lambda fn: __import__("asyncio").run(fn(object()))
    )
    monkeypatch.setattr(
        "naas_abi.apps.nexus.apps.api.app.services.secrets.service.SecretsService",
        _Service,
    )
    tool = {t.name: t for t in settings_tools.settings_tools()}[
        "list_workspace_secret_names"
    ]
    out = tool.invoke({})

    assert out["secrets"][0]["key"] == "OPENAI_API_KEY"
    assert "abcd" not in str(out)
    assert "masked_value" not in str(out)


def test_member_list_marks_the_caller(monkeypatch) -> None:
    from datetime import UTC, datetime

    from naas_abi.apps.nexus.apps.api.app.services.workspaces.port import (
        WorkspaceMemberRecord,
    )
    from naas_abi.tools import nexus_admin_tools

    rows = [
        WorkspaceMemberRecord(
            "m1", "ws-1", "user-1", "owner", created_at=datetime(2026, 9, 1, tzinfo=UTC)
        ),
        WorkspaceMemberRecord("m2", "ws-1", "user-2", "admin"),
    ]

    class _Workspaces:
        async def require_workspace_access(self, user_id, workspace_id):
            return "owner"

        async def list_workspace_members(self, workspace_id):
            return rows

    async def _with_db(fn):
        return await fn(object())

    monkeypatch.setattr(
        nexus_admin_tools, "_workspace_service", lambda db: _Workspaces()
    )
    monkeypatch.setattr(nexus_admin_tools, "_with_db", _with_db)
    tool = {t.name: t for t in nexus_admin_tools.nexus_admin_tools()}[
        "list_workspace_members"
    ]

    out = tool.invoke({})

    assert [(r["user_id"], r["is_you"]) for r in out] == [
        ("user-1", True),
        ("user-2", False),
    ]


# ── Admin tools: every membership change is made for the asking user ────────


def test_membership_tools_pass_the_asking_user_and_report_iams_refusals(
    monkeypatch,
) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import (
        MembershipDenied,
    )
    from naas_abi.apps.nexus.apps.api.app.services.workspaces.people_port import (
        CreateOrLinkResult,
        PlatformUser,
        UserStatus,
    )
    from naas_abi.tools import nexus_admin_tools

    seen: list[tuple[str, object]] = []
    refuse = {"on": False}

    def _record(name, by):
        seen.append((name, by))
        if refuse["on"]:
            raise MembershipDenied("An admin cannot change an owner")

    class _Workspaces:
        async def get_workspace_role(self, user_id, workspace_id):
            return "admin"

        async def remove_workspace_member(self, workspace_id, user_id, *, by):
            _record("remove", by)
            return True

        async def update_workspace_member(self, workspace_id, user_id, updates, *, by):
            _record("update", by)
            return True

        async def get_workspace(self, workspace_id):
            return SimpleNamespace(id=workspace_id, organization_id="org-1")

    class _People:
        async def create_or_link(self, *, by, grant, **_kwargs):
            _record("invite", by.id)
            assert [w.admin for w in grant.workspaces] == [False]
            assert grant.level is None  # theirs, or Member for someone new
            return CreateOrLinkResult(
                user=PlatformUser(
                    "user-9", "a@b.co", None, UserStatus.INVITED, "builtin"
                ),
                created=True,
                provisioned=True,
                sign_in_email_sent=True,
                warning=None,
            )

    class _Auth:
        async def get_user(self, user_id):
            return SimpleNamespace(id=user_id, email="me@b.co", name="Me")

    async def _with_db(fn):
        return await fn(object())

    monkeypatch.setattr(
        nexus_admin_tools, "_workspace_service", lambda db: _Workspaces()
    )
    monkeypatch.setattr(nexus_admin_tools, "_people_service", lambda db: _People())
    monkeypatch.setattr(nexus_admin_tools, "_auth_service", lambda db: _Auth())

    async def _no_limits(*_args, **_kwargs):
        return None

    monkeypatch.setattr(nexus_admin_tools, "_invite_limits", _no_limits)
    monkeypatch.setattr(nexus_admin_tools, "_with_db", _with_db)
    tools = {t.name: t for t in nexus_admin_tools.nexus_admin_tools()}

    assert (
        tools["remove_workspace_member"].invoke({"user_id_to_remove": "u2"})["status"]
        == "removed"
    )
    assert (
        tools["update_workspace_member_role"].invoke(
            {"user_id_to_update": "u2", "role": "viewer"}
        )["status"]
        == "updated"
    )
    assert (
        tools["invite_workspace_member"].invoke({"email": "a@b.co"})["status"]
        == "added"
    )
    assert seen == [("remove", "user-1"), ("update", "user-1"), ("invite", "user-1")]

    refuse["on"] = True
    out = tools["remove_workspace_member"].invoke({"user_id_to_remove": "u2"})
    assert out == {"error": "An admin cannot change an owner"}
