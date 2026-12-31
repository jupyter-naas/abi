from datetime import timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI
from naas_abi_core import logger
from naas_abi_core.module.jobs import JobContext, job
from naas_abi_core.module.Module import (
    BaseModule,
    ModuleConfiguration,
    ModuleDependencies,
)
from naas_abi_core.services.activity_log.ActivityLogService import ActivityLogService
from naas_abi_core.services.bus.BusService import BusService
from naas_abi_core.services.cache.CacheService import CacheService
from naas_abi_core.services.dataset.DatasetService import DatasetService
from naas_abi_core.services.email.EmailService import EmailService
from naas_abi_core.services.event.EventService import EventService
from naas_abi_core.services.keyvalue.KeyValueService import KeyValueService
from naas_abi_core.services.model_registry.ModelRegistryService import (
    ModelRegistryService,
)
from naas_abi_core.services.notification.NotificationService import NotificationService
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.triple_store.TripleStoreService import TripleStoreService
from naas_abi_core.services.vector_store.VectorStoreService import VectorStoreService
from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from naas_abi.apps.nexus.access_config import NexusMigrationConfig, NexusModelsConfig
from naas_abi.apps.nexus.files_config import FilesConfig
from naas_abi.apps.nexus.graph_policy_config import WorkspaceGraphPolicyConfig
from naas_abi.apps.nexus.maps_seed_config import WorkspaceMapsSeedConfig
from naas_abi.apps.nexus.ontology_iri import normalize_domain, ontology_namespace
from naas_abi.apps.nexus.retired_features import drop_retired_features
from naas_abi.apps.nexus.user_seed_config import UserSeedConfig

# Generated from the nexus catalog (``...services/iam/action_types.py``); named here,
# not imported, so loading the module does not load the Nexus API.
NEXUS_ACTION_TYPES_FILE = (
    Path(__file__).resolve().parent
    / "apps/nexus/apps/api/app/services/iam/ontologies/modules/NexusActionTypes.ttl"
)
# The event types of Nexus's own administration changes (#1866) and its other events
# (#1868: identity events, settings, organizations, app projects), which realize nexus
# actions, and the links of the engine's event types to the nexus actions they record.
NEXUS_EVENT_ONTOLOGY_FILES = tuple(
    Path(__file__).resolve().parent / f"apps/nexus/apps/api/app/services/{path}"
    for path in (
        "accounts/ontologies/modules/AccountEventOntology.ttl",
        "apps/ontologies/modules/AppProjectEventOntology.ttl",
        "iam/ontologies/modules/NexusActionEventOntology.ttl",
        "identity_events/ontologies/modules/IdentityEventOntology.ttl",
        "organizations/ontologies/modules/OrganizationEventOntology.ttl",
        "settings/ontologies/modules/SettingsEventOntology.ttl",
        "sysadmin/ontologies/modules/SysadminEventOntology.ttl",
    )
)

# The platform ontology (#2234): what every workspace reads of the platform, read only.
PLATFORM_ONTOLOGY_FILE = (
    Path(__file__).resolve().parent / "ontologies/modules/PlatformOntology.ttl"
)
# Its part generated from IAM's catalogs (services, features, built-in roles), which it
# imports: read through it, never listed on its own (``services/iam/iam_ontology.py``).
IAM_ONTOLOGY_FILE = PLATFORM_ONTOLOGY_FILE.with_name("IAMOntology.ttl")


def platform_ontology_files() -> tuple[str, ...]:
    """Where the platform ontology's imports are found: the kernel services' ontologies
    (events, actions), naas_abi's own modules (the Nexus platform model, the IAM ontology,
    ABI's base ontologies) and Nexus's action types and event types. A workspace lists
    the platform ontology alone; Nexus reads those of these it imports, transitively
    (``services/ontology/service._platform_imports``)."""
    from naas_abi_core.engine.engine_loaders.EngineOntologyLoader import core_ontologies

    own = sorted(str(p) for p in PLATFORM_ONTOLOGY_FILE.parent.glob("*.ttl"))
    nexus = [str(p) for p in (NEXUS_ACTION_TYPES_FILE, *NEXUS_EVENT_ONTOLOGY_FILES)]
    return tuple(dict.fromkeys([*core_ontologies(), *own, *nexus]))


def _initialize_nexus_service_registry() -> None:
    try:
        from naas_abi.apps.nexus.apps.api.app.services.registry_bootstrap import (
            initialize_nexus_service_registry,
        )

        initialize_nexus_service_registry()
    except Exception:  # noqa: BLE001,S110
        # Registry warm-up must never block module import.
        pass


class ModelPricingEntry(BaseModel):
    """LLM token cost for one model (USD per 1M tokens)."""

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
    """Maintenance fee configuration (expert retainer, not a license)."""

    model_config = ConfigDict(extra="forbid")

    maintenance_standard_usd: int = 499
    maintenance_early_access_usd: int = 299
    cta_url: str = "https://naas.ai/enterprise"
    enterprise_categories: list[str] = Field(default_factory=lambda: ["domain"])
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
            "o1": ModelPricingEntry(
                input_per_million=15.00, output_per_million=60.00, label="o1"
            ),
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


