"""
Application configuration using pydantic-settings.
"""

import os
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from naas_abi.apps.nexus.access_config import NexusMigrationConfig, NexusModelsConfig
from naas_abi.apps.nexus.apps.api.app.services.relying_apps.registry import (
    RelyingAppConfig,
    validate_relying_apps,
)
from naas_abi.apps.nexus.files_config import FilesConfig
from naas_abi.apps.nexus.graph_policy_config import WorkspaceGraphPolicyConfig
from naas_abi.apps.nexus.maps_seed_config import WorkspaceMapsSeedConfig
from naas_abi.apps.nexus.ontology_iri import normalize_domain
from naas_abi.apps.nexus.ontology_iri import ontology_namespace as resolve_ontology_namespace
from naas_abi.apps.nexus.retired_features import drop_retired_features
from naas_abi.apps.nexus.user_seed_config import UserSeedConfig
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Namespace under which ABI serves the templates it ships. Reserved: a
# configured source claiming it would shadow rows the picker depends on.
ABI_SLIDES_TEMPLATE_NAMESPACE = "abi"
ABI_DOCUMENTS_TEMPLATE_NAMESPACE = "abi"
ABI_SHEETS_TEMPLATE_NAMESPACE = "abi"


class TenantConfig(BaseModel):
    """Tenant branding surfaced to the browser (tab title, favicon, etc.)."""

    model_config = ConfigDict(extra="forbid")

    # The site's name (Platform Settings > General); the tab title stands in without one.
    name: str | None = None
    # The platform's domain (a host name, ``example.org``): the ontology namespace
    # is ``https://ontology.<domain>/`` unless ``ontology_base_uri`` names one.
    domain: str | None = None
    tab_title: str = "ABI Nexus | naas.ai"
    favicon_url: str | None = None
    logo_url: str | None = None

    # Open Graph / social sharing preview (used when the platform URL is shared
    # in Slack, Twitter/X, iMessage, LinkedIn, etc.).
    og_title: str | None = None
    og_description: str | None = None
    og_image_url: str | None = None
    logo_rectangle_url: str | None = None
    logo_emoji: str | None = None
    primary_color: str = "#34D399"
    accent_color: str = "#1FA574"
    background_color: str = "#FFFFFF"
    font_family: str | None = None
    font_url: str | None = None
    login_card_max_width: str = "440px"
    login_card_padding: str = "2.5rem 3rem 3rem"
    login_card_color: str = "#FFFFFF"
    login_text_color: str | None = None
    login_input_color: str = "#F4F4F4"
    login_border_radius: str = "0"
    login_bg_image_url: str | None = None
    show_terms_footer: bool = False
    show_powered_by: bool = False
    login_footer_text: str | None = None
    # The theme of a browser that has none yet, on the pages outside a workspace
    # (sign-in landing, account, organization): a workspace applies its
    # organization's. Unset keeps the web app's own default (dark).
    default_theme: Literal["light", "dark", "system"] | None = None
    apps: list["ExternalAppConfig"] = Field(default_factory=list)

    @field_validator("domain")
    @classmethod
    def _domain_is_a_host_name(cls, value: str | None) -> str | None:
        return normalize_domain(value)


class ExternalAppConfig(BaseModel):
    """External app shortcut displayed in the Apps page."""

    model_config = ConfigDict(extra="forbid")

    name: str
    url: str
    description: str | None = None
    icon_emoji: str | None = None


class SlidesTemplateSourceConfig(BaseModel):
    """One directory of Nexus Slides base templates, contributed by config.

    A base template is a folder ``<path>/<stem>/`` holding a ``theme.json``
    (the slides theme, version 1) and, optionally, ``layouts/<id>/`` of its own
    beside the built-in ones. ABI ships its own default template under the
    ``abi`` namespace. Any other a deploy wants in the picker is declared here,
    which is what keeps a consumer's name out of ABI: the deploy says who it is,
    ABI only reads what it is given.
    """

    model_config = ConfigDict(extra="forbid")

    # Prefixed onto every template id from this source (``<namespace>/<id>``)
    # and shown in the picker when more than one namespace is in play. Kebab
    # slug so it survives a round trip through a template id. ``abi`` is taken.
    namespace: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=32)

    # Directory holding one ``<stem>/theme.json`` folder per base template.
    # Absolute, or relative to the API working directory.
    path: str = Field(min_length=1)

    @field_validator("namespace")
    @classmethod
    def _namespace_is_not_reserved(cls, value: str) -> str:
        if value == ABI_SLIDES_TEMPLATE_NAMESPACE:
            raise ValueError(
                f"'{ABI_SLIDES_TEMPLATE_NAMESPACE}' is reserved for the templates "
                "ABI ships. Pick another namespace for this source."
            )
        return value


