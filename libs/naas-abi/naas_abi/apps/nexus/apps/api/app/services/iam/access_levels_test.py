"""Access levels: Nexus features and core services kept apart; a cap (Deny) or a grant
(Allow) read back as the level it was written with; the rest of a policy kept."""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.iam import access_levels as levels

DOC = {"version": "2026-10-13", "statements": []}


def test_features_and_core_services_are_apart():
    features = {g.name for g in levels.groups("feature")}
    services = {g.name for g in levels.groups("service")}
    assert {"graph", "files", "chat"} <= features
    assert {"triple_store", "object_storage", "vector_store", "secret"} <= services
    assert all(a.action.startswith("nexus:") for g in levels.groups("feature") for a in g.actions)
    assert not any(
        a.action.startswith("nexus:") for g in levels.groups("service") for a in g.actions
    )
    # A workspace names what it holds: no pattern beyond ${scope}.
    assert all(r.startswith("${scope}/") for g in levels.groups() for r in g.resources())


def test_a_cap_denies_what_is_above_its_level_and_reads_back():
    doc = levels.with_levels(DOC, "cap", {"feature:graph": "read", "service:triple_store": "none"})
    graph, store = doc["statements"]
    assert graph["effect"] == "Deny" and "nexus:CreateView" in graph["actions"]
    assert "nexus:GetView" not in graph["actions"]
    assert store["sid"] == "AccessLevelCap2"
    assert store["resources"] == [
        "${scope}/triple_store:*",
        "${scope}/work:project/*/triple_store:*",
    ]
    read = levels.levels_of(doc, "cap")
    assert read["feature:graph"] == "read" and read["service:triple_store"] == "none"
    # No cap: the highest level.
    assert read["feature:chat"] == levels.group("feature:chat").choices("cap")[-1]


def test_a_grant_allows_up_to_its_level_and_reads_back():
    doc = levels.with_levels(DOC, "grant", {"service:secret": "write"})
    (statement,) = doc["statements"]
    assert statement["effect"] == "Allow" and statement["sid"] == "AccessLevelGrant"
    assert levels.levels_of(doc, "grant")["service:secret"] == "write"
    assert levels.levels_of(doc, "grant")["service:vector_store"] == "none"


def test_rewriting_keeps_the_other_statements():
    other = {
        "sid": "OfferFeatures",
        "effect": "Allow",
        "actions": ["nexus:UseFeature"],
        "resources": ["${scope}/nexus:feature/chat"],
    }
    doc = levels.with_levels({**DOC, "statements": [other]}, "cap", {"feature:graph": "read"})
    doc = levels.with_levels(doc, "cap", {"feature:graph": "write"})
    assert doc["statements"] == [other]


def test_none_denies_the_feature_itself_even_one_with_no_action_of_its_own():
    slides = levels.group("feature:slides")
    assert slides is not None and slides.choices("cap") == ["none", "read"]
    doc = levels.with_levels(DOC, "cap", {"feature:slides": "none", "feature:graph": "read"})
    denied = {
        a
        for s in doc["statements"]
        for a in s["actions"]
        if "${scope}/nexus:feature/slides" in s["resources"]
    }
    assert denied == {"nexus:UseFeature"}
    read = levels.levels_of(doc, "cap")
    # Each feature's UseFeature is told apart by the feature it names.
    assert read["feature:slides"] == "none" and read["feature:graph"] == "read"
    assert read["feature:documents"] == "read"


def test_agent_sessions_are_a_service_group():
    group = levels.group("service:agent_session")
    assert group is not None and group.label == "Agent sessions"
    assert {a.action for a in group.actions} >= {
        "agent_session:StartSession",
        "agent_session:GetSession",
        "agent_session:ListAllSessions",
    }


def test_work_is_a_service_group_with_its_projects():
    group = levels.group("service:work")
    assert group is not None and group.label == "Work"
    actions = {a.action for a in group.actions}
    assert actions >= {
        "work:ListTasks",
        "work:CreateTask",
        "work:ApproveStage",
        "work:UpdateWorkflow",
        "work:ListProjects",
        "work:CreateProject",
        "work:UpdateProject",
        "work:DeleteProject",
    }
    assert group.resources() == ["${scope}/work:*"]
    assert group.choices("cap") == ["none", "read", "write", "admin"]