class TenantConfig(BaseModel):
    """Tenant branding surfaced to the browser (tab title, favicon, etc.)."""

    model_config = ConfigDict(extra="forbid")

    # The site's name (Nexus Platform Settings > General); the tab title stands in.
    name: str | None = None
    # The platform's domain (a host name, ``example.org``). The ontology namespace
    # is ``https://ontology.<domain>/`` unless ``ontology_base_uri`` names one.
    domain: str | None = None
    tab_title: str = "ABI Nexus | naas.ai"
    favicon_url: str | None = None
    logo_url: str | None = None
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
    show_powered_by: bool = True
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
    # Opt-in: only when listed in enabled_features.
    "code",
    # Business slides (Forgejo decks + Monaco). On for members by default.
    "slides",
    # Business documents (Forgejo HTML docs + Monaco). On for members by default.
    "documents",
    # Business sheets (Forgejo HTML workbook + XLSX export).
    "sheets",
    "orchestrations",
    # The inbox, the bell and web push. Opt-in, read at the platform only: not in
    # _ALL_FEATURES.
    "notifications",
    # Agent sessions (/api/agent-sessions). Opt-in: not in _ALL_FEATURES.
    "agent_session",
    # A person's own logins for agent sessions (/api/agent-logins). Opt-in: not in
    # _ALL_FEATURES.
    "agent_session_logins",
    # The workspace's vector collections (the engine's vector store).
    "vectors",
    # Work: projects, tasks and workflows (the core work service). Opt-in: not in
    # _ALL_FEATURES.
    "work",
]

# Default catalog (excludes opt-in features like "code").
_ALL_FEATURES: list[FeatureKey] = [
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


def _default_enabled_features() -> list[FeatureKey]:
    return list(_ALL_FEATURES)


class FeatureFlagsConfig(BaseModel):
    """Feature access policy exposed to Nexus frontend."""

    model_config = ConfigDict(extra="forbid")

    # A feature Nexus no longer has (``tasks``) is accepted, removed and warned about.
    _drop_retired_features = model_validator(mode="before")(drop_retired_features)

    enabled_features: list[FeatureKey] = Field(
        default_factory=_default_enabled_features
    )
    # The features a new workspace starts with (the Nexus Settings'
    # feature_flags.new_workspace_features): unset, every one, and every map.
    new_workspace_features: list[FeatureKey] | None = None
    # The features each level uses, within each workspace's offer (the Nexus
    # Settings' feature_flags.level_features): unset, every level its default.
    level_features: dict[Literal["viewer", "member"], list[FeatureKey]] | None = None
    # Deprecated: no role brings a feature, a policy does. Nexus reads these once,
    # when it moves what each role had into each workspace's policies, then
    # warns while a configuration still sets them. Left unset (None), Nexus
    # uses the defaults the role features had.
    role_baseline: dict[str, list[FeatureKey]] | None = None
    organization_overrides: dict[str, dict[str, list[FeatureKey]]] | None = None
    workspace_overrides: dict[str, dict[FeatureKey, bool]] | None = None


class SlidesTemplateSourceConfig(BaseModel):
    """An extra tree of Nexus Slides seed decks, declared by the deploy.

    ABI serves the seeds it ships under ``abi/``. Anything else in the picker
    is named here rather than in ABI, so the module never has to know which
    application installed it. Validated again by the API's own model.
    """

    model_config = ConfigDict(extra="forbid")

    # Prefixed onto every template id from this tree (``<namespace>/<id>``).
    namespace: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=32)

    # Directory of ``<id>.html`` seeds plus an optional ``catalog.json``.
    path: str = Field(min_length=1)


class DocumentsTemplateSourceConfig(BaseModel):
    """An extra tree of Nexus Documents seed templates, declared by the deploy."""

    model_config = ConfigDict(extra="forbid")

    namespace: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=32)
    path: str = Field(min_length=1)


class SheetsTemplateSourceConfig(BaseModel):
    """Extra Nexus Sheets seed workbooks declared by the deploy."""

    model_config = ConfigDict(extra="forbid")

    namespace: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=32)
    path: str = Field(min_length=1)


