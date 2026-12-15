from typing import Literal

from naas_abi_core.engine.engine_configuration.EngineConfiguration_GenericLoader import (
    GenericLoader,
    config_model,
)
from naas_abi_core.engine.engine_configuration.utils.PydanticModelValidator import (
    pydantic_model_validator,
)
from naas_abi_core.engine.engine_configuration.utils.RetiredKeys import (
    warn_retired_key,
)
from naas_abi_core.engine.nats_credentials import rpc_client
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    ICodingEnvironmentAdapter,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
    CodingEnvironmentService,
)
from pydantic import BaseModel, ConfigDict, Field, model_validator


class CodingEnvironmentAdapterCoderConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    access_url: str  # e.g. https://coder.example.com
    wildcard_access_url: str  # e.g. "*.coder.example.com"
    admin_token: str  # "{{ secret.CODER_ADMIN_TOKEN }}"
    organization: str = "default"
    default_template_id: str | None = None
    default_token_lifetime_seconds: int = 3600  # converted to ns at the wire (§5)
    workspace_autostop_ms: int = 3_600_000  # idle autostop / cost control (§4a)
    timeout: int = 30


class CodingEnvironmentAdapterCodeServerConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str  # public embeddable code-server URL, e.g. https://code-server.example.com


class CodingEnvironmentAdapterInMemoryConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CodingEnvironmentAdapterLocalDirectoryConfiguration(BaseModel):
    """Workspaces on the engine host, as the engine's OS user: single-user
    development only, turned on explicitly with ``single_user_development``.
    Repositories are cloned from the local git root (``repos_root``, the
    ``local_git`` source control root) or from ``forge_url`` only."""

    model_config = ConfigDict(extra="forbid")

    workspaces_root: str
    single_user_development: bool = False
    repos_root: str | None = None
    forge_url: str | None = None
    sidecar_port_start: int = 18000
    sidecar_port_end: int = 18100


# The OpenCode harness's settings: agent sessions replaced it. Accepted and
# ignored, with one warning each.
RETIRED_LOCAL_DIRECTORY_KEYS = (
    "harness",
    "harness_port_start",
    "harness_port_end",
    "opencode_bin",
    "opencode_model",
    "opencode_startup_timeout",
)


class OpenShellTemplateConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    image: str  # <name>@sha256:<digest>: a reference without a digest is refused
    name: str = ""


class OpenShellEgressConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str
    port: int = 443
    binaries: list[str]  # absolute paths of the binaries that may reach the host
    protocol: Literal["rest", "tcp"] = "rest"
    access: Literal["read-only", "read-write", "full"] = "read-write"
    name: str = ""


class OpenShellBlockedConfiguration(BaseModel):
    """A block of the platform: a host pattern, as a ``blocked`` entry of a
    sandbox policy, and a port (none: every port)."""

    model_config = ConfigDict(extra="forbid")

    host: str
    port: int | None = None


class OpenShellForgeConfiguration(BaseModel):
    """A named forge of ``source_control`` (its ``forges:`` name) whose
    repositories sandboxes clone: its git root as a sandbox reaches it, and,
    for a forge that mints no repository token, the key of the secret that
    holds its bot token."""

    model_config = ConfigDict(extra="forbid")

    git_url: str
    token_secret: str | None = None


