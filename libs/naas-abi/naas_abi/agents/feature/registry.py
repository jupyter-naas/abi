"""The Nexus feature office agents, by feature key (mirrors the web map).

Strings only, imported lazily: agent modules import this package, so this
module must not import them at load time. Keep in sync with
``FEATURE_OFFICE_AGENTS`` in ``apps/web/src/lib/feature-office-agents.ts``
(a test checks both sides).
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass


@dataclass(frozen=True)
class FeatureAgentSpec:
    name: str
    class_name: str
    feature_keys: tuple[str, ...]
    summary: str

    @property
    def module(self) -> str:
        return f"naas_abi.agents.{self.class_name}"

    @property
    def roster_ref(self) -> str:
        return f"naas_abi {self.class_name}"

    def load(self) -> type:
        return getattr(importlib.import_module(self.module), self.class_name)


# Every naas_abi office agent keyed to a Nexus feature flag.
FEATURE_AGENTS: tuple[FeatureAgentSpec, ...] = (
    FeatureAgentSpec(
        "Slides", "SlidesAgent", ("slides",), "decks, presentations, slides"
    ),
    FeatureAgentSpec(
        "Documents",
        "DocumentsAgent",
        ("documents",),
        "business documents: HTML pages, Monaco editing, export",
    ),
    FeatureAgentSpec(
        "Sheets",
        "SheetsAgent",
        ("sheets",),
        "spreadsheets and workbooks: HTML tables, XLSX export",
    ),
    FeatureAgentSpec(
        "Apps",
        "AppsAgent",
        ("apps",),
        "workspace apps: list, open, enable or disable, embeds and SSO",
    ),
    FeatureAgentSpec(
        "Marketplace",
        "MarketplaceAgent",
        ("marketplace",),
        "ABI modules catalog, tiers, pricing, installing a module",
    ),
    FeatureAgentSpec(
        "Ontology",
        "OntologyAgent",
        ("ontology",),
        "the workspace ontology catalog, classes, relations, import/export, BFO modeling",
    ),
    FeatureAgentSpec(
        "Knowledge Graph",
        "KnowledgeGraphAgent",
        ("graph",),
        "knowledge graphs (NodeGraph): graphs, KPIs, individuals, saved views, import/export",
    ),
    FeatureAgentSpec(
        "Files",
        "FilesAgent",
        ("files",),
        "Workspace Files and My Files: folders, reading and writing files",
    ),
    FeatureAgentSpec(
        "Datasets",
        "DatasetsAgent",
        ("datasets",),
        "structured datasets: schemas, previews, read-only SQL",
    ),
    FeatureAgentSpec(
        "Search", "SearchAgent", ("search",), "the Search page: web and ontology search"
    ),
    FeatureAgentSpec("Maps", "MapsAgent", ("maps",), "map layers and their data feeds"),
    FeatureAgentSpec(
        "Code",
        "CodeAgent",
        ("code",),
        "repositories, branches, pull requests, Coder workspaces, and code workspace vs business workspace",
    ),
    FeatureAgentSpec(
        "Settings",
        "SettingsAgent",
        ("settings", "settings.workspace", "settings.organization"),
        "workspace and organization settings, members and roles, the user's own role and feature access, feature flags, secret names",
    ),
    FeatureAgentSpec(
        "Agent Catalog",
        "AgentCatalogAgent",
        ("agents",),
        "the workspace's agents roster",
    ),
    FeatureAgentSpec(
        "Tasks",
        "TasksAgent",
        ("tasks",),
        "workspace tasks: creating, moving, assigning, commenting, iterations, the activity feed, tasks settings",
    ),
    FeatureAgentSpec(
        "Orchestrations",
        "OrchestrationsAgent",
        ("orchestrations",),
        "the modules' jobs, workflows and pipelines: schedules, runs, failures, run now, cancel, pause",
    ),
    FeatureAgentSpec(
        "Vectors",
        "VectorsAgent",
        ("vectors",),
        "vector collections: their embedding model and dimension, vectors and metadata, semantic and keyword search, creating a collection, deleting vectors",
    ),
    FeatureAgentSpec(
        "Skills",
        "SkillsAgent",
        ("skills",),
        "skills: writing and saving a reusable prompt, editing or deleting one",
    ),
)

# Office agents the competency eval does not cover yet (no competency
# questions). They gate, hand off and sync like every other office agent.
NOT_YET_EVALUATED: frozenset[str] = frozenset({"Documents", "Sheets"})

# The office agents the competency eval and its contract tests run on.
EVALUATED_FEATURE_AGENTS: tuple[FeatureAgentSpec, ...] = tuple(
    spec for spec in FEATURE_AGENTS if spec.name not in NOT_YET_EVALUATED
)


def spec_for_agent(name: str) -> FeatureAgentSpec:
    for spec in FEATURE_AGENTS:
        if name in (spec.name, spec.class_name):
            return spec
    raise KeyError(name)


def spec_for_feature(feature_key: str) -> FeatureAgentSpec | None:
    return next((s for s in FEATURE_AGENTS if feature_key in s.feature_keys), None)


def abi_handoff_line() -> str:
    """One line per feature agent for Abi's system prompt."""
    return "; ".join(f"{spec.name} for {spec.summary}" for spec in FEATURE_AGENTS)


def spec_for_class_name(class_name: str | None) -> FeatureAgentSpec | None:
    """The naas_abi feature agent a registry key (``module/Class``) names.

    Only ``naas_abi``'s own classes resolve, so another module's lookalike
    (``acme.agents.ShopAppsAgent/ShopAppsAgent``) is never treated as the
    Apps office agent. Mirrors ``isFeatureOfficeAgent`` on the web side.
    """
    module, separator, agent_class = (class_name or "").strip().partition("/")
    if not separator or not module.startswith("naas_abi."):
        return None
    return next((s for s in FEATURE_AGENTS if s.class_name == agent_class), None)