class OrganizationMemberSeedConfig(BaseModel):
    """Organization member assignment."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    # Deprecated (#1589): ``org_admin`` and ``level``.
    role: Literal["owner", "admin", "member"] = "member"
    org_admin: bool = False
    level: Literal["viewer", "member"] | None = None


class WorkspaceMemberSeedConfig(BaseModel):
    """Workspace member assignment."""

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
    owner_email: EmailStr | None = None
    members: list[WorkspaceMemberSeedConfig] = Field(default_factory=list)
    # Group in the workspace lists ("Others" when empty); bootstrap only.
    group: str | None = Field(default=None, max_length=100)

    # Workspace-level theming
    logo_url: str | None = None
    logo_emoji: str | None = None
    primary_color: str | None = "#22c55e"
    accent_color: str | None = None
    background_color: str | None = None
    background_image_url: str | None = None
    sidebar_color: str | None = None
    font_family: str | None = None
    # Same syntax as engine ``default_agent``: ``module AgentClass``.
    default_agent: str | None = None
    # Registry refs (``module AgentClass``) enabled in this workspace.
    # ``None`` means the engine default agent only. A list is exclusive:
    # listed on, others off. An empty list enables none.
    agents: list[str] | None = None
    # Catalog ``app_id`` values (``module.path:folder``) to enable at boot.
    # ``None`` means no seed; missing app-config rows default to off.
    apps: list[str] | None = None
    # Shared modules the workspace offers whole (every agent, app, workflow and
    # pipeline of each, by module id): listed in its access policy, "<W> access",
    # beside the agents and apps above. A module listed nowhere is offered nowhere.
    modules: list[str] | None = None
    # Ontology catalog ids (``module:filename.ttl``). Exclusive when a list
    # is set: listed on, others off. Missing, null and empty lists show none.
    # owl:imports are not implied; explicitly list shared dependency files too.
    ontologies: list[str] | None = Field(default_factory=list)
    # Exact data graph grants. Missing policy exposes owned graphs only.
    graphs: WorkspaceGraphPolicyConfig = Field(
        default_factory=WorkspaceGraphPolicyConfig
    )
    # Initial Maps feeds and custom basemaps (see WorkspaceMapsSeedConfig).
    maps: WorkspaceMapsSeedConfig | None = None


class OrganizationSeedConfig(BaseModel):
    """Organization definition applied on startup (upsert by slug).

    Existing orgs get their branding fields updated.
    New orgs are created when ``owner_email`` resolves to a known user.
    """

    model_config = ConfigDict(extra="forbid")

    # Identity (slug is the upsert key)
    name: str
    slug: str
    owner_email: EmailStr | None = None
    members: list[OrganizationMemberSeedConfig] = Field(default_factory=list)
    workspaces: list[WorkspaceSeedConfig] = Field(default_factory=list)
    # The features its new workspaces start with, until someone chooses them in
    # Organization settings › Workspaces: unset, feature_flags.new_workspace_features.
    new_workspace_features: list[FeatureKey] | None = None

    # Branding
    logo_url: str | None = None
    logo_rectangle_url: str | None = None
    logo_emoji: str | None = None
    primary_color: str = "#22c55e"
    accent_color: str | None = None
    background_color: str | None = None
    font_family: str | None = None
    font_url: str | None = None

    # Login page styling
    login_card_max_width: str | None = None
    login_card_padding: str | None = None
    login_card_color: str | None = None
    login_text_color: str | None = None
    login_input_color: str | None = None
    login_border_radius: str | None = None
    login_bg_image_url: str | None = None
    show_terms_footer: bool = True
    show_powered_by: bool = True
    login_footer_text: str | None = None
    secondary_logo_url: str | None = None
    show_logo_separator: bool = False
    default_theme: str | None = None


# Settings of the login Nexus used to have: password, magic link, one-time
# code and refresh tokens. Accepted and ignored so an older configuration loads.
NEXUS_REMOVED_LOGIN_SETTINGS = frozenset(
    {
        "auth_password_enabled",
        "auth_signup_enabled",
        "magic_link_allow_signup",
        "access_token_expire_minutes",
        "refresh_token_expire_days",
        "magic_link_expire_minutes",
        "magic_link_max_active",
        "magic_link_path",
        "magic_link_email_subject_template",
        "magic_link_email_text_template",
        "magic_link_email_html_template",
        "otp_code_length",
        "otp_max_attempts",
        "log_otp_codes_when_email_unavailable",
    }
)
NEXUS_RENAMED_SETTINGS = {
    "magic_link_email_app_name": "email_app_name",
    "rate_limit_login_attempts": "rate_limit_attempts",
}


class NexusConfig(BaseModel):
    """Nexus runtime settings wired into app.core.config.Settings."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _accept_the_login_settings_nexus_dropped(cls, data: Any) -> Any:
        """A project that configured the login Nexus used to have still
        loads: those keys are ignored, with a note saying why; ``secret_key`` and
        two renamed settings keep their value. ``pages_sso_secret``, the secret
        every portal shared, is ignored too: each portal app has its own in
        ``pages_sso_secrets``. So is ``abi_api_key``, the shared deployment key:
        each caller has its own credential."""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for old, new in NEXUS_RENAMED_SETTINGS.items():
            if old in data:
                data.setdefault(new, data.pop(old))
        if (
            "pages_sso_secret" in data
            and str(data.pop("pages_sso_secret") or "").strip()
        ):
            # An empty key (old templates) is dropped without a word: no portal used it.
            logger.warning(
                "nexus_config: pages_sso_secret is ignored. No portal gets a token from it "
                "any more: move the secret under the portal's app id in pages_sso_secrets "
                '({"<module_path>:<app_dir>": "{{ secret.X }}"}, or the PAGES_SSO_SECRETS '
                "JSON), and give each portal its own secret."
            )
        if "abi_api_key" in data and str(data.pop("abi_api_key") or "").strip():
            # The shared deployment key (#1354). Empty (old templates): dropped silently.
            logger.warning(
                "nexus_config: abi_api_key is ignored. Nexus has no shared deployment "
                "key any more: each caller uses its own credential (a personal API key "
                "abi_pk_, an app link abi_gk_). Remove it from the configuration."
            )
        dropped = sorted(k for k in NEXUS_REMOVED_LOGIN_SETTINGS if k in data)
        for key in dropped:
            data.pop(key)
        if dropped:
            logger.warning(
                "nexus_config: %s are ignored: Nexus has no login of its own any more "
                "(people sign in at the identity provider, `abi user migrate` moves the "
                "old accounts). Remove them from the configuration.",
                ", ".join(dropped),
            )
        return data

    app_name: str = "NEXUS API"
    debug: bool = False
    environment: str = "development"
    nexus_env: str = "local"

    api_prefix: str = "/api"
    api_url: str = "http://localhost:9879"
    frontend_url: str = "http://localhost:3042"
    websocket_path: str = "/ws/socket.io"

    database_url: str = "postgresql+asyncpg://nexus:nexus@localhost:5432/nexus"

    # The ontology namespace new graphs and ontologies are named in. Unset, it is
    # ``https://ontology.<tenant.domain>/``, or ``http://ontology.naas.ai/`` without
    # a domain (``_resolve_the_ontology_namespace``). Existing IRIs never move.
    ontology_base_uri: str = "http://ontology.naas.ai/"

    # Where the graph read model is kept: Nexus's tables (``sql``) or memory
    # (``memory``, local development). The triple store stays the source of truth.
    graph_read_model: Literal["sql", "memory"] = "sql"

    # Nexus has no login of its own: people sign in at an identity provider
    # (``identity.providers``). ``secrets_encryption_key`` encrypts workspace
    # secrets (generated into the secret store as NEXUS_SECRETS_KEY when empty).
    # ``secret_key`` signs nothing; it is read at start only to move what it once
    # encrypted under ``secrets_encryption_key``.
    secrets_encryption_key: str = ""
    secret_key: str = ""
    # App id (``<module_path>:<app_dir>``) to its portal's own sign-in secret.
    pages_sso_secrets: dict[str, str] = Field(default_factory=dict)
    pages_sso_expire_seconds: int = 300
    email_app_name: str = "NEXUS"
    email_from_address: EmailStr = "no-reply@nexus.example.com"
    email_from_name: str = "NEXUS"

    rate_limit_enabled: bool = True
    rate_limit_attempts: int = 5
    rate_limit_ip_attempts: int = 20
    rate_limit_window_seconds: int = 300

    # Sign-in through the engine's identity providers (identity.providers).
    oidc_session_cookie: str = Field(
        default="nexus_session", pattern=r"^[A-Za-z0-9_-]{1,64}$"
    )
    oidc_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    oidc_session_max_age_hours: int = Field(default=7 * 24, ge=1, le=90 * 24)
    oidc_redirect_uri: str | None = None
    # Origins of relying parties other than Nexus that sign in at the built-in
    # IdP (/idp): a login page's forms may redirect there, and /idp/authorize
    # refuses any redirect_uri on another origin. Nexus's own are implied.
    idp_client_origins: list[str] = Field(default_factory=list)
    # Third-party web apps that sign a person in at an identity provider and call
    # the OpenAI gateway as them (#2046): id, provider, client_id, redirect_uris,
    # service_account, scope, admits. Checked when Nexus's settings load
    # (services/relying_apps/registry.py).
    relying_apps: list[dict[str, Any]] = Field(default_factory=list)

    enable_security_headers: bool = True
    content_security_policy: str | None = None

    abi_api_url: str = "http://localhost:9879"
    # Origins (``host:port`` or a URL) of model servers on the deployment's own
    # network: a workspace's ABI server, a model gateway. Chat providers reach
    # public addresses only, plus these origins and, for Ollama calls, the
    # platform Ollama's origin.
    provider_allowed_origins: list[str] = Field(default_factory=list)
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    cloudflare_api_token: str | None = None
    cloudflare_account_id: str | None = None
    enable_ollama_autostart: bool = False

    tenant: TenantConfig = Field(default_factory=TenantConfig)
    feature_flags: FeatureFlagsConfig = Field(default_factory=FeatureFlagsConfig)
    marketplace: MarketplaceConfig = Field(default_factory=MarketplaceConfig)
    slides_template_sources: list[SlidesTemplateSourceConfig] = Field(
        default_factory=list
    )
    slides_default_template_id: str | None = None
    slides_hidden_template_ids: list[str] = Field(default_factory=list)
    documents_template_sources: list[DocumentsTemplateSourceConfig] = Field(
        default_factory=list
    )
    documents_default_template_id: str | None = None
    documents_hidden_template_ids: list[str] = Field(default_factory=list)
    sheets_template_sources: list[SheetsTemplateSourceConfig] = Field(
        default_factory=list
    )
    users: list[UserSeedConfig] = Field(default_factory=list)
    organizations: list[OrganizationSeedConfig] = Field(default_factory=list)
    # Off: only organization admins create workspaces (in their organization) and
    # only the platform admins create organizations. On: every user may also
    # create a personal workspace, in no organization.
    personal_workspaces: bool = False
    # The model sets of the levels (``NexusModelsConfig``).
    models: NexusModelsConfig = Field(default_factory=NexusModelsConfig)
    # The access move's choices (``NexusMigrationConfig``).
    migration: NexusMigrationConfig = Field(default_factory=NexusMigrationConfig)
    # Files: the limits of a folder archive (``files.archive``: max_files,
    # max_bytes, max_concurrent, max_per_user).
    files: FilesConfig = Field(default_factory=FilesConfig)
    # Datasets (#1935): the namespaces every workspace reads, what the deployment declares
    # of its modules' namespaces (whose, label, description), and the tables modules record
    # theirs in. Checked by Nexus's ``Settings`` (``services/datasets/namespaces.py``).
    shared_dataset_namespaces: list[str] = Field(default_factory=list)
    dataset_namespaces: list[str | dict[str, Any]] = Field(default_factory=list)
    dataset_namespace_registries: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def _resolve_the_ontology_namespace(self) -> "NexusConfig":
        """The one place the namespace is decided: an explicit ``ontology_base_uri``
        wins, else the tenant's domain gives ``https://ontology.<domain>/``, else the
        default stays. The Nexus settings get the resolved value."""
        explicit = (
            self.ontology_base_uri
            if "ontology_base_uri" in self.model_fields_set
            else None
        )
        self.ontology_base_uri = ontology_namespace(self.tenant.domain, explicit)
        return self


