"""A workspace's access policy is an allow-list of what it offers
(``workspace_offer``): a module offered in W is reachable in W and nowhere else, and
a module added to the platform reaches no workspace until it is added. A real IAM:
nothing about who may do what is mocked."""

from __future__ import annotations

from dataclasses import replace

import pytest
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.services.iam import container_defaults
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    NOTHING_SID,
    not_held,
    nothing_document,
    plan_and_apply,
    sync,
    widen_offer,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    nexus_resource,
    org_container,
    scoped_resource,
    workspace_container,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.ontologies_offer import with_every_file
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    WHOLE_MODULE,
    Known,
    Offer,
    OrgFiles,
    ceiling_of,
    in_offer_form,
    instances_only,
    item_pattern,
    offer_document,
    offer_from_seed,
    offer_of,
    offer_section,
    partly_denied,
    refused_part,
    with_offer,
    within_ceiling,
    within_organization,
    without_denied,
)
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.services.iam import module_scopes
from naas_abi_core.services.iam.policy import MAX_PATTERNS, parse_policy_document

W = workspace_container("acme", "w")
W2 = workspace_container("acme", "w2")


def _scope(type_name: str, module: str, name: str, container: str) -> str:
    return module_scopes.scope_resource(type_name, module, name, container=container)


# -- the document --------------------------------------------------------------------------


def test_an_offer_is_written_in_sections_and_read_back():
    offer = Offer.of(
        agents=[("acme.sales", "SalesAgent")],
        apps=[("acme.sales", "board")],
        modules=["shared.search"],
        features=["chat", "files"],
    )
    document = offer_document(offer)
    sids = [s["sid"] for s in document["statements"]]
    assert sids == [
        "OfferAgents",
        "OfferApps",
        "OfferWorkflows",
        "OfferPipelines",
        "OfferJobs",
        "OfferFeatures",
    ]
    agents = document["statements"][0]
    assert agents["actions"] == ["module:UseAgent"]
    # One item by name, a shared module whole: never every module.
    assert agents["resources"] == [
        "${scope}/module:agent/acme.sales/SalesAgent",
        "${scope}/module:agent/shared.search/*",
    ]
    assert document["statements"][2]["actions"] == [
        "module:RunWorkflow",
        "module:ReadWorkflowRuns",
        "module:ReadAllWorkflowRuns",
    ]
    jobs = document["statements"][4]
    assert jobs["actions"] == ["module:RunJob", "module:ReadJobRuns"]
    assert jobs["resources"] == ["${scope}/module:job/shared.search/*"]
    assert offer_of(document) == offer
    assert in_offer_form(document)
    assert offer.offers("workflows", "shared.search", "nightly")
    assert not offer.offers("agents", "acme.sales", "OtherAgent")


def test_a_section_past_the_pattern_limit_is_written_in_parts_and_read_back():
    agents = [("acme.sales", f"Agent{i:03}") for i in range(2 * MAX_PATTERNS + 50)]
    offer = Offer.of(agents=agents, features=["chat"])
    document = offer_document(offer)
    sids = [s["sid"] for s in document["statements"]]
    assert sids == ["OfferAgents", "OfferAgents2", "OfferAgents3", "OfferFeatures"]
    assert [len(s["resources"]) for s in document["statements"]] == [100, 100, 50, 1]
    parse_policy_document(document)
    assert offer_of(document) == offer
    assert in_offer_form(document)
    # A smaller offer replaces every part.
    smaller = Offer.of(agents=agents[:3])
    assert [s["sid"] for s in with_offer(document, smaller)["statements"]] == ["OfferAgents"]
    assert offer_section("OfferAgents3") == "OfferAgents"
    for sid in ("OfferAgents1", "OfferAgents02", "OfferAgentsX", "Older", None):
        assert offer_section(sid) is None


def test_nothing_offered_is_the_nothing_document_and_other_statements_are_kept():
    assert offer_document(Offer()) == nothing_document()
    assert in_offer_form(nothing_document())
    older = {
        "version": "2026-10-13",
        "statements": [
            {
                "sid": "Older",
                "effect": "Allow",
                "actions": ["module:UseAgent"],
                "resources": ["${scope}/module:agent/*"],
            },
            {
                "sid": "TurnedOff",
                "effect": "Deny",
                "actions": ["module:UseAgent"],
                "resources": ["${scope}/module:agent/other/X"],
            },
        ],
    }
    # A ceiling of an older version is no allow-list: the access migration's.
    assert not in_offer_form(older)
    written = with_offer(older, Offer.of(features=["chat"]))
    assert [s["sid"] for s in written["statements"]] == ["Older", "TurnedOff", "OfferFeatures"]
    assert with_offer(nothing_document(), Offer()) == nothing_document()
    assert item_pattern("apps", "a b", "x/y") == "${scope}/module:app/a%20b/x%2Fy"