class DocumentsTemplateSourceConfig(BaseModel):
    """One directory of Nexus Documents seed templates, contributed by config."""

    model_config = ConfigDict(extra="forbid")

    namespace: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=32)
    path: str = Field(min_length=1)

    @field_validator("namespace")
    @classmethod
    def _namespace_is_not_reserved(cls, value: str) -> str:
        if value == ABI_DOCUMENTS_TEMPLATE_NAMESPACE:
            raise ValueError(
                f"'{ABI_DOCUMENTS_TEMPLATE_NAMESPACE}' is reserved for the seeds "
                "ABI ships. Pick another namespace for this source."
            )
        return value


class SheetsTemplateSourceConfig(BaseModel):
    """One directory of Nexus Sheets seed workbooks, contributed by config."""

    model_config = ConfigDict(extra="forbid")

    namespace: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=32)
    path: str = Field(min_length=1)

    @field_validator("namespace")
    @classmethod
    def _namespace_is_not_reserved(cls, value: str) -> str:
        if value == ABI_SHEETS_TEMPLATE_NAMESPACE:
            raise ValueError(
                f"'{ABI_SHEETS_TEMPLATE_NAMESPACE}' is reserved for the seeds "
                "ABI ships. Pick another namespace for this source."
            )
        return value


class ModelPricingEntry(BaseModel):
    """LLM token cost for one model (USD per 1M tokens, May 2026 rates)."""

    model_config = ConfigDict(extra="forbid")

    input_per_million: float
    output_per_million: float
    label: str


class MarketplaceUsageTier(BaseModel):
    """A concrete usage scenario used to estimate monthly LLM token costs."""

    model_config = ConfigDict(extra="forbid")

    label: str
    interactions: int
    avg_tokens: int
    description: str


class MarketplacePricingConfig(BaseModel):
    """
    Maintenance fee configuration for Enterprise-tier marketplace agents.

    These are expert retainer fees — not software licenses. They fund the
    AI engineers doing continuous domain knowledge curation, model migration,
    ontology updates, and integration patching for each agent.
    """

    model_config = ConfigDict(extra="forbid")

    # Standard rate (live, fully maintained agents)
    maintenance_standard_usd: int = 499
    # Early-access rate (preview agents, introductory pricing)
    maintenance_early_access_usd: int = 299
    # CTA URL for Subscribe / Early Access buttons
    cta_url: str = "https://naas.ai/enterprise"
    # Module categories considered Enterprise-maintained
    enterprise_categories: list[str] = Field(default_factory=lambda: ["domain"])
    # Token split between input (system prompt + context) and output (answer)
    input_output_ratio: float = 0.6


class MarketplaceConfig(BaseModel):
    """Full marketplace configuration surfaced to the frontend via /api/modules/config."""

    model_config = ConfigDict(extra="forbid")

    pricing: MarketplacePricingConfig = Field(default_factory=MarketplacePricingConfig)

    usage_tiers: list[MarketplaceUsageTier] = Field(
        default_factory=lambda: [
            MarketplaceUsageTier(
                label="Starter",
                interactions=50,
                avg_tokens=2_000,
                description="~2 queries/day",
            ),
            MarketplaceUsageTier(
                label="Professional",
                interactions=300,
                avg_tokens=5_000,
                description="~10 queries/day",
            ),
            MarketplaceUsageTier(
                label="Scale",
                interactions=2_000,
                avg_tokens=10_000,
                description="~65 queries/day, team use",
            ),
        ]
    )

    # Prices in USD per 1M tokens (May 2026 rates).
    model_pricing: dict[str, ModelPricingEntry] = Field(
        default_factory=lambda: {
            "gpt-4o": ModelPricingEntry(
                input_per_million=2.50, output_per_million=10.00, label="GPT-4o"
            ),
            "gpt-4o-mini": ModelPricingEntry(
                input_per_million=0.15, output_per_million=0.60, label="GPT-4o mini"
            ),
            "gpt-4": ModelPricingEntry(
                input_per_million=30.00, output_per_million=60.00, label="GPT-4"
            ),
            "gpt-3.5-turbo": ModelPricingEntry(
                input_per_million=0.50, output_per_million=1.50, label="GPT-3.5 Turbo"
            ),
            "o1": ModelPricingEntry(input_per_million=15.00, output_per_million=60.00, label="o1"),
            "o3-mini": ModelPricingEntry(
                input_per_million=1.10, output_per_million=4.40, label="o3-mini"
            ),
            "claude-opus": ModelPricingEntry(
                input_per_million=15.00, output_per_million=75.00, label="Claude Opus"
            ),
            "claude-sonnet": ModelPricingEntry(
                input_per_million=3.00, output_per_million=15.00, label="Claude Sonnet"
            ),
            "claude-haiku": ModelPricingEntry(
                input_per_million=0.25, output_per_million=1.25, label="Claude Haiku"
            ),
            "gemini-1.5-pro": ModelPricingEntry(
                input_per_million=3.50, output_per_million=10.50, label="Gemini 1.5 Pro"
            ),
            "gemini-1.5-flash": ModelPricingEntry(
                input_per_million=0.075, output_per_million=0.30, label="Gemini Flash"
            ),
        }
    )