def test_a_read_cap_on_work_refuses_the_project_writes_to_an_admin():
    from naas_abi_core.engine.call_context import as_service_account
    from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
    from naas_abi_core.services.iam.IAMService import IAMService
    from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness
    from naas_abi_core.services.work.iam_catalog import CATALOG

    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    iam._register_catalog(NEXUS)
    iam._register_catalog(CATALOG)
    h = IAMHarness(iam)
    workspace = h.register()
    with as_service_account("engine"):
        project = iam.register_container("work", "project", "7", parent=workspace).name
    admin = h.user("ada")
    h.attach("builtin.admin", admin.id, workspace)
    with as_service_account("engine"):
        cap = iam.create_policy(
            "Work read only",
            {
                "version": "2026-10-13",
                "statements": levels.statements({"service:work": "read"}, "cap"),
            },
        )
        iam.attach_policy(cap.id, admin.id, workspace)

    def allowed(action: str, name: str) -> bool:
        return h.allowed(f"work:{action}", name, admin)

    assert not allowed("CreateProject", f"{workspace}/work:project/8")
    assert not allowed("UpdateProject", project)
    assert not allowed("DeleteProject", project)
    assert not allowed("CreateTask", f"{project}/work:task/-")
    assert allowed("GetProject", project)
    assert allowed("ListProjects", project)
    assert allowed("GetTask", f"{project}/work:task/3")


IN_A_PROJECT = "${scope}/work:project/*/agent_session:*"


def test_a_service_s_level_names_its_resources_in_the_projects_too():
    """A project is a part of its workspace (``parent_roles``): a role of the workspace reaches
    the agent sessions of its runs, so a limit and a grant name them."""
    for mode, level in (("cap", "read"), ("grant", "write")):
        (statement,) = levels.statements({"service:agent_session": level}, mode)
        assert statement["resources"] == ["${scope}/agent_session:*", IN_A_PROJECT]
        doc = levels.with_levels(DOC, mode, {"service:agent_session": level})
        assert levels.levels_of(doc, mode)["service:agent_session"] == level
    # A feature's actions are on what the workspace itself holds.
    assert not any("work:project" in r for g in levels.groups("feature") for r in g.resources())


def _written_before(document):
    """``document`` as it was written when a level named the workspace's own resources alone."""
    return {
        **document,
        "statements": [
            {**s, "resources": [r for r in s["resources"] if "work:project" not in r]}
            for s in document["statements"]
        ],
    }


def test_a_level_written_before_gets_the_projects_and_reads_back_the_same():
    other = {
        "sid": "OfferFeatures",
        "effect": "Allow",
        "actions": ["nexus:UseFeature"],
        "resources": ["${scope}/nexus:feature/chat"],
    }
    for mode, chosen in (
        (
            "cap",
            {"service:agent_session": "read", "service:secret": "none", "feature:graph": "read"},
        ),
        ("grant", {"service:agent_session": "write", "service:work": "read"}),
    ):
        now = levels.with_levels({**DOC, "statements": [other]}, mode, chosen)
        before = _written_before(now)
        assert before != now
        assert levels.levels_of(before, mode) == levels.levels_of(now, mode)
        assert levels.with_parts(before) == now
        # Up to date: nothing to write.
        assert levels.with_parts(now) is None


def test_the_upgrade_of_a_level_adds_no_action():
    """A level written when its service had fewer actions keeps those it names: the upgrade
    takes nothing more from anybody, and gives nothing more."""
    (statement,) = levels.statements({"service:agent_session": "read"}, "cap")
    fewer = {
        **statement,
        "actions": ["agent_session:StartSession"],
        "resources": ["${scope}/agent_session:*"],
    }
    upgraded = levels.with_parts({**DOC, "statements": [fewer]})
    assert upgraded is not None
    assert upgraded["statements"] == [
        {**fewer, "resources": ["${scope}/agent_session:*", IN_A_PROJECT]}
    ]


def test_a_statement_of_no_level_is_not_upgraded():
    own = {
        "sid": "Ours",
        "effect": "Deny",
        "actions": ["agent_session:StartSession"],
        "resources": ["${scope}/agent_session:*"],
    }
    assert levels.with_parts({**DOC, "statements": [own]}) is None