def test_a_cap_beside_the_offer_keeps_it_an_offer():
    """Issue #1974: the access levels' caps (``AccessLevelCap``, Deny) live in "<W> access"
    beside the offer; the policy stays an allow-list, read as the same offer, and a rewrite
    of the offer keeps the caps."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import access_levels

    offer = Offer.of(agents=[("acme.sales", "SalesAgent")], features=["chat", "files"])
    capped = access_levels.with_levels(
        offer_document(offer), "cap", {"feature:graph": "read", "service:triple_store": "read"}
    )
    caps = [s for s in capped["statements"] if s["sid"].startswith(access_levels.CAP_SID)]
    assert [s["sid"] for s in caps] == ["AccessLevelCap", "AccessLevelCap2"]
    assert in_offer_form(capped)
    assert offer_of(capped) == offer
    rewritten = with_offer(capped, offer.merged(Offer.of(features=["datasets"])))
    assert [s for s in rewritten["statements"] if s in caps] == caps
    assert in_offer_form(rewritten)

    # Only a cap's own shape: a Deny under no section, a cap that allows, or a grant
    # (another policy's) is still no allow-list.
    for stray in (
        {**caps[0], "sid": "TurnedOff"},
        {**caps[0], "effect": "Allow"},
        {**caps[0], "sid": access_levels.GRANT_SID, "effect": "Allow"},
    ):
        assert not in_offer_form({**capped, "statements": [*capped["statements"], stray]})


def test_the_seed_resolves_its_agents_and_names_what_it_cannot():
    offer, unresolved = offer_from_seed(
        agents=["acme.sales SalesAgent", "gone.module GoneAgent"],
        apps=["acme.sales:board"],
        modules=["shared.search"],
        features=["chat"],
        resolve_agent=lambda ref: ("acme.sales", "SalesAgent") if ref.startswith("acme") else None,
        resolve_app=lambda app_id: ("acme.sales", "board"),
    )
    assert unresolved == ["gone.module GoneAgent"]
    assert offer.agents == {("acme.sales", "SalesAgent"), ("shared.search", "*")}
    assert offer.apps == {("acme.sales", "board"), ("shared.search", "*")}
    assert offer.features == {"chat"}


# -- in IAM ----------------------------------------------------------------------------------


@pytest.fixture
def world():
    nexus = NexusIam(FeatureFlagsConfig(enabled_features=["chat"]), features_with_roles=False)
    nexus.workspace("acme", "w")
    nexus.workspace("acme", "w2")
    for scope in (W, W2):
        nexus.grant("olivia", "admin", scope)
    with nexus.installed():
        yield nexus


def _uses(nexus: NexusIam, user: str, resource: str, action: str = "module:UseAgent") -> bool:
    with use_call_context(NexusIam.context(user)):
        return nexus.iam.authorize(action, resource).allowed


def _make(nexus: NexusIam, offers: dict[str, Offer]):
    """Acme, W and W2 as the start-up pass makes them, W2 with no seed."""
    workspaces = {"w": ("acme", "W"), "w2": ("acme", "W2")}
    with as_service_account("api"):
        made, report = plan_and_apply(nexus.iam, {"acme": "Acme"}, workspaces, {}, offers)
    records = {record.container: record for record in made}
    holders = container_defaults.holders_by_container(nexus.iam)
    with as_service_account("api"):
        for record in made:
            sync(nexus.iam, record, holders.get(record.container, {}))
    return records, report


def test_a_module_turned_on_in_w_only_is_reachable_in_w_not_in_w2(world):
    seeded = Offer.of(modules=["acme.sales"], features=["chat"])
    records, report = _make(world, {"w": seeded})
    assert not report.failed
    # The seed is in W's allow-list and its organization's, which bounds it.
    assert set(report.offered) == {org_container("acme")}
    with as_service_account("api"):
        org_access = world.iam.get_policy(records[org_container("acme")].access_policy_id)
        w_access = world.iam.get_policy(records[W].access_policy_id)
        w2_access = world.iam.get_policy(records[W2].access_policy_id)
    assert offer_of(org_access.document) == seeded
    assert offer_of(w_access.document) == seeded
    assert [s.sid for s in w2_access.document.statements] == [NOTHING_SID]

    sales = ("agent", "acme.sales", "SalesAgent")
    assert _uses(world, "olivia", _scope(*sales, W))
    assert not _uses(world, "olivia", _scope(*sales, W2))
    # The module's workflows come with it, in W only.
    assert _uses(
        world, "olivia", _scope("workflow", "acme.sales", "nightly", W), "module:RunWorkflow"
    )
    # A module added to the platform reaches no workspace until it is offered.
    assert not _uses(world, "olivia", _scope("agent", "new.module", "NewAgent", W))
    # The feature W offers is used there, nowhere else.
    chat = "nexus:UseFeature"
    assert _uses(world, "olivia", nexus_resource("feature", container=W, id="chat"), chat)
    assert not _uses(world, "olivia", nexus_resource("feature", container=W2, id="chat"), chat)

    # Offered in W2 later: reachable there too.
    with as_service_account("api"):
        assert widen_offer(
            world.iam, records[W2].access_policy_id, Offer.of(modules=["acme.sales"])
        )
        # Adding what is offered already changes nothing.
        assert not widen_offer(world.iam, records[W].access_policy_id, seeded)
    assert _uses(world, "olivia", _scope(*sales, W2))


def test_widening_an_organization_writes_nothing_it_allows_already(world):
    """Issue #2162: an organization's seeds named again what its whole modules and its
    every-file statement allowed, past ``MAX_DOCUMENT_BYTES``."""
    records, report = _make(world, {"w": Offer.of(modules=["acme.sales"], features=["chat"])})
    assert not report.failed
    org = records[org_container("acme")].access_policy_id
    with as_service_account("api"):
        policy = world.iam.get_policy(org)
        world.iam.update_policy(
            policy.id,
            expected_revision=policy.revision,
            document=with_every_file(policy.document, True),
        )
        before = world.iam.get_policy(org).document.to_dict()
        covered = Offer.of(
            agents=[("acme.sales", "SalesAgent"), ("acme.sales", "OtherAgent")],
            apps=[("acme.sales", "Board")],
            ontologies=[f"acme:file{i}.ttl" for i in range(50)],
        )
        assert not widen_offer(world.iam, org, covered)
        assert world.iam.get_policy(org).document.to_dict() == before
        # What it does not allow yet is still added.
        assert widen_offer(world.iam, org, Offer.of(agents=[("acme.hr", "HrAgent")]))
        after = offer_of(world.iam.get_policy(org).document)
    assert after.agents == {("acme.sales", WHOLE_MODULE), ("acme.hr", "HrAgent")}
    assert not after.ontologies


def test_not_held_keeps_what_a_whole_module_or_every_file_does_not_allow():
    held = Offer.of(modules=["acme.sales"], ontologies=["acme:a.ttl"])
    offer = Offer.of(
        agents=[("acme.sales", "SalesAgent"), ("acme.hr", "HrAgent")],
        ontologies=["acme:a.ttl", "acme:b.ttl"],
        features=["chat"],
    )
    assert not_held(offer, held, every_file=False) == Offer.of(
        agents=[("acme.hr", "HrAgent")], ontologies=["acme:a.ttl", "acme:b.ttl"], features=["chat"]
    )
    assert not_held(offer, held, every_file=True) == Offer.of(
        agents=[("acme.hr", "HrAgent")], features=["chat"]
    )


def test_a_workspace_offering_more_agents_than_one_statement_holds_reaches_each(world):
    agents = [("acme.sales", f"Agent{i:03}") for i in range(MAX_PATTERNS + 50)]
    records, report = _make(world, {"w": Offer.of(agents=agents)})
    assert not report.failed
    with as_service_account("api"):
        w_access = world.iam.get_policy(records[W].access_policy_id)
    assert [s.sid for s in w_access.document.statements] == ["OfferAgents", "OfferAgents2"]
    for module, name in (agents[0], agents[-1]):
        assert _uses(world, "olivia", _scope("agent", module, name, W))
        assert not _uses(world, "olivia", _scope("agent", module, name, W2))


def test_a_reseed_adds_the_seeds_instances_never_its_features(world):
    records, _report = _make(world, {"w": Offer.of(agents=[("acme.sales", "SalesAgent")])})
    known = dict(records)
    again = Offer.of(
        agents=[("acme.sales", "SalesAgent"), ("acme.sales", "Helper")], features=["chat"]
    )
    with as_service_account("api"):
        _made, report = plan_and_apply(
            world.iam,
            {"acme": "Acme"},
            {"w": ("acme", "W"), "w2": ("acme", "W2")},
            known,
            {"w": again},
        )
        w_access = world.iam.get_policy(records[W].access_policy_id)
        org_access = world.iam.get_policy(records[org_container("acme")].access_policy_id)
    assert set(report.offered) == {W, org_container("acme")}
    assert offer_of(w_access.document).agents == again.agents
    assert offer_of(w_access.document).features == frozenset()
    assert offer_of(org_access.document).features == {"chat"}


def test_a_seeded_workspace_is_made_with_its_graphs_its_organization_never_given_them(world):
    """A configured workspace's graphs (``graphs_offer.configured_graphs``) are in its own
    access policy when it is made; its organization's offer, which takes the seed, takes
    none of them, and a re-seed never adds them."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import given_graphs
    from naas_abi.apps.nexus.graph_policy_config import WorkspaceGraphPolicyConfig

    graphs = Offer(
        **given_graphs.fields_of(
            WorkspaceGraphPolicyConfig(read_all=True, read=["urn:a"], allow_create=False),
            container=W,
        )
    )
    seeded = Offer.of(features=["chat"]).merged(graphs)
    records, report = _make(world, {"w": seeded})
    assert not report.failed
    with as_service_account("api"):
        w_access = world.iam.get_policy(records[W].access_policy_id)
        org_access = world.iam.get_policy(records[org_container("acme")].access_policy_id)
    assert offer_of(w_access.document) == seeded
    assert offer_of(org_access.document) == Offer.of(features=["chat"])
    with as_service_account("api"):
        plan_and_apply(
            world.iam, {"acme": "Acme"}, {"w": ("acme", "W")}, dict(records), {"w": seeded}
        )
        org_access = world.iam.get_policy(records[org_container("acme")].access_policy_id)
    assert offer_of(org_access.document) == Offer.of(features=["chat"])


