"""Each organization's access as an allow-list, once (``organization_allow_lists_v1``, issue
#2137): an "<O> access" the access move left with the wildcards of the older ceiling
(``Modules``, ``Features``) beside its offer sections becomes an allow-list of what they
allowed, expanded over the deployment's items and what its workspaces offer, minus what it
denied, its caps and every-file statement kept. Nobody loses access; a module item a
workspace offered that its organization's bound refused (a job, the older ceiling having no
wildcard for jobs) is allowed.

The conversion alone, then the real services, a SQLite Nexus database and a real IAM."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.feature_access.service import is_allow_list
from naas_abi.apps.nexus.apps.api.app.services.iam import (
    access_levels,
    offer_moves,
    organization_allow_lists,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.access_model import (
    AccessModelStop,
    Universe,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import CONTAINER_DEFAULTS
from naas_abi.apps.nexus.apps.api.app.services.iam.ontologies_offer import (
    EVERY_FILE,
    has_every_file,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.organization_access_test import (
    ACME,
    ALPHA,
    _acme,
    _policy,
    _world,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    EVERY_MODEL,
    Offer,
    item_pattern,
    offer_document,
    offer_of,
    offer_statements,
)
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.services.iam import module_scopes
from naas_abi_core.services.iam.policy import POLICY_VERSION

WILDCARDS = [
    {
        "sid": "Modules",
        "effect": "Allow",
        "actions": ["module:*"],
        "resources": [f"${{scope}}/module:{t}/*" for t in module_scopes.TYPES],
    },
    {
        "sid": "Features",
        "effect": "Allow",
        "actions": ["nexus:UseFeature"],
        "resources": ["${scope}/nexus:feature/*"],
    },
]
TURNED_OFF = {
    "sid": "TurnedOffAgents",
    "effect": "Deny",
    "actions": ["module:UseAgent"],
    "resources": ["${scope}/module:agent/acme.sales/Pricing"],
}
UNIVERSE = Universe(
    agents=frozenset({("acme.sales", "Helper"), ("acme.sales", "Pricing"), ("abi", "Abi")}),
    apps=frozenset({("acme.sales", "Board")}),
    workflows=frozenset({("acme.ops", "Close")}),
    jobs=frozenset({("acme.ops", "Nightly")}),
)
ENABLED = ("chat", "files", "graph", "orchestrations", "vectors")


def _cap() -> dict:
    """An access level capped to none, as Organization settings writes it."""
    key = access_levels.groups("service")[0].key
    return access_levels.with_levels({"statements": []}, "cap", {key: "none"})["statements"][0]


def _older(*extra: dict, offer: Offer | None = None) -> dict:
    """An "<O> access" as the access move left it on bob dev: the older ceiling's wildcards
    beside the offer sections, the every-file statement and an access level cap."""
    held = offer or Offer.of(features=["chat"], models=[EVERY_MODEL])
    return {
        "version": POLICY_VERSION,
        "statements": [*WILDCARDS, *extra, *offer_statements(held), dict(EVERY_FILE), _cap()],
    }


# -- the conversion -------------------------------------------------------------------


def test_the_wildcards_become_the_deployments_items_and_features_the_rest_kept():
    document = _older()
    assert not is_allow_list(document)
    done = organization_allow_lists.convert(document, universe=UNIVERSE, features=ENABLED)
    assert done is not None and is_allow_list(done.document)
    offer = offer_of(done.document)
    # Every module of each type, whole; every enabled feature beside the one it chose.
    assert offer.agents == {("acme.sales", "*"), ("abi", "*")}
    assert offer.apps == {("acme.sales", "*")}
    assert offer.workflows == {("acme.ops", "*")} and offer.pipelines == frozenset()
    assert offer.jobs == {("acme.ops", "*")}
    assert offer.features == set(ENABLED)
    # Its other sections, the cap and the every-file statement, as they were.
    assert offer.models == {EVERY_MODEL}
    assert has_every_file(done.document)
    assert access_levels.levels_of(done.document, "cap") == access_levels.levels_of(document, "cap")
    sids = {s.get("sid") for s in done.document["statements"]}
    assert not sids & {"Modules", "Features"}
    assert done.added["agents"] == ["abi/*", "acme.sales/*"]
    assert done.added["features"] == ["files", "graph", "orchestrations", "vectors"]
    assert done.dropped == [] and done.denied == {}


def test_what_it_denied_stays_out_named_item_by_item():
    held = Offer.of(features=["chat"], agents=[("acme.sales", "Pricing"), ("other", "*")])
    document = _older(TURNED_OFF, offer=held)
    done = organization_allow_lists.convert(document, universe=UNIVERSE, features=ENABLED)
    assert done is not None
    agents = offer_of(done.document).agents
    # The module the Deny reaches in part is named but for the denied agent, which its
    # own section named too: the Deny won over it, it stays out.
    assert ("acme.sales", "Helper") in agents and ("abi", "*") in agents
    assert ("acme.sales", "Pricing") not in agents and ("acme.sales", "*") not in agents
    assert ("other", "*") in agents
    assert done.denied == {"agents": ["acme.sales/Pricing"]}
    # The Deny itself is gone (the cap, a Deny too, stays).
    assert "TurnedOffAgents" not in {s.get("sid") for s in done.document["statements"]}


def test_a_modules_declared_actions_are_dropped_and_named():
    actions = {
        "sid": "Actionsgithub",
        "effect": "Allow",
        "actions": ["github:*"],
        "resources": ["${scope}/github:*"],
    }
    done = organization_allow_lists.convert(_older(actions), universe=UNIVERSE, features=ENABLED)
    assert done is not None and is_allow_list(done.document)
    assert done.dropped == ["github:* on ${scope}/github:*"]


def test_an_allow_list_is_left_alone():
    document = offer_document(Offer.of(features=["chat"]))
    assert organization_allow_lists.convert(document, universe=UNIVERSE, features=ENABLED) is None


@pytest.mark.parametrize(
    "statement",
    [
        # Every agent denied: no older ceiling did.
        {"effect": "Deny", "actions": ["module:*"], "resources": ["${scope}/module:agent/*"]},
        {
            "effect": "Deny",
            "actions": ["nexus:UseFeature"],
            "resources": ["${scope}/nexus:feature/chat"],
        },
        {"effect": "Allow", "actions": ["nexus:*"], "resources": ["${scope}/*"]},
    ],
)
def test_a_shape_no_older_version_wrote_stops_the_conversion(statement):
    with pytest.raises(AccessModelStop):
        organization_allow_lists.convert(_older(statement), universe=UNIVERSE, features=ENABLED)


PAYROLL_OFF = {
    "sid": "TurnedOffPayroll",
    "effect": "Deny",
    "actions": ["module:UseAgent"],
    "resources": ["${scope}/module:agent/remote.hr/Payroll"],
}


def test_a_module_denied_in_part_the_deployment_does_not_list_stops_the_conversion():
    """Its worker not seen yet: the deployment names the module only whole (a workspace's
    offer) and the denied agent (the Deny). Converted, it would be gone whole, with the
    agents the Deny left allowed: the organization is left as it was."""
    universe = Universe(agents=frozenset({("remote.hr", "*"), ("remote.hr", "Payroll")}))
    with pytest.raises(organization_allow_lists.NotNamedError, match="agents of remote.hr"):
        organization_allow_lists.convert(_older(PAYROLL_OFF), universe=universe, features=ENABLED)
    # Once the module is listed, its other agents are named and the denied one left out.
    listed = universe.merged(Universe(agents=frozenset({("remote.hr", "Leave")})))
    done = organization_allow_lists.convert(_older(PAYROLL_OFF), universe=listed, features=ENABLED)
    assert done is not None
    assert offer_of(done.document).agents == {("remote.hr", "Leave")}


ORG_WITHOUT_JOBS = [
    {
        "sid": "Modules",
        "effect": "Allow",
        "actions": ["module:*"],
        "resources": [
            f"${{scope}}/module:{t}/*" for t in module_scopes.TYPES if t != module_scopes.JOB
        ],
    },
    WILDCARDS[1],
]


def test_what_its_workspaces_offer_of_a_module_type_it_had_no_wildcard_for_is_allowed():
    """bob dev: the older ceiling had no wildcard for jobs, its workspaces offer some (their
    offers widened, the organization left as it was): the organization's bound refused them.
    Converted, it allows them; a job no workspace offers stays out."""
    document = {
        "version": POLICY_VERSION,
        "statements": [*ORG_WITHOUT_JOBS, *offer_statements(Offer.of(features=["chat"]))],
    }
    universe = UNIVERSE.merged(Universe(jobs=frozenset({("acme.etl", "Load")})))
    offered = Offer.of(jobs=[("acme.ops", "*")])
    done = organization_allow_lists.convert(
        document, universe=universe, features=ENABLED, offered=offered
    )
    assert done is not None and is_allow_list(done.document)
    assert offer_of(done.document).jobs == {("acme.ops", "*")}
    assert done.added["jobs"] == ["acme.ops/*"]
    # Without what its workspaces offer, no job: the type had no wildcard.
    alone = organization_allow_lists.convert(document, universe=universe, features=ENABLED)
    assert alone is not None and offer_of(alone.document).jobs == frozenset()


def test_features_given_once_serve_both_readings():
    document = {
        "version": POLICY_VERSION,
        "statements": [*ORG_WITHOUT_JOBS, *offer_statements(Offer.of(features=["chat"]))],
    }
    done = organization_allow_lists.convert(
        document,
        universe=UNIVERSE,
        features=iter(ENABLED),
        offered=Offer.of(jobs=[("acme.ops", "*")]),
    )
    assert done is not None and offer_of(done.document).features == set(ENABLED)


def test_what_it_denied_stays_out_though_a_workspace_offers_it():
    offered = Offer.of(agents=[("acme.sales", "Pricing"), ("acme.sales", "Helper")])
    done = organization_allow_lists.convert(
        _older(TURNED_OFF), universe=UNIVERSE, features=ENABLED, offered=offered
    )
    assert done is not None
    agents = offer_of(done.document).agents
    assert ("acme.sales", "Helper") in agents and ("acme.sales", "Pricing") not in agents


# -- at start -------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh_defaults():
    CONTAINER_DEFAULTS._known.clear()
    CONTAINER_DEFAULTS._missing.clear()
    yield
    CONTAINER_DEFAULTS._known.clear()
    CONTAINER_DEFAULTS._missing.clear()


ALPHA_OFFER = Offer.of(
    features=["chat", "orchestrations"],
    agents=[("acme.sales", "Helper"), ("remote.hr", "Payroll")],
    workflows=[("acme.ops", "Close")],
)


def _put(nexus: NexusIam, policy_id: str, document: dict) -> None:
    with as_service_account("api"):
        policy = nexus.iam.get_policy(policy_id)
        nexus.iam.update_policy(policy_id, expected_revision=policy.revision, document=document)


def _probes() -> list[tuple[str, str]]:
    # The deployment's features: one it does not enable is refused to everyone before IAM
    # is asked (``authz.feature_exists``), so the allow-list does not name it.
    found = [("nexus:UseFeature", f"{ALPHA}/nexus:feature/{key}") for key in ENABLED]
    for kind, module, name in (
        ("agents", "acme.sales", "Helper"),
        ("agents", "acme.sales", "Pricing"),
        ("agents", "remote.hr", "Payroll"),
        ("agents", "abi", "Abi"),
        ("workflows", "acme.ops", "Close"),
    ):
        type_name = {"agents": module_scopes.AGENT, "workflows": module_scopes.WORKFLOW}[kind]
        resource = item_pattern(kind, module, name).replace("${scope}", ALPHA)
        found.append((f"module:{module_scopes.USE_ACTION[type_name]}", resource))
    return found


def _decisions(nexus: NexusIam) -> dict[tuple[str, str, str], bool]:
    found = {}
    for user in ("olivia", "bob"):
        with use_call_context(NexusIam.context(user)):
            for action, resource in _probes():
                found[(user, action, resource)] = nexus.iam.authorize(action, resource).allowed
    return found


@pytest.mark.asyncio
async def test_the_start_converts_each_organizations_access_once_nobody_gains_or_loses(
    nexus_db,
):
    """Acme's access in the older form, denying one agent; Alpha offers an agent of a
    module the engine does not list (its worker not seen yet): the allow-list names it."""
    nexus = _world()
    with nexus.installed():
        org, alpha = await _acme(nexus, nexus_db)
        _put(nexus, alpha.access_policy_id, offer_document(ALPHA_OFFER))
        _put(nexus, org.access_policy_id, _older(TURNED_OFF))
        before = _decisions(nexus)
        assert any(before.values())
        async with nexus_db() as db:
            report = await organization_allow_lists.migrate(
                db, nexus.iam, universe=UNIVERSE, features=ENABLED
            )
        assert report is not None and not report.failed
        assert list(report.converted) == [ACME]
        done = report.converted[ACME]
        assert done["policy"] == "Acme access"
        assert "remote.hr/*" in done["added"]["agents"]
        access = _policy(nexus, org.access_policy_id)
        assert is_allow_list(access.document)
        offer = offer_of(access.document)
        assert ("remote.hr", "*") in offer.agents
        assert ("acme.sales", "Pricing") not in offer.agents
        assert set(ALPHA_OFFER.features) <= offer.features
        assert has_every_file(access.document)
        # The decisions of everyone, the org's admin and a member of Alpha: unchanged.
        assert _decisions(nexus) == before
        # Recorded: a second start reads nothing, changes nothing.
        async with nexus_db() as db:
            assert await offer_moves.recorded(db, organization_allow_lists.MIGRATION_NAME)
            assert await organization_allow_lists.migrate(db, nexus.iam) is None
        assert _policy(nexus, org.access_policy_id).revision == access.revision


@pytest.mark.asyncio
async def test_the_start_allows_the_jobs_a_workspace_offered_and_its_organization_refused(
    nexus_db,
):
    """bob dev: Acme's older ceiling has no wildcard for jobs, Alpha offers one. Whoever
    runs Alpha's orchestrations was refused it (Acme's bound); once converted, allowed."""
    nexus = _world()
    with nexus.installed():
        org, alpha = await _acme(nexus, nexus_db)
        offered = ALPHA_OFFER.merged(Offer.of(jobs=[("acme.ops", "Nightly")]))
        _put(nexus, alpha.access_policy_id, offer_document(offered))
        _put(
            nexus,
            org.access_policy_id,
            {
                "version": POLICY_VERSION,
                "statements": [*ORG_WITHOUT_JOBS, *offer_statements(Offer.of(features=["chat"]))],
            },
        )
        resource = item_pattern("jobs", "acme.ops", "Nightly").replace("${scope}", ALPHA)
        action = f"module:{module_scopes.USE_ACTION[module_scopes.JOB]}"

        def may_run() -> bool:
            # Acme's admin, who runs Alpha's workflows too (a member of Alpha runs none).
            with use_call_context(NexusIam.context("olivia")):
                return nexus.iam.authorize(action, resource).allowed

        assert not may_run()
        async with nexus_db() as db:
            report = await organization_allow_lists.migrate(
                db, nexus.iam, universe=UNIVERSE, features=ENABLED
            )
        assert report is not None and not report.failed
        assert report.converted[ACME]["added"]["jobs"] == ["acme.ops/Nightly"]
        assert may_run()


@pytest.mark.asyncio
async def test_a_dry_run_reports_and_writes_nothing(nexus_db):
    nexus = _world()
    with nexus.installed():
        org, _alpha = await _acme(nexus, nexus_db)
        _put(nexus, org.access_policy_id, _older())
        before = _policy(nexus, org.access_policy_id)
        async with nexus_db() as db:
            report = await organization_allow_lists.migrate(
                db, nexus.iam, dry_run=True, universe=UNIVERSE, features=ENABLED
            )
            assert not await offer_moves.recorded(db, organization_allow_lists.MIGRATION_NAME)
        assert report is not None and report.dry_run and ACME in report.converted
        assert report.lines()[0].startswith("Organization allow-lists (dry run): 1 converted")
        assert _policy(nexus, org.access_policy_id).revision == before.revision


@pytest.mark.asyncio
async def test_an_organization_that_cannot_be_converted_is_left_and_retried(nexus_db):
    nexus = _world()
    with nexus.installed():
        org, _alpha = await _acme(nexus, nexus_db)
        odd = {"effect": "Allow", "actions": ["nexus:*"], "resources": ["${scope}/*"]}
        _put(nexus, org.access_policy_id, _older(odd))
        before = _policy(nexus, org.access_policy_id)
        async with nexus_db() as db:
            report = await organization_allow_lists.migrate(
                db, nexus.iam, universe=UNIVERSE, features=ENABLED
            )
            assert report is not None and ACME in report.failed
            assert not await offer_moves.recorded(db, organization_allow_lists.MIGRATION_NAME)
        assert _policy(nexus, org.access_policy_id).revision == before.revision


@pytest.mark.asyncio
async def test_with_every_organization_an_allow_list_it_is_recorded_at_once(nexus_db, monkeypatch):
    nexus = _world()
    with nexus.installed():
        org, _alpha = await _acme(nexus, nexus_db)
        before = _policy(nexus, org.access_policy_id)

        async def no_universe(_iam):  # pragma: no cover - must not be read
            raise AssertionError("the deployment's items read with nothing to convert")

        monkeypatch.setattr(organization_allow_lists, "deployment_universe", no_universe)
        async with nexus_db() as db:
            report = await organization_allow_lists.migrate(db, nexus.iam)
            assert await offer_moves.recorded(db, organization_allow_lists.MIGRATION_NAME)
        assert report is not None and report.kept == [ACME] and not report.converted
        assert _policy(nexus, org.access_policy_id).revision == before.revision


@pytest.mark.asyncio
async def test_the_cli_dry_run_names_what_the_workspaces_and_policies_offer(nexus_db, tmp_path):
    """``abi iam migrate-org-access --dry-run`` loads no module: the items IAM's policies
    name and the workspaces offer stand for the wildcards. It writes nothing."""
    from types import SimpleNamespace

    nexus = _world()
    with nexus.installed():
        org, alpha = await _acme(nexus, nexus_db)
        _put(nexus, alpha.access_policy_id, offer_document(ALPHA_OFFER))
        _put(nexus, org.access_policy_id, _older())
        before = _policy(nexus, org.access_policy_id)
        settings = SimpleNamespace(feature_flags=None)
        with as_service_account("engine"):
            report = await organization_allow_lists.migrate_from_cli(
                f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}", nexus.iam, settings=settings
            )
        assert report.dry_run and ACME in report.converted
        added = report.converted[ACME]["added"]
        assert added["agents"] == ["acme.sales/*", "remote.hr/*"]
        assert added["workflows"] == ["acme.ops/*"]
        assert "orchestrations" in added["features"]
        assert _policy(nexus, org.access_policy_id).revision == before.revision
        async with nexus_db() as db:
            assert not await offer_moves.recorded(db, organization_allow_lists.MIGRATION_NAME)


@pytest.mark.asyncio
async def test_an_organization_still_failing_after_its_last_attempt_is_recorded_pending(
    nexus_db,
):
    nexus = _world()
    with nexus.installed():
        org, _alpha = await _acme(nexus, nexus_db)
        _put(nexus, org.access_policy_id, _older(PAYROLL_OFF))
        before = _policy(nexus, org.access_policy_id)
        universe = Universe(agents=frozenset({("remote.hr", "*"), ("remote.hr", "Payroll")}))
        for attempt in range(1, organization_allow_lists.MAX_ATTEMPTS + 1):
            async with nexus_db() as db:
                report = await organization_allow_lists.migrate(
                    db, nexus.iam, universe=universe, features=ENABLED
                )
                recorded = await offer_moves.recorded(db, organization_allow_lists.MIGRATION_NAME)
            assert report is not None and ACME in report.failed
            assert recorded == (attempt == organization_allow_lists.MAX_ATTEMPTS)
        assert ACME in report.pending
        assert _policy(nexus, org.access_policy_id).revision == before.revision


@pytest.mark.asyncio
async def test_an_access_policy_iam_no_longer_has_is_named_and_does_not_hold_the_move(
    nexus_db,
):
    nexus = _world()
    with nexus.installed():
        org, _alpha = await _acme(nexus, nexus_db)
        _put(nexus, org.access_policy_id, _older())
        policies = {ACME: org.access_policy_id, "abi:nexus:organization/gone": "pol_gone"}
        report = organization_allow_lists.apply(
            nexus.iam, policies, universe=UNIVERSE, features=ENABLED
        )
        assert report.missing == {"abi:nexus:organization/gone": "pol_gone"}
        assert not report.failed and ACME in report.converted