# Settings the Nexus ``Settings`` also reads from the environment. Passing
# NexusConfig's defaults for them as init kwargs would shadow ``SECRET_KEY`` /
# ``SECRETS_ENCRYPTION_KEY`` /
# ``ENVIRONMENT`` / ``NEXUS_ENV``, so they are forwarded only when set in yaml.
# ``api_url`` and ``frontend_url`` too: ``abi dev up`` binds each worktree's own
# ports and tells the API through ``API_URL`` / ``FRONTEND_URL``, which the
# sign-in redirect URI (``<api_url>/api/auth/oidc/callback``) must follow.
# ``files`` too: the archive limits may come from ``FILES`` (JSON) when the yaml
# has no ``files:``.
_ENV_OVERRIDABLE_NEXUS_FIELDS = (
    "files",
    # The datasets' declarations: ``SHARED_DATASET_NAMESPACES`` and the others (JSON).
    "shared_dataset_namespaces",
    "dataset_namespaces",
    "dataset_namespace_registries",
    "secret_key",
    "secrets_encryption_key",
    "environment",
    "nexus_env",
    "api_url",
    "frontend_url",
)


def nexus_settings_kwargs(nexus_config: NexusConfig) -> dict[str, Any]:
    """Build the kwargs for the Nexus ``Settings`` from the module config."""
    settings_kwargs = nexus_config.model_dump(exclude_none=True)
    for field in _ENV_OVERRIDABLE_NEXUS_FIELDS:
        if field not in nexus_config.model_fields_set:
            settings_kwargs.pop(field, None)
    # An empty yaml map (``pages_sso_secrets: {}``, or only empty secrets) would
    # override ``PAGES_SSO_SECRETS``.
    from naas_abi.apps.nexus.apps.api.app.services.apps.pages_sso import portal_secrets

    secrets = portal_secrets(settings_kwargs.get("pages_sso_secrets"))
    if secrets:
        settings_kwargs["pages_sso_secrets"] = secrets
    else:
        settings_kwargs.pop("pages_sso_secrets", None)
    return settings_kwargs