def test_search_sources_are_a_section_of_their_own():
    offer = Offer.of(features=["search"], search_sources=["chat", "web.wikipedia"])
    document = offer_document(offer)
    assert [s["sid"] for s in document["statements"]] == ["OfferFeatures", "OfferSearchSources"]
    sources = document["statements"][1]
    assert sources["actions"] == ["nexus:UseSearchSource"]
    assert sources["resources"] == [
        "${scope}/nexus:search_source/chat",
        "${scope}/nexus:search_source/web.wikipedia",
    ]
    assert offer_of(document) == offer
    assert in_offer_form(document)
    assert offer_section("OfferSearchSources2") == "OfferSearchSources"
    assert Offer.of(search_sources=["chat"]).merged(
        Offer.of(search_sources=["maps"])
    ).search_sources == {"chat", "maps"}
    assert Offer.of(search_sources=["chat", "maps"]).without(
        Offer.of(search_sources=["maps"])
    ).search_sources == {"chat"}
    assert not Offer.of(search_sources=["chat"]).is_empty()


def test_ontologies_are_a_section_named_by_their_refs():
    offer = Offer.of(ontologies=["adqcc:AdqccOntology.ttl", "bfo:bfo-core.ttl"])
    document = offer_document(offer)
    assert [s["sid"] for s in document["statements"]] == ["OfferOntologies"]
    assert document["statements"][0]["actions"] == ["nexus:UseOntology"]
    assert offer_of(document) == offer
    many = Offer.of(ontologies=[f"m:o{i:03}.ttl" for i in range(MAX_PATTERNS + 5)])
    assert [s["sid"] for s in offer_document(many)["statements"]] == [
        "OfferOntologies",
        "OfferOntologies2",
    ]
    assert offer_of(offer_document(many)) == many