FeatureKey = Literal[
    "maps",
    "chat",
    "files",
    "agents",
    "skills",
    "apps",
    "marketplace",
    "search",
    "ontology",
    "graph",
    "datasets",
    "settings",
    "code",
    "slides",
    "documents",
    "sheets",
    "orchestrations",
    "notifications",
    "agent_session",
    "agent_session_logins",
    "vectors",
    "work",
]


class FeatureFlagsConfig(BaseModel):
    """Feature access policy exposed to Nexus frontend."""

    model_config = ConfigDict(extra="forbid")

    # A feature Nexus no longer has (``tasks``) is accepted, removed and warned about.
    _drop_retired_features = model_validator(mode="before")(drop_retired_features)

    enabled_features: list[FeatureKey] = Field(
        default_factory=lambda: [
            "maps",
            "chat",
            "files",
            "agents",
            "skills",
            "apps",
            "marketplace",
            "search",
            "ontology",
            "graph",
            "datasets",
            "settings",
            "slides",
            "documents",
            "sheets",
            "orchestrations",
            "vectors",
        ]
    )
    # The features a workspace made from now on starts with, for the organizations that do
    # not say it (services/iam/new_workspace_features.py), within ``enabled_features`` and
    # what its organization allows; it is then given no map of the platform either. Unset:
    # every enabled feature and every map. The workspaces already made are left as they are.
    new_workspace_features: list[FeatureKey] | None = None
    # The features each level uses, within each workspace's offer
    # (services/iam/levels.py): a level left out keeps its default
    # (``levels.VIEWER_FEATURES``, ``levels.MEMBER_FEATURES``,
    # ``levels.EXTERNAL_VIEWER_FEATURES``). A workspace admin uses every feature. Its
    # level policy is rewritten at the next start.
    level_features: dict[Literal["viewer", "member", "external_viewer"], list[FeatureKey]] = Field(
        default_factory=dict
    )
    # Whether a Viewer reads their My Files (and their platform storage). Off: the
    # level policy "Viewer access" denies it (services/iam/levels.py), rewritten at
    # the next start. A Member and a workspace admin always write theirs.
    viewer_my_files: bool = True
    # Deprecated: no role brings a feature, a policy does. Read once, when Nexus
    # moves what each role had in each workspace into that workspace's policy
    # "Features of <role>" (services/iam/role_features.py); a configuration
    # that still sets it gets a warning at start, and it does nothing.
    role_baseline: dict[str, list[FeatureKey]] = Field(
        default_factory=lambda: {
            "owner": [
                "maps",
                "chat",
                "files",
                "agents",
                "skills",
                "apps",
                "marketplace",
                "search",
                "ontology",
                "graph",
                "datasets",
                "settings",
                "slides",
                "documents",
                "sheets",
                "orchestrations",
                "vectors",
            ],
            "admin": [
                "maps",
                "chat",
                "files",
                "agents",
                "skills",
                "apps",
                "marketplace",
                "search",
                "ontology",
                "graph",
                "datasets",
                "settings",
                "slides",
                "documents",
                "sheets",
                "orchestrations",
                "vectors",
            ],
            "member": [
                "maps",
                "chat",
                "files",
                "datasets",
                "skills",
                "slides",
                "documents",
                "sheets",
                "vectors",
            ],
            "viewer": [
                "maps",
                "chat",
                "files",
                "datasets",
                "skills",
                "slides",
                "documents",
                "sheets",
                "vectors",
            ],
        }
    )
    # Deprecated: read once, when Nexus moves the per-workspace overrides
    # (services/iam/feature_overrides.py, then policy_tree.py). A feature turned
    # off leaves the workspace's access policy; one turned on is kept for whoever
    # held a role there then. Edit policies in Roles & permissions.
    workspace_overrides: dict[str, dict[FeatureKey, bool]] = Field(default_factory=dict)
    # Deprecated, with role_baseline: per-organization role_baseline overlays,
    # keyed by organization id. Read once, by the move of the role features.
    organization_overrides: dict[str, dict[str, list[FeatureKey]]] = Field(default_factory=dict)