class CodingEnvironmentAdapterOpenShellConfiguration(BaseModel):
    """Sandboxes on an OpenShell gateway (see coding_environment/AGENTS.md).

    coding_environment_adapter:
      adapter: "openshell"
      config:
        gateway: "openshell-gateway:17670"
        # Secret keys, read from the secret service; never the PEM itself.
        ca_cert_secret: OPENSHELL_CA_CERT
        client_cert_secret: OPENSHELL_CLIENT_CERT
        client_key_secret: OPENSHELL_CLIENT_KEY
        templates:
          - id: agents
            image: "ghcr.io/jupyter-naas/abi/agent-sandbox@sha256:..."
        git_url: "https://forge.example.com"
        # The named forges of source_control (``forges:``) whose
        # repositories sandboxes clone (``github:acme/app``).
        forges:
          github:
            git_url: "https://github.com"
            # Only for a forge that mints no repository token: the key of
            # the secret that holds its bot token.
            token_secret: GITHUB_BOT_TOKEN
        egress:
          - host: pypi.org
            binaries: [/usr/bin/python3]
        # The platform's blocks: every sandbox, below every level. A block
        # wins over the egress list and every level's entries (never ABI's
        # own rules), and no level allows a host it blocks.
        blocked:
          - host: host.openshell.internal
    """

    model_config = ConfigDict(extra="forbid")

    gateway: str
    ca_cert_secret: str
    client_cert_secret: str
    client_key_secret: str
    templates: list[OpenShellTemplateConfiguration]
    egress: list[OpenShellEgressConfiguration] = Field(default_factory=list)
    blocked: list[OpenShellBlockedConfiguration] = Field(default_factory=list)
    git_url: str | None = None
    forges: dict[str, OpenShellForgeConfiguration] = Field(default_factory=dict)
    server_name: str | None = None
    ready_timeout_seconds: float = 120.0
    timeout_seconds: float = 30.0
    clone_timeout_seconds: float = 600.0


class CodingEnvironmentAdapterNATSConfiguration(BaseModel):
    """Coding environment adapter NATS RPC client configuration.

    Talks to a remote ``CodingEnvironmentPrimaryAdapterNATS`` over NATS
    request/reply -- see naas_abi_core/proto/coding_environment/v1/coding_environment.proto.

    coding_environment_adapter:
      adapter: "nats_rpc"
      config:
        nats_url: "nats://127.0.0.1:4222"
        service_key: "{{ secret.ABI_UPSTREAM_SERVICE_KEY }}"
    """

    model_config = ConfigDict(extra="forbid")

    nats_url: str = "nats://127.0.0.1:4222"
    # A key of the upstream engine (abi_sk_...), exchanged for its tokens.
    service_key: str = Field(repr=False)