def test_the_files_given_outside_the_workspace_are_sections_of_the_offer():
    """Organization, Platform and System Files are given sections: absolute names (no
    ``${scope}``), each its Nexus half and its object storage half, read back as modes."""
    offer = Offer.of(
        features=["files"],
        org_files=OrgFiles("acme", "write"),
        platform_files="read",
        system_files="read",
    )
    document = offer_document(offer)
    assert [s["sid"] for s in document["statements"]] == [
        "OfferFeatures",
        "GivenOrgFiles",
        "GivenOrgFiles2",
        "GivenPlatformFiles",
        "GivenPlatformFiles2",
        "GivenSystemFiles",
        "GivenSystemFiles2",
    ]
    given = [s for s in document["statements"] if s["sid"].startswith("Given")]
    assert all("${" not in r for s in given for r in s["resources"])
    org = given[0]
    assert org["actions"] == [
        "nexus:ListOrgFiles",
        "nexus:GetOrgFile",
        "nexus:PutOrgFile",
        "nexus:DeleteOrgFile",
    ]
    assert org["resources"] == [
        "abi:nexus:organization/acme/nexus:file/organization",
        "abi:nexus:organization/acme/nexus:file/organization/*",
    ]
    assert given[3]["resources"] == [
        "abi:object_storage:object/naas_abi/platform-drive",
        "abi:object_storage:object/naas_abi/platform-drive/*",
    ]
    assert "object_storage:PutObject" not in given[3]["actions"]
    assert offer_of(document) == offer
    assert in_offer_form(document)
    assert offer_section("GivenPlatformFiles2") == "GivenPlatformFiles"
    parse_policy_document(document)
    # The wider mode wins a merge; ``without`` takes a section given as wide.
    assert (
        Offer.of(platform_files="read").merged(Offer.of(platform_files="write")).platform_files
        == "write"
    )
    assert Offer.of(platform_files="read").without(Offer.of(platform_files="write")) == Offer()
    assert not Offer.of(system_files="read").is_empty()
    # Rewriting the sections keeps the rest; a section turned off is gone.
    narrowed = with_offer(document, replace(offer_of(document), platform_files=None))
    assert offer_of(narrowed) == replace(offer, platform_files=None)
    assert not any(s["sid"].startswith("GivenPlatformFiles") for s in narrowed["statements"])
    # System Files is read only.
    with pytest.raises(ValueError, match="System Files"):
        offer_document(Offer.of(system_files="write"))
    # A re-seed adds instances, never a given section.
    assert instances_only(offer).is_empty()


def test_the_graphs_given_and_closed_are_sections_of_the_offer():
    """The Graphs part: given Allows on absolute names (read, write, every graph of the
    organization), in parts past the pattern limit, and the Denies W writes within
    ``${scope}``, read back as they were."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import given_graphs

    many = [f"urn:graph:g{i:03}" for i in range(120)]
    read = frozenset(n for iri in many for n in given_graphs.anywhere_names(iri))
    write = frozenset({given_graphs.name_in(W2, "urn:graph:g000")})
    closed = frozenset(
        {given_graphs.closed_name(given_graphs.NEW_GRAPH), given_graphs.closed_name("urn:x")}
    )
    offer = Offer.of(
        features=["files"],
        graphs_read=read,
        graphs_write=write,
        graphs_all=frozenset(given_graphs.read_all_names(W)),
        graphs_no_create=True,
        graphs_closed=closed,
    )
    document = offer_document(offer)
    sids = [s["sid"] for s in document["statements"]]
    assert sids == [
        "OfferFeatures",
        "GivenGraphs",
        "GivenGraphs2",
        "GivenGraphs3",
        "GivenGraphsWrite",
        "GivenGraphsAll",
        "OfferGraphsDeny",
        "OfferGraphsDeny2",
    ]
    by_sid = {s["sid"]: s for s in document["statements"]}
    assert by_sid["GivenGraphs"]["actions"] == given_graphs.READ_ACTIONS
    assert "triple_store:DropGraph" not in given_graphs.READ_ACTIONS + given_graphs.WRITE_ACTIONS
    assert "triple_store:ClearGraph" not in given_graphs.WRITE_ACTIONS
    assert by_sid["GivenGraphsWrite"]["actions"] == ["triple_store:Insert", "triple_store:Remove"]
    assert set(by_sid["GivenGraphsAll"]["resources"]) == {
        "abi:nexus:organization/acme/*/triple_store:graph/*",
        "abi:nexus:organization/acme/triple_store:graph/*",
        "abi:triple_store:graph/http%3A%2F%2Fontology.naas.ai%2Fgraph%2Fschema",
        "abi:*/triple_store:graph/http%3A%2F%2Fontology.naas.ai%2Fgraph%2Fschema",
    }
    assert by_sid["OfferGraphsDeny"] == {
        "sid": "OfferGraphsDeny",
        "effect": "Deny",
        "actions": ["triple_store:CreateGraph"],
        "resources": ["${scope}/triple_store:graph/*"],
    }
    assert by_sid["OfferGraphsDeny2"]["effect"] == "Deny"
    allows = [s for s in document["statements"] if s["sid"].startswith("GivenGraphs")]
    assert all("${" not in r for s in allows for r in s["resources"])
    denies = [s for s in document["statements"] if s["effect"] == "Deny"]
    assert all(r.startswith("${scope}/") for s in denies for r in s["resources"])
    parse_policy_document(document)
    assert offer_of(document) == offer
    assert in_offer_form(document)
    assert offer_section("GivenGraphsWrite") == "GivenGraphsWrite"
    assert offer_section("OfferGraphsDeny2") == "OfferGraphsDeny"
    # Only W's Denies may be Denies: a Deny in another section is not the offer's form.
    stray = {**document, "statements": [*document["statements"]]}
    stray["statements"][1] = {**stray["statements"][1], "effect": "Deny"}
    assert not in_offer_form(stray)
    # Merged keeps what either says, ``without`` takes the other's names away.
    assert Offer.of(graphs_read=read).merged(Offer.of(graphs_write=write)) == Offer.of(
        graphs_read=read, graphs_write=write
    )
    assert offer.merged(Offer.of(features=["chat"])).graphs_closed == closed
    assert offer.without(offer).is_empty()
    assert not Offer.of(graphs_no_create=True).is_empty()
    # Rewriting the sections keeps the rest; a re-seed never adds them.
    narrowed = with_offer(document, replace(offer, graphs_read=frozenset()))
    assert offer_of(narrowed) == replace(offer, graphs_read=frozenset())
    assert instances_only(offer).is_empty()


def test_a_graph_configuration_becomes_the_graphs_sections_and_back():
    from naas_abi.apps.nexus.apps.api.app.services.iam import given_graphs
    from naas_abi.apps.nexus.graph_policy_config import (
        NEXUS_IDENTITY_GRAPH,
        SCHEMA_GRAPH,
        WorkspaceGraphPolicyConfig,
    )

    config = WorkspaceGraphPolicyConfig(
        read=["urn:a", SCHEMA_GRAPH, NEXUS_IDENTITY_GRAPH],
        write=["urn:b"],
        include_owned=False,
    )
    fields = given_graphs.fields_of(config, container=W, owned={"urn:mine", "urn:a"})
    assert given_graphs.iris_of(fields["graphs_read"]) == {"urn:a", "urn:b", SCHEMA_GRAPH}
    assert fields["graphs_read"] >= set(given_graphs.anywhere_names("urn:a"))
    assert given_graphs.iris_of(fields["graphs_write"]) == {"urn:b"}
    assert fields["graphs_no_create"] is True
    # Its own graphs are closed but the one it shares with itself, and a new one.
    assert given_graphs.iris_of(fields["graphs_closed"]) == {"urn:mine", given_graphs.NEW_GRAPH}
    back = given_graphs.config_of(fields)
    assert back == WorkspaceGraphPolicyConfig(
        read=sorted(["urn:a", "urn:b", SCHEMA_GRAPH]),
        write=["urn:b"],
        include_owned=False,
        allow_create=False,
    )
    # A change keeps the names of the graphs that stay; a new one is named by ``name_of``.
    changed = given_graphs.fields_of(
        WorkspaceGraphPolicyConfig(read=["urn:a", "urn:c"]),
        container=W,
        name_of=lambda iri: [given_graphs.name_in(W2, iri)],
        current=fields,
    )
    assert changed["graphs_read"] == {
        *given_graphs.anywhere_names("urn:a"),
        given_graphs.name_in(W2, "urn:c"),
    }
    assert changed["graphs_closed"] == frozenset() and changed["graphs_no_create"] is False
    # Reading every graph: the organization's, kept as it is named.
    every = given_graphs.fields_of(WorkspaceGraphPolicyConfig(read_all=True), container=W)
    assert every["graphs_all"] == set(given_graphs.read_all_names(W))
    assert given_graphs.config_of(every).read_all
    solo = given_graphs.read_all_names(workspace_container(None, "solo"))
    assert solo[0] == "abi:nexus:workspace/solo/triple_store:graph/*"
    assert given_graphs.summary(fields) == {
        "read": 3,
        "write": 1,
        "organization": 0,
        "read_all": False,
        "write_all": False,
        "include_owned": False,
        "allow_create": False,
    }


def test_writing_every_graph_is_one_section_of_the_offer_and_needs_reading_every_graph():
    """``write_all`` writes what ``read_all`` reads, the schema graph excepted: one
    Allow on the organization's patterns, whatever the number of graphs."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import given_graphs
    from naas_abi.apps.nexus.graph_policy_config import SCHEMA_GRAPH, WorkspaceGraphPolicyConfig

    with pytest.raises(ValueError, match="read_all"):
        WorkspaceGraphPolicyConfig(write_all=True)
    config = WorkspaceGraphPolicyConfig(read_all=True, write_all=True)
    fields = given_graphs.fields_of(config, container=W)
    assert fields["graphs_write_all"] == set(given_graphs.write_all_names(W))
    assert not fields["graphs_write_all"] & set(given_graphs.anywhere_names(SCHEMA_GRAPH))
    assert given_graphs.config_of(fields) == config
    assert given_graphs.summary(fields)["write_all"] is True
    offer = Offer(**fields)
    document = offer_document(offer)
    by_sid = {s["sid"]: s for s in document["statements"]}
    assert by_sid["GivenGraphsWriteAll"]["actions"] == given_graphs.WRITE_ACTIONS
    assert offer_of(document) == offer
    # Reading every graph no more: writing them goes too.
    off = given_graphs.fields_of(WorkspaceGraphPolicyConfig(), container=W, current=fields)
    assert off["graphs_write_all"] == frozenset()