class OrganizationMemberSeedConfig(BaseModel):
    """Deprecated: organization members are managed in the platform."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    # Deprecated (#1589): ``org_admin`` and ``level``.
    role: Literal["owner", "admin", "member"] = "member"
    org_admin: bool = False
    level: Literal["viewer", "member"] | None = None


class WorkspaceMemberSeedConfig(BaseModel):
    """Deprecated: workspace members are managed in the platform."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    # Deprecated (#1589): ``admin`` and ``level``.
    role: Literal["owner", "admin", "member", "viewer"] = "member"
    admin: bool = False
    level: Literal["viewer", "member"] | None = None


class WorkspaceSeedConfig(BaseModel):
    """Workspace definition applied on startup (upsert by slug)."""

    model_config = ConfigDict(extra="forbid")

    slug: str
    # Name, owner, group and branding are managed in the app; config.workspaces.yaml
    # snapshots them (core/workspaces_import replays it). Still accepted here,
    # bootstrap only; a workspace created without a name is named after its slug.
    name: str | None = None
    # Defaults to the organization owner. Org owners and admins reach every
    # workspace of their org without a membership row.
    owner_email: EmailStr | None = None
    # Deprecated and ignored by the seed (kept so older configs still load).
    members: list[WorkspaceMemberSeedConfig] = Field(default_factory=list)

    logo_url: str | None = None
    logo_emoji: str | None = None
    primary_color: str | None = "#22c55e"
    accent_color: str | None = None
    background_color: str | None = None
    background_image_url: str | None = None
    sidebar_color: str | None = None
    font_family: str | None = None
    # Group in the workspace lists ("Others" when empty). Bootstrap only: applied
    # when the workspace has no group yet, so a group changed in the UI stays.
    group: str | None = Field(default=None, max_length=100)
    # Client/module workspace default (``external.acme AcmeAgent``). When unset,
    # sync uses engine ``default_agent`` (typically naas_abi AbiAgent).
    default_agent: str | None = None
    agents: list[str] | None = None
    apps: list[str] | None = None
    # Shared modules offered whole (every agent, app, workflow and pipeline of
    # each, by module id), listed in "<W> access" beside the agents and apps.
    modules: list[str] | None = None
    # Initial assignments only; saved workspace resource policies take precedence.
    # Ontology catalog ids (``module:filename.ttl``). Exclusive when a list
    # is set: listed on, others off. Missing, null and empty lists show none.
    # owl:imports are not implied; explicitly list shared dependency files too.
    ontologies: list[str] | None = Field(default_factory=list)
    # Exact data graph grants. Missing policy exposes owned graphs only.
    graphs: WorkspaceGraphPolicyConfig = Field(default_factory=WorkspaceGraphPolicyConfig)
    # Initial Maps feeds and custom basemaps (see WorkspaceMapsSeedConfig).
    maps: WorkspaceMapsSeedConfig | None = None


class OrganizationSeedConfig(BaseModel):
    """Organization definition applied on startup (upsert by slug)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    slug: str
    owner_email: EmailStr | None = None
    # Deprecated and ignored by the seed (kept so older configs still load).
    members: list[OrganizationMemberSeedConfig] = Field(default_factory=list)
    workspaces: list[WorkspaceSeedConfig] = Field(default_factory=list)
    # The features its new workspaces start with, until someone chooses them in
    # Organization settings › Workspaces: unset, feature_flags.new_workspace_features.
    new_workspace_features: list[FeatureKey] | None = None

    logo_url: str | None = None
    logo_rectangle_url: str | None = None
    logo_emoji: str | None = None
    primary_color: str = "#22c55e"
    accent_color: str | None = None
    background_color: str | None = None
    font_family: str | None = None
    font_url: str | None = None

    login_card_max_width: str | None = None
    login_card_padding: str | None = None
    login_card_color: str | None = None
    login_text_color: str | None = None
    login_input_color: str | None = None
    login_border_radius: str | None = None
    login_bg_image_url: str | None = None
    show_terms_footer: bool = True
    show_powered_by: bool = False
    login_footer_text: str | None = None
    secondary_logo_url: str | None = None
    show_logo_separator: bool = False
    default_theme: str | None = None


class DatasetNamespaceConfig(BaseModel):
    """One entry of ``dataset_namespaces``: a namespace, a pattern or an owner template,
    and what the Datasets pages say of it."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=128)
    label: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def _a_namespace_pattern_or_template(cls, value: str) -> str:
        from naas_abi.apps.nexus.apps.api.app.services.datasets.namespaces import check_name

        try:
            return check_name(value)
        except ValueError as exc:
            raise ValueError(f"dataset_namespaces: {exc}") from exc