# Module settings of removed features: still accepted (the configuration forbids unknown
# keys), ignored, and warned about once by the process.
REMOVED_MODULE_SETTINGS: dict[str, str] = {
    "opencode_coding_agent": "the OpenCode coding agent was removed; agent sessions replace it.",
}
_warned_removed_settings: set[str] = set()


class ABIModule(BaseModule):
    # ``api(app)`` mounts the Nexus API, which checks every caller itself
    # (sessions, personal keys, its public sign-in and branding pages).
    api_checks_its_callers = True

    dependencies: ModuleDependencies = ModuleDependencies(
        modules=[
            "naas_abi_core.modules.templatablesparqlquery",
            "naas_abi_marketplace.ai.chatgpt#soft",
            "naas_abi_marketplace.ai.anthropic#soft",
            "naas_abi_marketplace.ai.deepseek#soft",
            "naas_abi_marketplace.ai.gemini#soft",
            "naas_abi_marketplace.ai.gemma#soft",
            "naas_abi_marketplace.ai.grok#soft",
            "naas_abi_marketplace.ai.llama#soft",
            "naas_abi_marketplace.ai.mistral#soft",
            "naas_abi_marketplace.ai.perplexity#soft",
            "naas_abi_marketplace.ai.qwen#soft",
            "naas_abi_marketplace.applications.bodo#soft",
            "naas_abi_marketplace.applications.git#soft",
            "naas_abi_marketplace.applications.naas#soft",
            "naas_abi_marketplace.domains.external#soft",
            "naas_abi_marketplace.domains.finance#soft",
            "naas_abi_marketplace.domains.intelligence#soft",
            "naas_abi_marketplace.domains.intelligence.modules.organizations#soft",
            "naas_abi_marketplace.domains.intelligence.modules.people#soft",
            "naas_abi_marketplace.domains.intelligence.modules.wsr#soft",
            "naas_abi_marketplace.domains.logistics#soft",
            "naas_abi_marketplace.domains.operations#soft",
            "naas_abi_marketplace.domains.operations.modules.document#soft",
            "naas_abi_marketplace.domains.operations.modules.ontology_engineer#soft",
            "naas_abi_marketplace.domains.operations.modules.support#soft",
            "naas_abi_marketplace.domains.personnel#soft",
            "naas_abi_marketplace.domains.plans#soft",
            "naas_abi_marketplace.domains.signals#soft",
            "naas_abi_marketplace.domains.training#soft",
        ],
        services=[
            Secret,
            TripleStoreService,
            ObjectStorageService,
            DatasetService,
            VectorStoreService,
            BusService,
            # Nexus's limits shared by its API processes (coordination, #1795).
            KeyValueService,
            CacheService,
            EmailService,
            ActivityLogService,
            EventService,
            ModelRegistryService,
            # Nexus's inbox, bell and web push (services/notifications).
            NotificationService,
        ],
    )

    class Configuration(ModuleConfiguration):
        """
        Configuration example:

        module: naas_abi
        enabled: true
        config:
            datastore_path: "abi"
            workspace_id: "{{ secret.WORKSPACE_ID }}"
            storage_name: "{{ secret.STORAGE_NAME }}"
            nexus_config:
                # All settings accepted by app.core.config.Settings
                database_url: "postgresql+asyncpg://nexus:nexus@localhost:5432/nexus"
                api_url: "http://localhost:9879"
                frontend_url: "http://localhost:3042"
                websocket_path: "/ws/socket.io"
                # Where new graphs and ontologies are named. Leave it unset to
                # derive it from tenant.domain (https://ontology.<domain>/); with
                # neither it is "http://ontology.naas.ai/". Existing IRIs never move.
                # ontology_base_uri: "https://ontology.example.com/"
                tenant:
                    tab_title: "My Portal"
                    favicon_url: "https://example.com/favicon.ico"
                    # The platform's domain (a host name): shown in Platform
                    # Settings > General, and the ontology namespace
                    # https://ontology.example.com/ unless ontology_base_uri is set.
                    domain: "example.com"
                # Extra Slides base templates (<stem>/theme.json, optional
                # <stem>/layouts/). Additive: ABI's own default template is
                # always served, under the reserved "abi" namespace.
                slides_template_sources:
                    - namespace: "acme"
                      path: "src/acme/assets/slides/templates"
                users:
                    - email: "owner@example.com"
                      name: "Owner User"
                organizations:
                    - name: "My Company"
                      slug: "my-company"
                      owner_email: "admin@example.com"
                      logo_url: "https://example.com/logo-square.png"
                      logo_rectangle_url: "https://example.com/logo-rectangle.png"
                      primary_color: "#FF5500"
                      accent_color: "#1E293B"
                      login_footer_text: "© 2026 My Company"
                      show_powered_by: false
                      default_theme: "dark"
                      members:
                        - email: "admin@example.com"
                          role: "admin"
                      workspaces:
                        - name: "Ops Workspace"
                          slug: "ops-workspace"
                          owner_email: "owner@example.com"
                          default_agent: "naas_abi AbiAgent"
                          # The right chat pane binds each section's office
                          # agent (Apps on /apps, ...). Home, Chat, and unlisted
                          # sections use default_agent (Abi when none is set).
                          # Full list: naas_abi/agents/feature/registry.py.
                          agents:
                            - "naas_abi AbiAgent"
                            - "naas_abi SlidesAgent"
                            - "naas_abi DocumentsAgent"
                            - "naas_abi SheetsAgent"
                            - "naas_abi AppsAgent"
                            - "naas_abi MarketplaceAgent"
                            - "naas_abi OntologyAgent"
                            - "naas_abi KnowledgeGraphAgent"
                            - "naas_abi FilesAgent"
                            - "naas_abi DatasetsAgent"
                            - "naas_abi SearchAgent"
                            - "naas_abi MapsAgent"
                            - "naas_abi CodeAgent"
                            - "naas_abi SettingsAgent"
                            - "naas_abi AgentCatalogAgent"
                            - "naas_abi SkillsAgent"
                          apps:
                            - example.module:dashboard
                          members:
                            - email: "admin@example.com"
                              role: "member"
        """

        datastore_path: str = "abi"
        workspace_id: str | None = None
        storage_name: str | None = None

        # Canonical model id used by AbiAgent. Must resolve against the
        # ModelRegistry once all modules have loaded; the engine's
        # validate_defaults pass will surface any mismatch.
        abi_agent_model: str = "claude-sonnet-5"

        # Optional provider pin. When multiple modules register the same
        # canonical id (e.g. ``claude-sonnet-4`` ships via both the anthropic
        # and bedrock modules), set this to disambiguate. Leave None to take
        # whichever provider registered first.
        abi_agent_provider: str | None = None

        # Optional slides-only override. Nexus Slides briefs use this instead
        # of ``abi_agent_model`` so general chat can stay on a cheaper default.
        # It is not a preference: a slides turn runs on this model whatever the
        # client selected, so a value here must be a reasoning-capable id that
        # some loaded module registers, and ``on_initialized`` fails the boot
        # if it does not resolve.
        #
        # Empty by default because ABI has no id it can ship here. Slides want
        # a reasoning model, every such id belongs to a marketplace or
        # downstream module, and naming one made ABI's own boot fail ABI's own
        # check on an install where that module is not enabled. Unset means
        # slides follow ``abi_agent_model``, which the engine already resolves.
        abi_slides_agent_model: str = ""
        abi_documents_agent_model: str = ""
        abi_sheets_agent_model: str = ""

        # Canonical model id used by OntologyEngineerAgent. Same registry
        # semantics as ``abi_agent_model``.
        ontology_engineer_model: str = "claude-sonnet-5"
        ontology_engineer_provider: str | None = None

        # When False, skip NexusPlatformPipeline on API boot and DROP the
        # leftover named graph so a reload does not keep stale catalog triples.
        run_nexus_platform_pipeline: bool = True

        # Deprecated: the OpenCode coding agent was removed (agent sessions replace
        # it). A configuration that still sets it starts, with a warning; it does
        # nothing (``_drop_removed_settings``).

        # Canonical nexus runtime settings (passed to app.core.config.Settings).
        nexus_config: NexusConfig = Field(default_factory=NexusConfig)

        @model_validator(mode="before")
        @classmethod
        def _drop_removed_settings(cls, data: Any) -> Any:
            """Settings of removed features, accepted, dropped and warned about once."""
            if not isinstance(data, dict):
                return data
            found = [key for key in REMOVED_MODULE_SETTINGS if key in data]
            if not found:
                return data
            data = {key: value for key, value in data.items() if key not in found}
            for key in found:
                if key not in _warned_removed_settings:
                    _warned_removed_settings.add(key)
                    logger.warning(
                        f"naas_abi configuration: {key} is deprecated: "
                        f"{REMOVED_MODULE_SETTINGS[key]} It does nothing and can be "
                        "removed from the configuration."
                    )
            return data

    def on_initialized(self):
        # Fail the boot, not the twentieth deck. Slides ignore the model the
        # client selected, so this one id is the only model a slides turn can
        # run on and a typo in it breaks every deck rather than one.
        #
        # Checked here rather than in ``on_load``: module load order is a
        # topological sort over declared dependencies, and nothing makes a
        # model-providing module a dependency of ``naas_abi``, so the module
        # that registers the slides model routinely loads after this one (on
        # the install that found this, index 25 against 9) and a correct id
        # would not be in the registry yet.
        # ``on_initialized`` runs once every module has loaded,
        # which is the point the engine already uses for ``validate_defaults``.
        # It runs before ``super()`` so a bad id is reported as itself instead
        # of as whatever the Nexus bootstrap fails on afterwards.
        if self._engine.services.model_registry_available():
            from naas_abi.agents.slides import validate_configured_slides_model

            validate_configured_slides_model(
                self._engine.services.model_registry,
                self.configuration.abi_slides_agent_model,
            )
            from naas_abi.agents.documents import validate_configured_documents_model

            validate_configured_documents_model(
                self._engine.services.model_registry,
                self.configuration.abi_documents_agent_model,
            )
            from naas_abi.agents.sheets import validate_configured_sheets_model

            validate_configured_sheets_model(
                self._engine.services.model_registry,
                self.configuration.abi_sheets_agent_model,
            )

        super().on_initialized()
        # Initialize Nexus settings and service registry

        from naas_abi.apps.nexus.apps.api.app.core import config as nexus_config

        nexus_config.settings = nexus_config.Settings(
            **nexus_settings_kwargs(self.configuration.nexus_config)
        )

        _initialize_nexus_service_registry()

        # The engine revokes its git tokens that nothing uses: Nexus names those of its
        # environments and of people, in whichever process serves the engine.
        from naas_abi.apps.nexus.apps.api.app.services.coding_environment.git_tokens import (
            NexusGitTokens,
        )

        self.engine.register_git_token_uses("nexus", NexusGitTokens())

        # Ontology -> Python codegen is deliberately not run at boot.
        #
        # `on_initialized` fires on every `Engine.load()`: every API start, every
        # uvicorn reload after a file is saved, every `abi chat`, every dagster
        # boot. `onto2py()` is expensive on all of them. It runs BFO static
        # validation and resolves `owl:imports`, which walks every project root
        # and rdflib-parses every `.ttl` beneath it — 439 files and ~7s on the
        # checkout this was measured on — then fetches any IRI it could not
        # resolve locally over HTTP, with a 10s timeout per import and no
        # caching. Behind a proxy or a slow resolver that turns a ~30s engine
        # load into minutes, and the reload child pays it again on every save.
        #
        # The generated modules are committed, so boot has nothing to
        # regenerate. Run the generator when a .ttl actually changes:
        #     python -m naas_abi_core.utils.onto2py <ttl_file>
        #
        # import glob
        # import os
        #
        # # Convert ontologies to Python classes.
        # from naas_abi_core import logger
        # from naas_abi_core.utils.onto2py import onto2py
        #
        # ontologies_dir = os.path.join(os.path.dirname(__file__), "ontologies")
        # ttl_files = glob.glob(
        #     os.path.join(ontologies_dir, "modules", "*.ttl"), recursive=True
        # )
        #
        # if not ttl_files:
        #     logger.warning(f"No TTL files found in {ontologies_dir}")
        #     return
        #
        # for ttl_file in ttl_files:
        #     try:
        #         logger.debug(f"Converting {ttl_file} to Python")
        #         onto2py(ttl_file)
        #     except Exception as e:
        #         logger.error(
        #             f"Failed to convert {ttl_file} to Python: {e}", exc_info=True
        #         )

    @job(
        "graph_read_model_rebuild",
        timeout=timedelta(hours=2),
        skip_if_running=True,
    )
    async def graph_read_model_rebuild(self, ctx: JobContext) -> dict[str, Any]:
        """Reconcile Nexus's graph read model with the triple store (#1737): the
        catalog of knowledge graphs and ontologies, their stats and the term index.
        On no schedule: a write through the triple store counts its graph itself
        (#2023); Platform Settings' Rebuild starts this. ``{"full": true}`` counts
        every graph again, not only those with no stats."""
        from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.jobs import (
            run_rebuild_job,
        )

        return await run_rebuild_job(
            ctx.payload if isinstance(ctx.payload, dict) else None
        )

    def on_load(self):
        super().on_load()
        # The nexus catalog's actions as process types (NexusActionTypes, #1863):
        # loaded into the schema graph beside the engine's own (#1865).
        # Its own event types (#1866), named by those actions' events.
        for path in (NEXUS_ACTION_TYPES_FILE, *NEXUS_EVENT_ONTOLOGY_FILES):
            if str(path) not in self.ontologies:
                self.ontologies.append(str(path))
        # from naas_abi_core.services.triple_store.TripleStorePorts import OntologyEvent
        # from rdflib import URIRef

        # self.engine.services.triple_store.subscribe(
        #     (URIRef("http://example.com/subject"), None, None),
        #     lambda triple: print(f"Triple received: {triple.decode('utf-8')}"),
        #     OntologyEvent.INSERT,
        # )

    def _apply_platform_pipeline(self) -> None:
        """The Nexus platform (graphs + agent metadata in the triple store)."""
        from naas_abi.scripts.apply_nexus_platform_pipeline import (
            apply_nexus_platform_pipeline,
        )

        apply_nexus_platform_pipeline(
            enabled=self.configuration.run_nexus_platform_pipeline,
            triple_store=self.engine.services.triple_store,
            object_storage=self.engine.services.object_storage,
        )

    def _resolve_secrets_key(self, *, may_generate: bool = True) -> None:
        """The workspace secrets' key: configured, else the stored one, else (when
        ``may_generate``) one generated and stored: a first start."""
        from naas_abi.apps.nexus.apps.api.app.core import config as nexus_config
        from naas_abi.apps.nexus.apps.api.app.core.secret_key import (
            read_secrets_key,
            resolve_secrets_key,
        )

        resolve = resolve_secrets_key if may_generate else read_secrets_key
        nexus_config.settings.secrets_encryption_key = resolve(
            nexus_config.settings.secrets_encryption_key, self.engine.services.secret
        )

    @staticmethod
    def _api_may_generate_secrets_key() -> bool:
        """Whether this API process may make the secrets key (#1797): only as the
        one process of ``all``. The API apart from the engine (``api``), with one
        worker or several, reads the key the engine process made, or refuses to
        start: workers starting together would each store a different key."""
        import os

        from naas_abi_core.engine.api_workers import current_api_workers
        from naas_abi_core.engine.process_mode import current_process_mode

        return (
            current_process_mode(os.environ) != "api"
            and current_api_workers(os.environ) == 1
        )

    def database_pools(self, workers: int) -> list[Any]:
        """Nexus's PostgreSQL pool, in each of the API's ``workers`` processes
        (#1797): the engine process opens none. None on SQLite."""
        from naas_abi.apps.nexus.apps.api.app.core.config import settings
        from naas_abi.apps.nexus.apps.api.app.core.database import nexus_pool_share

        share = nexus_pool_share(settings, workers=workers)
        return [] if share is None else [share]

    def on_engine_process(self) -> None:
        """The engine apart from the API (``ABI_PROCESS_MODE=engine``, #1796):
        the platform pipeline runs here, once, instead of in every API process;
        and a first start's secrets key is made here, before the API processes
        read it."""
        self._apply_platform_pipeline()
        self._resolve_secrets_key()

    def api(self, app: FastAPI) -> None:
        # Initialize Nexus platform (graphs + agent metadata in the triple
        # store). Deferred from on_initialized so non-API entry points
        # (Dagster run workers, CLI commands, tests) don't pay this cost. The
        # API apart from the engine (``api`` mode) leaves it to the engine
        # process (``on_engine_process``).
        import os

        from naas_abi_core.engine.process_mode import current_process_mode

        if current_process_mode(os.environ) != "api":
            self._apply_platform_pipeline()

        # Keep API and Nexus CORS aligned from a single source of truth.
        app.state.abi_cors_origins = self.engine.api_configuration.cors_origins

        # Expose ABI object storage to Nexus routes.
        app.state.object_storage = self.engine.services.object_storage
        app.state.secret_service = self.engine.services.secret
        # Expose ABI triple store to Nexus graph routes.
        app.state.triple_store = self.engine.services.triple_store
        # Expose the configured email adapter so the mail Nexus sends
        # (invitations) uses whichever transport the engine config picked (e.g.
        # `filesystem` in dev, `smtp` in prod) instead of always constructing an
        # SMTP client inline.
        app.state.email_service = self.engine.services.email
        # Expose ABI activity-log service so the Nexus middleware can
        # record one event per HTTP request.
        if self.engine.services.activity_log_available():
            app.state.activity_log_service = self.engine.services.activity_log

        # Only the API process resolves the key (and the engine process before
        # it, when apart: ``on_engine_process``): generating it here rather than
        # in ``on_initialized`` keeps Dagster and CLI engines from racing the
        # API to write a different one. The API apart only reads it (#1797).
        self._resolve_secrets_key(may_generate=self._api_may_generate_secrets_key())
        from naas_abi.apps.nexus.apps.api.app.core import config as nexus_config
        from naas_abi.apps.nexus.apps.api.app.core.secret_key import legacy_secret_keys

        # What the old signing key encrypted moves under the new key at start.
        app.state.legacy_secret_keys = legacy_secret_keys(
            nexus_config.settings.secret_key, self.engine.services.secret
        )

        from naas_abi.apps.nexus.apps.api.app.main import create_app

        create_app(app)