def test_models_are_a_section_and_the_default_one_a_statement_of_its_own():
    """``OfferModels`` names the chat models a workspace uses (``*``: every model the
    person's model set allows); ``OfferDefaultModel`` the one an agent whose model is
    not offered there switches to."""
    offer = Offer.of(models=["qwen-3.8", "openai/gpt-x"], default_model="qwen-3.8")
    document = offer_document(offer)
    assert [s["sid"] for s in document["statements"]] == ["OfferModels", "OfferDefaultModel"]
    models, default = document["statements"]
    assert models["actions"] == default["actions"] == ["nexus:UseModel"]
    assert models["resources"] == [
        "${scope}/nexus:model/openai%2Fgpt-x",
        "${scope}/nexus:model/qwen-3.8",
    ]
    assert default["resources"] == ["${scope}/nexus:model/qwen-3.8"]
    assert offer_of(document) == offer
    assert in_offer_form(document)

    every = Offer.of(models=["*"])
    every_document = offer_document(every)
    assert every_document["statements"][0]["resources"] == ["${scope}/nexus:model/*"]
    assert offer_of(every_document) == every
    assert not Offer.of(default_model="qwen-3.8").is_empty()


def test_merging_and_removing_models_keep_a_default_that_is_still_offered():
    a = Offer.of(models=["qwen-3.8"], default_model="qwen-3.8")
    b = Offer.of(models=["gpt-x"], default_model="gpt-x")
    merged = a.merged(b)
    assert merged.models == {"qwen-3.8", "gpt-x"} and merged.default_model == "qwen-3.8"
    assert Offer.of().merged(b).default_model == "gpt-x"
    less = merged.without(Offer.of(models=["qwen-3.8"], default_model="qwen-3.8"))
    assert less.models == {"gpt-x"} and less.default_model is None
    # The models are a setting: a re-seed adds instances only.
    assert instances_only(a).models == frozenset() and instances_only(a).default_model is None


def test_a_new_workspace_offers_every_model():
    offer = container_defaults.new_workspace_offer(None, None)
    assert offer.models == {"*"} and offer.default_model is None


# -- the Maps part -------------------------------------------------------------------------