class DatasetNamespaceRegistryConfig(BaseModel):
    """One entry of ``dataset_namespace_registries``: a table a module records the
    namespaces it writes in (columns ``namespace``, ``label``, ``description``)."""

    model_config = ConfigDict(extra="forbid")

    namespace: str = Field(..., pattern=r"^[A-Za-z][A-Za-z0-9_]*$", max_length=128)
    table: str = Field(..., pattern=r"^[A-Za-z][A-Za-z0-9_]*$", max_length=128)


class Settings(BaseSettings):
    """Application settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",  # Ignore extra environment variables
    )

    # Tenant branding (tab title, favicon) and the platform's domain
    tenant: TenantConfig = Field(default_factory=TenantConfig)

    # The ontology namespace, as ``naas_abi``'s ``NexusConfig`` resolved it; unset,
    # ``ontology_namespace()`` derives it from ``tenant.domain`` the same way.
    ontology_base_uri: str | None = None

    # Feature access policy consumed by workspace bootstrap responses
    feature_flags: FeatureFlagsConfig = Field(default_factory=FeatureFlagsConfig)

    # Marketplace pricing, usage tiers, and model token costs
    marketplace: MarketplaceConfig = Field(default_factory=MarketplaceConfig)

    # Extra Slides base templates (a theme, and layouts of its own if any) for the
    # template picker. Additive: ABI's own default template is always served, so
    # this list holds only what a deploy adds.
    slides_template_sources: list[SlidesTemplateSourceConfig] = Field(default_factory=list)
    # Empty keeps ABI's own default template for a new deck. A deploy that adds
    # sources can point this at one of those ids, without ABI naming that source.
    slides_default_template_id: str | None = Field(default=None, max_length=96)
    # Qualified ids or bare stems omitted from the Slides picker. Decks made from
    # them keep their theme.
    slides_hidden_template_ids: list[str] = Field(default_factory=list)
    # The render check of a Slides save (#2205, headless Chromium). "required"
    # refuses a save with a 503 when Chromium cannot run, never saving unchecked;
    # "optional" is for development only: without Chromium, a save is checked at
    # levels 1 and 2 and the skip is logged (SLIDES_RENDER_CHECK=optional).
    slides_render_check: Literal["required", "optional"] = "required"
    documents_template_sources: list[DocumentsTemplateSourceConfig] = Field(default_factory=list)
    # Empty keeps ABI's own seed as the New Document default. A deploy that
    # adds sources can point this at one of those ids so a plain create
    # matches the picker, without ABI naming that source.
    documents_default_template_id: str | None = Field(default=None, max_length=96)
    # Qualified ids or bare stems omitted from the Documents picker. Create
    # and apply still accept them, so existing documents keep working.
    documents_hidden_template_ids: list[str] = Field(default_factory=list)
    sheets_template_sources: list[SheetsTemplateSourceConfig] = Field(default_factory=list)

    # Bootstrap users (created by email on startup). Keep this to platform
    # operators: everyone else is invited from the platform. is_superadmin
    # only promotes; demote with PATCH /api/admin/users/{id}.
    users: list[UserSeedConfig] = Field(default_factory=list)

    # Organization seed configs (upserted by slug on startup)
    organizations: list[OrganizationSeedConfig] = Field(default_factory=list)

    # Every user may create a personal workspace (in no organization) only when
    # on; organizations are the platform admins' to create either way.
    personal_workspaces: bool = False
    # The levels' model sets: ``models.member_set`` is the Member default set
    # (canonical model ids; empty by default, a deployment names its own).
    models: NexusModelsConfig = Field(default_factory=NexusModelsConfig)
    # The access move's choices: ``migration.default_workspace_admin`` (an email)
    # is made admin of every workspace the move leaves with none.
    migration: NexusMigrationConfig = Field(default_factory=NexusMigrationConfig)

    # App
    app_name: str = "NEXUS API"
    debug: bool = False
    environment: str = "development"
    nexus_env: str = "local"  # Environment name (local, cloudflare, staging)

    # API
    api_prefix: str = "/api"
    api_url: str = "http://localhost:8000"
    frontend_url: str = "http://localhost:3000"
    websocket_path: str = "/ws/socket.io"

    # Graph (Composer) query cache: TTL for cached page rows / count / column discovery.
    # Env: GRAPH_QUERY_CACHE_TTL_SECONDS. 0 disables caching (always live).
    graph_query_cache_ttl_seconds: int = 300

    # Where the graph read model (lists, KPIs, search of the Knowledge graph and Ontology
    # pages; ``services/graph_read_model``) is kept: Nexus's tables (``sql``), or memory
    # (``memory``: local development, rebuilt at each start). Env: GRAPH_READ_MODEL.
    graph_read_model: Literal["sql", "memory"] = "sql"

    # The engine's dataset namespaces every workspace's viewers and members read (the
    # platform's modules' shared data). None by default: a namespace is shared only
    # by naming it here, so the engine's own (the event archive, what a kernel job
    # writes) are never. Names only, no patterns.
    shared_dataset_namespaces: list[str] = Field(default_factory=list)

    @field_validator("shared_dataset_namespaces")
    @classmethod
    def _dataset_namespaces_are_names(cls, value: list[str]) -> list[str]:
        import re

        from naas_abi_core.services.dataset.DatasetPort import IDENTIFIER_PATTERN

        for name in value:
            if not re.match(IDENTIFIER_PATTERN, name):
                raise ValueError(f"shared_dataset_namespaces: {name!r} is not a namespace name")
        return list(dict.fromkeys(value))

    # What the deployment says of the dataset namespaces its modules write
    # (``services/datasets/namespaces.py``, #1935): each entry names a namespace, a pattern
    # (``crm_*``) or a template with one placeholder, ``{workspace}`` or ``{user}``
    # (``people__ws_{workspace}_*``: each workspace's own namespaces; ``people__user_{user}``:
    # each person's), with an optional ``label`` and ``description`` shown on the Datasets
    # pages. A plain string is an entry with its name alone. None by default: a namespace is
    # a workspace's own when placed in it, else given by its offer.
    dataset_namespaces: list[DatasetNamespaceConfig] = Field(default_factory=list)

    # The tables modules record the namespaces they write in, with a label and a
    # description (``services/datasets/namespaces.py``): read by Nexus as itself, cached.
    # Each of label and description: an exact entry of ``dataset_namespaces`` first, then a
    # registry's row, then a pattern or a template. None by default.
    dataset_namespace_registries: list[DatasetNamespaceRegistryConfig] = Field(default_factory=list)

    @field_validator("dataset_namespaces", mode="before")
    @classmethod
    def _dataset_namespace_entries(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [{"name": item} if isinstance(item, str) else item for item in value]
        return value

    def ontology_namespace(self) -> str:
        """The platform's ontology namespace (``ontology_iri.ontology_namespace``)."""
        return resolve_ontology_namespace(self.tenant.domain, self.ontology_base_uri)

    # Coding workspaces (Coder editor + Forgejo monorepo auto-clone). clone
    # host/scheme are what a *workspace container* uses to reach Forgejo (not the
    # admin API URL); docker_network is the network the workspace must join to
    # reach it (empty = don't attach).
    coding_repo_id: str = "abi/monorepo"
    coding_git_clone_scheme: str = "http"
    coding_git_clone_host: str = "forgejo:3000"
    coding_workspace_docker_network: str = ""
    # Externally-reachable Forgejo base (what a developer's laptop uses to push),
    # distinct from the internal clone host workspaces use. No trailing slash.
    coding_git_public_base: str = "https://git.nexus.localhost"
    # In-IDE agent bridge: the Nexus API base a *workspace* uses to reach the
    # OpenAI shim (Continue appends /api/v1), the default agent, and how long the
    # injected access token lives.
    coding_agent_api_base: str = "http://abi:9879"
    coding_default_agent: str = "AbiAgent"
    coding_agent_token_days: int = 30

    # Database
    database_url: str = "postgresql+asyncpg://nexus:nexus@localhost:5432/nexus"  # PostgreSQL only
    # The API process's connection pool (PostgreSQL; ``DATABASE_POOL_SIZE`` ...). A
    # request holds a connection only while a statement or a write transaction runs
    # (``core/released_session.py``), so a few connections serve many requests. The pool
    # opens one when it needs it and keeps it. One of the overflow is closed after its use:
    # its password handshake is work of the event loop, so a burst that lives on the
    # overflow makes every request slower. Hence most of the 30 are the pool's.
    database_pool_size: int = Field(default=25, ge=1)
    database_max_overflow: int = Field(default=5, ge=0)
    # Seconds a request waits for a free connection before it fails.
    database_pool_timeout: float = Field(default=30.0, gt=0)
    # PostgreSQL ends a session left idle inside a transaction this long (ms): a
    # safety net against a connection held across a wait. 0 leaves the server's.
    database_idle_in_transaction_timeout_ms: int = Field(default=0, ge=0)

    # Nexus has no login of its own: people sign in at an identity provider
    # (``identity.providers``, ``oidc_*`` below). Nothing here signs a token.
    #
    # Encrypts workspace secrets and the provider tokens of sessions (Fernet). Its
    # own key, never ``secret_key``: empty, it is generated and kept in the engine's
    # secret store as ``NEXUS_SECRETS_KEY`` (``core/secret_key.py``).
    secrets_encryption_key: str = ""
    # This key used to sign Nexus's tokens and encrypt the secrets. It
    # signs nothing now, and is read at start only to move what it encrypted under
    # ``secrets_encryption_key``; unset it once Nexus logged that it had.
    secret_key: str = ""
    # Lifetime of a link for opening /app-html apps (Bearer or ?token=): an IAM
    # grant: a longer setting is accepted and clamped to eight hours.
    app_html_access_token_expire_minutes: int = Field(default=60, ge=1, le=24 * 60)
    # Portal sign-in (``services/apps/AGENTS.md``, "Portal SSO"): an app id
    # (``<module_path>:<app_dir>``) to the HMAC secret its portal alone shares
    # (env PAGES_SSO_SECRETS, as JSON). An app that is not listed gets no token.
    # The old single ``pages_sso_secret`` / PAGES_SSO_SECRET signs nothing.
    # ``| str``: a value that is not JSON reaches the validator instead of failing
    # the settings source; it is read as no secrets, with an error logged.
    pages_sso_secrets: dict[str, str] | str = Field(default_factory=dict)
    pages_sso_expire_seconds: int = Field(default=300, ge=30, le=15 * 60)
    # Local development: `id=url` pairs, comma-separated (NEXUS_DEV_APP_URLS). The
    # SSO route takes the host of an app's entry as an audience only on a local
    # Nexus on loopback (`services/apps/pages_sso.dev_app_url`); `next dev` frames it.
    nexus_dev_app_urls: str = ""
    # Apps builder: "Submit" sends an app project to its source repository
    # (GitHub owner/name) as a review branch. Off unless both the repo and
    # APPS_SUBMIT_TOKEN (env only, never in config files) are set.
    apps_submit_repo: str = ""
    apps_submit_base_branch: str = "main"
    apps_submit_token: str = ""
    apps_submit_open_pull_request: bool = True
    apps_submit_api_base: str = "https://api.github.com"
    apps_submit_web_base: str = "https://github.com"
    # Lifetime of an /app-preview/ token (the editor re-mints on reload).
    app_preview_token_expire_minutes: int = Field(default=60, ge=1, le=24 * 60)
    # Lifetime of an /app-remote/ grant (a remote module's app, reopened to renew).
    remote_app_grant_expire_minutes: int = Field(default=8 * 60, ge=1, le=24 * 60)
    # The name an email Nexus sends (an invitation) calls the application.
    email_app_name: str = "NEXUS"

    # Outgoing email "From" metadata. Transport details (host, credentials,
    # adapter type) live in the engine config under `services.email`.
    email_from_address: EmailStr = "no-reply@nexus.example.com"
    email_from_name: str = "NEXUS"

    # Rate Limiting
    rate_limit_enabled: bool = True
    rate_limit_attempts: int = 5  # Max attempts per account (or inviting user) per window
    rate_limit_ip_attempts: int = 20  # Max attempts per client IP per window
    rate_limit_window_seconds: int = 300  # 5-minute window
    # Invitation emails one organization (or a workspace in none) may send a day.
    invitation_mails_per_day: int = 200

    # Sign-in through the engine's identity providers (``identity.providers``).
    # The session is an httpOnly, Secure cookie the API holds; "none" is for a
    # web app on another site than the API (it then needs HTTPS on both).
    oidc_session_cookie: str = Field(default="nexus_session", pattern=r"^[A-Za-z0-9_-]{1,64}$")
    oidc_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    oidc_session_max_age_hours: int = Field(default=7 * 24, ge=1, le=90 * 24)
    # Where providers send the browser back; default {api_url}/api/auth/oidc/callback.
    oidc_redirect_uri: str | None = None
    # Origins of other relying parties of the built-in IdP (/idp); Nexus's own
    # (the redirect URI's and the web app's) are implied.
    idp_client_origins: list[str] = Field(default_factory=list)
    # Third-party web apps (a client portal) that sign a person in at one of the
    # engine's identity providers and call the OpenAI gateway as that person, with
    # a token their service key buys at /api/iam/token (#2046). Their redirect URIs'
    # origins may sign in at /idp. ``services/relying_apps/registry.py``.
    relying_apps: list[RelyingAppConfig] = Field(default_factory=list)

    @field_validator("relying_apps", mode="after")
    @classmethod
    def _check_relying_apps(cls, value: list[RelyingAppConfig]) -> list[RelyingAppConfig]:
        return validate_relying_apps(value)

    @field_validator("pages_sso_secrets", mode="before")
    @classmethod
    def _read_portal_secrets(cls, value: Any) -> dict[str, str]:
        from naas_abi.apps.nexus.apps.api.app.services.apps.pages_sso import (
            read_portal_secrets,
        )

        return read_portal_secrets(value)

    def model_post_init(self, __context: Any) -> None:
        """Adjust settings based on environment after initialization (pydantic v2 hook)."""
        # Make Ollama autostart opt-in and local-only
        # - Enable by setting ENABLE_OLLAMA_AUTOSTART=true
        # - Force OFF unless environment is development or nexus_env is local
        if not (self.environment == "development" or self.nexus_env == "local"):
            self.enable_ollama_autostart = False

    # Files: the limits of a folder archive (``files.archive``; the ``FILES``
    # environment variable as JSON, ``{"archive": {"max_files": 5000}}``).
    files: FilesConfig = Field(default_factory=FilesConfig)

    # The largest request body /api/ reads (413 past it). Upload routes keep
    # their own, smaller caps; remote apps (/app-remote/) set theirs.
    max_request_body_bytes: int = 64 * 1024 * 1024

    # Security Headers
    enable_security_headers: bool = True
    content_security_policy: str | None = None  # Set in production

    # ABI Engine
    abi_api_url: str = "http://localhost:8001"

    # Origins (``host:port`` or a URL) of model servers on the deployment's own
    # network: an inference server, a model gateway. Chat providers reach
    # public addresses only, plus these origins and, for Ollama calls, the
    # platform Ollama's origin.
    provider_allowed_origins: list[str] = Field(default_factory=list)

    # OpenAI (for embeddings/fallback)
    openai_api_key: str | None = None

    # Anthropic (Claude)
    anthropic_api_key: str | None = None

    # Cloudflare Workers AI
    cloudflare_api_token: str | None = None
    cloudflare_account_id: str | None = None

    # Local AI (Ollama) autostart
    # Default OFF; enabled automatically in local development.
    enable_ollama_autostart: bool = False


def settings_environment(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """What ``Settings`` reads its values from: its ``env_file`` (``.env``),
    overridden by the process environment, as pydantic-settings orders them."""
    from dotenv import dotenv_values

    env_file = Settings.model_config.get("env_file")
    files = env_file if isinstance(env_file, (list, tuple)) else [env_file] if env_file else []
    merged: dict[str, str] = {}
    for path in files:
        if Path(path).is_file():
            values = dotenv_values(path, encoding=Settings.model_config.get("env_file_encoding"))
            merged.update({k: v for k, v in values.items() if v is not None})
    merged.update(os.environ if environ is None else environ)
    return merged


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()


settings = get_settings()


def current_secrets_key() -> str:
    """The key that encrypts workspace secrets, read at call time.

    ``naas_abi`` replaces ``settings`` after this module is imported, so a
    module-level ``from ... import settings`` can hold a stale object. Empty only
    before the API resolved it at start: nothing is encrypted under no key.
    """
    key = settings.secrets_encryption_key
    if not key:
        raise RuntimeError(
            "No secrets encryption key is loaded: the API resolves it at start (core/secret_key.py)"
        )
    return key