class CodingEnvironmentAdapterConfiguration(GenericLoader):
    adapter: Literal[
        "coder",
        "code_server",
        "in_memory",
        "local_directory",
        "openshell",
        "nats_rpc",
        "custom",
    ]
    config: dict | None = None

    @model_validator(mode="after")
    def validate_adapter(self) -> "CodingEnvironmentAdapterConfiguration":
        if self.adapter != "custom":
            assert self.config is not None, (
                "config is required if adapter is not custom"
            )

        if self.adapter == "coder":
            pydantic_model_validator(
                CodingEnvironmentAdapterCoderConfiguration,
                self.config,
                "Invalid configuration for services.coding_environment."
                "coding_environment_adapter 'coder' adapter",
            )
        elif self.adapter == "code_server":
            pydantic_model_validator(
                CodingEnvironmentAdapterCodeServerConfiguration,
                self.config,
                "Invalid configuration for services.coding_environment."
                "coding_environment_adapter 'code_server' adapter",
            )
        elif self.adapter == "in_memory":
            pydantic_model_validator(
                CodingEnvironmentAdapterInMemoryConfiguration,
                self.config or {},
                "Invalid configuration for services.coding_environment."
                "coding_environment_adapter 'in_memory' adapter",
            )
        elif self.adapter == "local_directory":
            config = dict(self.config or {})
            for key in RETIRED_LOCAL_DIRECTORY_KEYS:
                if key in config:
                    del config[key]
                    warn_retired_key(
                        "services.coding_environment.coding_environment_adapter"
                        f".config.{key}"
                    )
            self.config = config
            pydantic_model_validator(
                CodingEnvironmentAdapterLocalDirectoryConfiguration,
                self.config,
                "Invalid configuration for services.coding_environment."
                "coding_environment_adapter 'local_directory' adapter",
            )
            if (self.config or {}).get("single_user_development") is not True:
                from naas_abi_core.services.coding_environment.adapters.secondary.LocalDirectoryAdapter import (
                    SINGLE_USER_ONLY,
                )

                raise ValueError(SINGLE_USER_ONLY)
        elif self.adapter == "openshell":
            pydantic_model_validator(
                CodingEnvironmentAdapterOpenShellConfiguration,
                self.config,
                "Invalid configuration for services.coding_environment."
                "coding_environment_adapter 'openshell' adapter",
            )
            from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
                image_reference_ok,
            )
            from naas_abi_core.services.secret.SecretPorts import SECRET_KEY_PATTERN

            loaded = config_model(
                CodingEnvironmentAdapterOpenShellConfiguration, self.config
            )
            for template in loaded.templates:
                if not image_reference_ok(template.image):
                    raise ValueError(
                        f"openshell template {template.id}: the image must be "
                        "pinned by digest (<name>@sha256:<digest>)"
                    )
            for key in (
                loaded.ca_cert_secret,
                loaded.client_cert_secret,
                loaded.client_key_secret,
            ):
                if not SECRET_KEY_PATTERN.fullmatch(key):
                    raise ValueError(
                        "openshell: the TLS material is named by secret keys, "
                        "never given in the configuration"
                    )
            for name, forge in loaded.forges.items():
                if forge.token_secret is not None and not SECRET_KEY_PATTERN.fullmatch(
                    forge.token_secret
                ):
                    raise ValueError(
                        f"openshell forges.{name}: token_secret is a secret's key, "
                        "never its value"
                    )
        elif self.adapter == "nats_rpc":
            pydantic_model_validator(
                CodingEnvironmentAdapterNATSConfiguration,
                self.config,
                "Invalid configuration for services.coding_environment."
                "coding_environment_adapter 'nats_rpc' adapter",
            )

        return self

    def load(self) -> ICodingEnvironmentAdapter:
        if self.adapter == "coder":
            assert self.config is not None, "config is required for coder adapter"
            from naas_abi_core.services.coding_environment.adapters.secondary.CoderAdapter import (
                CoderAdapter,
            )

            return CoderAdapter(**self.config)
        elif self.adapter == "code_server":
            assert self.config is not None, "config is required for code_server adapter"
            from naas_abi_core.services.coding_environment.adapters.secondary.CodeServerComposeAdapter import (
                CodeServerComposeAdapter,
            )

            return CodeServerComposeAdapter(**self.config)
        elif self.adapter == "in_memory":
            from naas_abi_core.services.coding_environment.adapters.secondary.InMemoryAdapter import (
                InMemoryAdapter,
            )

            return InMemoryAdapter(**(self.config or {}))
        elif self.adapter == "local_directory":
            assert self.config is not None, (
                "config is required for local_directory adapter"
            )
            from naas_abi_core.services.coding_environment.adapters.secondary.LocalDirectoryAdapter import (
                LocalDirectoryAdapter,
            )

            return LocalDirectoryAdapter(**self.config)
        elif self.adapter == "openshell":
            from naas_abi_core.services.coding_environment.adapters.secondary.OpenShellAdapter import (
                OpenShellAdapter,
            )

            loaded = config_model(
                CodingEnvironmentAdapterOpenShellConfiguration, self.config
            )
            return OpenShellAdapter(**loaded.model_dump())
        elif self.adapter == "nats_rpc":
            assert self.config is not None, "config is required for nats_rpc adapter"
            from naas_abi_core.services.coding_environment.adapters.secondary.CodingEnvironmentSecondaryAdapterNATSClient import (
                CodingEnvironmentSecondaryAdapterNATSClient,
            )

            return rpc_client(
                CodingEnvironmentSecondaryAdapterNATSClient, **self.config
            )
        elif self.adapter == "custom":
            return super().load()
        else:
            raise ValueError(f"Unknown adapter: {self.adapter}")

    def local_storage(self) -> str | None:
        """Where the workspaces live (single-serving-engine ADR)."""
        if self.adapter == "in_memory":
            return "this process"
        if self.adapter == "local_directory":
            root = config_model(
                CodingEnvironmentAdapterLocalDirectoryConfiguration, self.config
            ).workspaces_root
            return f"workspaces under {root}"
        if self.adapter == "custom":
            return self.custom_local_storage()
        return None  # coder, code_server, openshell (the gateway's); nats_rpc is another engine's


class CodingEnvironmentServiceConfiguration(BaseModel):
    coding_environment_adapter: CodingEnvironmentAdapterConfiguration

    def load(self) -> CodingEnvironmentService:
        return CodingEnvironmentService(adapter=self.coding_environment_adapter.load())