def test_the_maps_given_and_closed_are_sections_of_the_offer():
    """The Maps part: given Allows on absolute names (every deployment feed, a basemap by
    id, a feed another workspace shares), in parts past the pattern limit, and the Denies
    W writes within ``${scope}``, read back as they were; merged and taken away as the
    graphs are; never what a re-seed adds."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import given_maps

    shared = frozenset(
        given_maps.shared_name(W2, "layout", f"f{i:03}") for i in range(MAX_PATTERNS + 1)
    )
    given = shared | {given_maps.every_name("layout"), given_maps.platform_name("basemap", "osm")}
    closed = frozenset({given_maps.closed_name("layout", "narrowed")})
    offer = Offer.of(features=["maps"], maps=given, maps_closed=closed)
    document = offer_document(offer)
    assert [s["sid"] for s in document["statements"]] == [
        "OfferFeatures",
        "GivenMaps",
        "GivenMaps2",
        "GivenBasemaps",
        "OfferMapsDeny",
    ]
    parse_policy_document(document)
    assert offer_of(document) == offer
    assert in_offer_form(document)
    assert offer_section("GivenMaps2") == "GivenMaps"
    assert offer_section("OfferBasemapsDeny") == "OfferBasemapsDeny"
    # Only W's Denies may be Denies.
    stray = {**document, "statements": [*document["statements"]]}
    stray["statements"][1] = {**stray["statements"][1], "effect": "Deny"}
    assert not in_offer_form(stray)
    # Merged keeps what either says (merging never reopens what one closes).
    other = Offer.of(maps=frozenset({given_maps.platform_name("basemap", "dark")}))
    assert offer.merged(other).maps == given | other.maps
    assert offer.merged(other).maps_closed == closed
    assert offer.without(offer).is_empty()
    assert not Offer.of(maps_closed=closed).is_empty()
    # Rewriting the sections keeps the rest; a re-seed never adds them.
    narrowed = with_offer(document, replace(offer, maps=frozenset()))
    assert offer_of(narrowed) == replace(offer, maps=frozenset())
    assert instances_only(offer).is_empty()


def test_a_new_workspace_is_given_every_platform_map_its_organization_never_is(world):
    """What a workspace was given before its offer said it (no ``maps_grants`` row: every
    deployment feed and basemap) is what a new one is made with; its organization's offer,
    which takes the seed, takes none of it."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import given_maps

    every = Offer(
        **given_maps.fields_of(given_maps.every_platform_map(), container_of=lambda _w: None)
    )
    assert container_defaults.new_workspace_offer(None, None).maps == every.maps
    seeded = Offer.of(features=["chat"]).merged(every)
    records, report = _make(world, {"w": seeded})
    assert not report.failed
    with as_service_account("api"):
        w_access = world.iam.get_policy(records[W].access_policy_id)
        org_access = world.iam.get_policy(records[org_container("acme")].access_policy_id)
    assert offer_of(w_access.document) == seeded
    assert offer_of(org_access.document) == Offer.of(features=["chat"])


def test_the_ceiling_is_what_every_offer_above_names():
    org = Offer.of(
        agents=[("acme", "Helper")],
        jobs=[("bob", "nightly")],
        modules=["shared"],
    )
    platform = Offer.of(modules=["acme", "bob", "shared"])
    found = ceiling_of([offer_document(org), offer_document(platform)])
    assert found is not None
    # An item the organization names (and the platform offers whole) is under the ceiling.
    assert found.offers("agents", "acme", "Helper")
    assert found.offers("jobs", "bob", "nightly")
    # The organization names it, the platform offers it whole: whole stays whole.
    assert ("shared", WHOLE_MODULE) in found.items("workflows")
    # Not named by the organization: above the ceiling, whatever the platform offers.
    assert not found.offers("agents", "acme", "Other")
    assert not found.offers("jobs", "bob", "weekly")


def test_an_item_one_offer_above_leaves_out_is_above_the_ceiling():
    org = Offer.of(modules=["acme"])
    platform = Offer.of(agents=[("acme", "Helper")])
    found = ceiling_of([offer_document(org), offer_document(platform)])
    assert found is not None
    assert found.offers("agents", "acme", "Helper")
    assert not found.offers("agents", "acme", "Other")
    assert not any(found.items("apps"))


def test_nothing_above_or_an_older_ceiling_bounds_nothing():
    assert ceiling_of([]) is None
    older = {"statements": [{"effect": "Allow", "actions": ["*"], "resources": ["*"]}]}
    assert ceiling_of([older]) is None
    # An older ceiling beside one in sections: the one in sections bounds.
    org = Offer.of(agents=[("acme", "Helper")])
    found = ceiling_of([offer_document(org), older])
    assert found is not None and found.offers("agents", "acme", "Helper")


def test_an_offer_within_a_ceiling_keeps_what_both_allow_and_what_either_closes():
    offer = Offer.of(
        features=["chat", "files"],
        modules=["acme"],
        models=["*"],
        default_model="gpt-x",
        search_sources=["chat", "web.wikipedia"],
        datasets_closed=["hr"],
    )
    ceiling = Offer.of(
        features=["chat"],
        agents=[("acme", "Sales")],
        models=["gpt-x", "gpt-y"],
        search_sources=["chat"],
        vectors_closed=["notes"],
    )
    met = within_ceiling(offer, ceiling)
    assert met.features == {"chat"} and met.search_sources == {"chat"}
    # A whole module below one agent of it: that agent.
    assert met.agents == {("acme", "Sales")} and not met.apps
    # Every model below two: those two; the default while the ceiling allows it.
    assert met.models == {"gpt-x", "gpt-y"} and met.default_model == "gpt-x"
    assert (met.datasets_closed, met.vectors_closed) == ({"hr"}, {"notes"})
    assert (
        within_ceiling(offer, replace(ceiling, models=frozenset({"gpt-y"}))).default_model is None
    )


def test_every_ontology_file_is_one_ref_met_with_what_a_ceiling_names():
    """A workspace offering every ontology file (#2016): one resource, not one per file."""
    document = offer_document(Offer.of(ontologies=["*"]))
    section = [s for s in document["statements"] if s["sid"] == "OfferOntologies"]
    assert [s["resources"] for s in section] == [["${scope}/nexus:ontology_file/*"]]
    assert offer_of(document).ontologies == {"*"}
    named = Offer.of(ontologies=["core:bfo.ttl"])
    assert within_ceiling(Offer.of(ontologies=["*"]), named).ontologies == {"core:bfo.ttl"}
    assert within_ceiling(named, Offer.of(ontologies=["*"])).ontologies == {"core:bfo.ttl"}


# -- what its organization refuses (issue #2052) ---------------------------------------------


def _denying_documents(offer: Offer) -> dict:
    """An organization's access offering ``offer``, Documents capped to none (a Deny of
    ``UseFeature`` on it, as its access levels write it)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import access_levels

    return access_levels.with_levels(offer_document(offer), "cap", {"feature:documents": "none"})


def test_an_offer_within_its_organization_keeps_what_it_allows_and_nothing_it_denies():
    organization = _denying_documents(
        Offer.of(
            modules=["acme.sales"],
            agents=[("people", "a")],
            features=["chat", "files", "documents"],
            search_sources=["chat"],
            ontologies=["x:a.ttl"],
            models=["m1"],
        )
    )
    organization["statements"].append(
        {
            "sid": "ByHand",
            "effect": "Deny",
            "actions": ["module:UseAgent"],
            "resources": ["${scope}/module:agent/acme.sales/Secret"],
        }
    )
    offer = Offer.of(
        agents=[
            ("acme.sales", "SalesAgent"),
            ("acme.sales", "Secret"),
            ("people", WHOLE_MODULE),
            ("other", "x"),
        ],
        features=["chat", "documents", "marketplace"],
        search_sources=["chat", "web.wikipedia"],
        ontologies=["x:a.ttl", "y:b.ttl"],
        models=["m1", "m2"],
        default_model="m2",
        datasets_closed=["hr"],
        vectors_closed=["docs"],
        platform_files="read",
    )
    met = within_organization(offer, [organization], W)
    assert met == replace(
        offer,
        # By name or whole module, within Acme's; never one a Deny of Acme's names.
        agents=frozenset({("acme.sales", "SalesAgent"), ("people", "a")}),
        features=frozenset({"chat"}),
        search_sources=frozenset({"chat"}),
        ontologies=frozenset({"x:a.ttl"}),
        models=frozenset({"m1"}),
        default_model=None,
    )
    # What it closes and gives outside the workspace is its own.
    assert (met.datasets_closed, met.vectors_closed, met.platform_files) == (
        {"hr"},
        {"docs"},
        "read",
    )
    assert refused_part(offer, met) == {
        "agents": ["acme.sales/Secret", "other/x", "people/*"],
        # The whole module people, named by what Acme allows of it.
        "agents+": ["people/a"],
        "features": ["documents", "marketplace"],
        "search_sources": ["web.wikipedia"],
        "ontologies": ["y:b.ttl"],
        "models": ["m2"],
        "default_model": ["m2"],
    }
    # Met again, nothing changes.
    assert within_organization(met, [organization], W) == met
    assert refused_part(met, met) == {}


def test_a_write_drops_only_what_a_deny_of_its_organization_names():
    """The self-heal of a write and the migration (``without_denied``): a name beyond the
    organization's allow-list stays (the chain bounds it), a denied one goes."""
    organization = _denying_documents(Offer.of(features=["chat", "documents"]))
    offer = Offer.of(features=["chat", "documents", "marketplace"], agents=[("other", "x")])
    met = without_denied(offer, [organization], W)
    assert met == Offer.of(features=["chat", "marketplace"], agents=[("other", "x")])
    assert refused_part(offer, met) == {"features": ["documents"]}
    # Another workspace's container is named by the Deny the same way (``${scope}``).
    assert without_denied(offer, [organization], W2) == met


def _with_deny(document: dict, action: str, resource: str) -> dict:
    deny = {"sid": "ByHand", "effect": "Deny", "actions": [action], "resources": [resource]}
    return {**document, "statements": [*document["statements"], deny]}


def test_every_model_a_deny_reaches_in_part_is_named_model_by_model():
    """IAM refuses to write ``nexus:model/*`` where a Deny of the organization refuses one
    model (review of #2054): every model the deployment has but that one is named."""
    organization = _with_deny(
        offer_document(Offer.of(features=["chat"], models=["*"])),
        "nexus:UseModel",
        scoped_resource("model", "gpt-x"),
    )
    offer = Offer.of(features=["chat"], models=["*"])
    known = Known(models=frozenset({"gpt-a", "gpt-b", "gpt-x"}))
    met = without_denied(offer, [organization], W, known)
    assert met.models == {"gpt-a", "gpt-b"}
    assert refused_part(offer, met) == {"models": ["*"], "models+": ["gpt-a", "gpt-b"]}
    assert partly_denied(met, [organization], W) == {}
    assert within_organization(offer, [organization], W, known).models == {"gpt-a", "gpt-b"}
    # Not known, or listed empty (a registry that answered nothing): kept as it is, never
    # taken out whole, and found (a write is refused, the migration retries; #2055).
    for unknown in (None, Known(), Known(models=frozenset())):
        kept = without_denied(offer, [organization], W, unknown)
        assert kept.models == {"*"}
        assert partly_denied(kept, [organization], W) == {"models": ["*"]}
        assert refused_part(offer, kept) == {}
    # An organization naming its models: those, less the denied one, whatever is known.
    naming = _with_deny(
        offer_document(Offer.of(models=["gpt-a", "gpt-x"], default_model="gpt-a")),
        "nexus:UseModel",
        scoped_resource("model", "gpt-x"),
    )
    assert without_denied(offer, [naming], W).models == {"gpt-a"}
    assert without_denied(offer, [naming], W, known).models == {"gpt-a"}


def test_a_whole_module_a_deny_reaches_in_part_is_named_item_by_item():
    """A whole module where the organization denies one of its agents: its other agents,
    by name; its apps, workflows... (no Deny reaches them) stay whole."""
    organization = _with_deny(
        offer_document(Offer.of(modules=["acme.sales"])),
        "module:UseAgent",
        item_pattern("agents", "acme.sales", "Secret"),
    )
    offer = Offer.of(modules=["acme.sales"])
    known = Known(
        items={
            "agents": frozenset(
                {("acme.sales", "Secret"), ("acme.sales", "SalesAgent"), ("other", "x")}
            )
        }
    )
    met = without_denied(offer, [organization], W, known)
    assert met.agents == {("acme.sales", "SalesAgent")}
    assert met.apps == met.workflows == {("acme.sales", WHOLE_MODULE)}
    assert refused_part(offer, met) == {
        "agents": ["acme.sales/*"],
        "agents+": ["acme.sales/SalesAgent"],
    }
    assert partly_denied(met, [organization], W) == {}
    # Not known, or the module listed with no item (its worker not seen yet): kept as it
    # is, never taken out whole, and found (#2055).
    not_seen = Known(items={"agents": frozenset({("other", "x")})})
    for unknown in (None, Known(), Known(items={"agents": frozenset()}), not_seen):
        kept = without_denied(offer, [organization], W, unknown)
        assert kept.agents == {("acme.sales", WHOLE_MODULE)}
        assert partly_denied(kept, [organization], W) == {"agents": ["acme.sales/*"]}


def test_every_model_and_every_ontology_file_are_kept_within_an_organization_offering_them():
    from naas_abi.apps.nexus.apps.api.app.services.iam.ontologies_offer import with_every_file

    organization = with_every_file(
        offer_document(Offer.of(features=["chat"], models=["m1"], default_model="m1")), True
    )
    offer = Offer.of(features=["chat"], models=["*"], ontologies=["y:b.ttl"], default_model="m1")
    assert within_organization(offer, [organization], W) == offer


def test_a_policy_above_of_an_older_form_bounds_nothing_but_its_denies_refuse():
    older = {
        "version": "2026-10-13",
        "statements": [
            {"effect": "Allow", "actions": ["*"], "resources": ["${scope}/*"]},
            {
                "effect": "Deny",
                "actions": ["nexus:*"],
                "resources": ["${scope}/nexus:feature/documents"],
            },
        ],
    }
    offer = Offer.of(features=["chat", "documents"], agents=[("other", "x")])
    assert within_organization(offer, [older], W) == Offer.of(
        features=["chat"], agents=[("other", "x")]
    )
    # Nothing above: nothing refused.
    assert within_organization(offer, [], W) == offer


def test_a_configured_workspace_offers_nothing_its_organization_denies(world):
    """A configured workspace made at a start is met with its organization's access as the
    configuration widens it first: what the seed names is offered, what the organization
    denies (Documents, capped to none) is not, and a re-seed never adds it."""
    with as_service_account("api"):
        made, _report = plan_and_apply(world.iam, {"acme": "Acme"}, {}, {}, {})
        org = made[0]
        policy = world.iam.get_policy(org.access_policy_id)
        world.iam.update_policy(
            policy.id,
            expected_revision=policy.revision,
            document=_denying_documents(Offer.of(features=["documents"])),
        )
    seeded = Offer.of(modules=["acme.sales"], features=["chat", "documents"])
    workspaces = {"w": ("acme", "W")}
    with as_service_account("api"):
        made, report = plan_and_apply(
            world.iam, {"acme": "Acme"}, workspaces, {org.container: org}, {"w": seeded}
        )
        assert not report.failed
        w = next(record for record in made if record.container == W)
        assert offer_of(world.iam.get_policy(w.access_policy_id).document) == Offer.of(
            modules=["acme.sales"], features=["chat"]
        )
        # Acme takes the seed, its Deny stays.
        org_document = world.iam.get_policy(org.access_policy_id).document
        assert offer_of(org_document).features == {"chat", "documents"}
        assert any(s.effect == "Deny" for s in org_document.statements)
        plan_and_apply(
            world.iam, {"acme": "Acme"}, workspaces, {org.container: org, W: w}, {"w": seeded}
        )
        assert (
            "documents" not in offer_of(world.iam.get_policy(w.access_policy_id).document).features
        )


def test_every_ontology_file_within_an_organization_naming_some_is_those_files():
    """#2016 with #2052: a new workspace asking every ontology file, below an organization
    that names some, gets those (IAM refuses ``*`` there), not none."""
    organization = offer_document(Offer.of(features=["chat"], ontologies=["x:a.ttl", "y:b.ttl"]))
    offer = Offer.of(features=["chat"], ontologies=["*"])
    assert within_organization(offer, [organization], W).ontologies == {"x:a.ttl", "y:b.ttl"}


def test_every_ontology_file_a_deny_reaches_in_part_is_named_file_by_file():
    from naas_abi.apps.nexus.apps.api.app.services.iam.ontologies_offer import with_every_file

    naming = _with_deny(
        offer_document(Offer.of(ontologies=["x:a.ttl", "y:b.ttl"])),
        "nexus:UseOntology",
        scoped_resource("ontology_file", "y:b.ttl"),
    )
    offer = Offer.of(features=["chat"], ontologies=["*"])
    assert partly_denied(offer, [naming], W) == {"ontologies": ["*"]}
    met = without_denied(offer, [naming], W)
    assert met.ontologies == {"x:a.ttl"}
    assert partly_denied(met, [naming], W) == {}
    # Below an organization offering every file, nothing here names them: kept as it is
    # (never taken out whole, issue #2055), and found.
    every = _with_deny(
        with_every_file(offer_document(Offer.of(features=["chat"])), True),
        "nexus:UseOntology",
        scoped_resource("ontology_file", "y:b.ttl"),
    )
    kept = without_denied(offer, [every], W)
    assert kept.ontologies == {"*"}
    assert partly_denied(kept, [every], W) == {"ontologies": ["*"]}
    # Not named where the chain takes the denied part back (``name_wildcards`` False).
    assert without_denied(offer, [naming], W, name_wildcards=False).ontologies == {"*"}
    # No Deny reaching it: every file stays.
    assert without_denied(offer, [offer_document(Offer.of(ontologies=["x:a.ttl"]))], W) == offer
