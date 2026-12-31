from typing import Any, Literal, TypeVar

from naas_abi_core.engine.engine_configuration.EngineConfiguration_GenericLoader import (
    GenericLoader,
    config_model,
)
from naas_abi_core.engine.engine_configuration.utils.PydanticModelValidator import (
    pydantic_model_validator,
)
from naas_abi_core.engine.nats_credentials import rpc_client
from naas_abi_core.services.source_control.forge_access_host import (
    ForgeAccessSettings,
)
from naas_abi_core.services.source_control.names import forge_ok
from naas_abi_core.services.source_control.SourceControlPorts import (
    ISourceControlAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)


class ForgeAccessConfiguration(BaseModel):
    """The forge follows IAM when a right ends (``source_control/forge_access.py``).

    source_control:
      forge_access:
        mode: "enforce"             # "report" only logs what it would do; "off"
        sweep_seconds: 300          # each repository of the default forge
        token_sweep_seconds: 900    # the git tokens that ABI minted
        token_grace_seconds: 900    # how long a token stays after it is unused
    """

    model_config = ConfigDict(extra="forbid")

    mode: Literal["enforce", "report", "off"] = "enforce"
    sweep_seconds: float = Field(default=300.0, ge=1)
    token_sweep_seconds: float = Field(default=900.0, ge=1)
    # A sandbox that starts holds its token before anything lists it.
    token_grace_seconds: float = Field(default=900.0, ge=60)
    first_sweep_seconds: float = Field(default=60.0, ge=0)

    def settings(self) -> ForgeAccessSettings:
        return ForgeAccessSettings(**self.model_dump())


class SourceControlAdapterForgejoConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str  # e.g. https://forge.example.com
    admin_token: str  # "{{ secret.FORGEJO_ADMIN_TOKEN }}"
    organization: str = ""
    timeout: int = 30


class SourceControlAdapterGitHubConfiguration(BaseModel):
    """GitHub (github.com, or GitHub Enterprise Server) as one bot.

    source_control_adapter:
      adapter: "github"
      config:
        api_url: "https://api.github.com"  # GHES: https://<host>/api/v3
        auth: "app"                         # or "token"
        app_id: "{{ secret.GITHUB_APP_ID }}"
        private_key: "{{ secret.GITHUB_APP_PRIVATE_KEY }}"
        installation_id: ""   # else found from the repository or organization
        token: ""             # auth "token" only: "{{ secret.GITHUB_TOKEN }}"
        organization: ""      # where repositories are made; list_repos' scope
        timeout: 30

    ``auth: app`` needs ``app_id`` and ``private_key``; ``auth: token`` needs
    ``token``. Neither secret shows in a repr or in an error.
    """

    # An error never echoes the input: it holds the key or the token. The
    # checks below are on fields, not on the model, because an error of the
    # model would carry the whole config into the engine's error text; a
    # field's error carries only that field, which is empty when it fails.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    api_url: str = "https://api.github.com"
    auth: Literal["app", "token"] = "app"
    app_id: str = Field("", validate_default=True)
    private_key: str = Field("", repr=False, validate_default=True)
    token: str = Field("", repr=False, validate_default=True)
    installation_id: str = ""
    organization: str = ""
    timeout: int = 30

    @field_validator("api_url", mode="after")
    @classmethod
    def _api_url_is_https(cls, value: str) -> str:
        from naas_abi_core.services.source_control.adapters.secondary.GitHubAdapter import (
            api_url_problem,
        )

        problem = api_url_problem(value)
        if problem:
            raise ValueError(problem)
        return value

    @field_validator("app_id", "installation_id", mode="before")
    @classmethod
    def _id_as_text(cls, value: object) -> object:
        return str(value) if isinstance(value, int) else value

    @field_validator("app_id", "private_key", mode="after")
    @classmethod
    def _app_needs_its_id_and_key(cls, value: str, info: ValidationInfo) -> str:
        if info.data.get("auth") == "app" and not value.strip():
            raise ValueError(f"auth 'app' needs {info.field_name}")
        return value

    @field_validator("token", mode="after")
    @classmethod
    def _token_needs_a_token(cls, value: str, info: ValidationInfo) -> str:
        if info.data.get("auth") == "token" and not value.strip():
            raise ValueError("auth 'token' needs token")
        return value


class SourceControlAdapterGitLabConfiguration(BaseModel):
    """GitLab (gitlab.com or self-managed) over its REST API (v4), as one bot.

    source_control_adapter:
      adapter: "gitlab"
      config:
        api_url: "https://gitlab.com/api/v4"   # self-managed: https://<host>/api/v4
        token: "{{ secret.GITLAB_TOKEN }}"     # scope api: a bot user's personal
                                               # token, or a group access token
        group: ""        # set: ensure_repo and create_repo make projects there only;
                         # scope of list_repos
        repo_tokens: false   # true only where project access tokens exist
                             # (Premium, Ultimate, self-managed)
        timeout: 30
    """

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    api_url: str = "https://gitlab.com/api/v4"
    token: str = Field(min_length=1, repr=False)
    group: str = ""
    repo_tokens: bool = False
    timeout: int = Field(default=30, gt=0)

    @field_validator("api_url")
    @classmethod
    def _api_url(cls, value: str) -> str:
        from naas_abi_core.services.source_control.adapters.secondary.GitLabAdapter import (
            api_url_problem,
        )

        problem = api_url_problem(value)
        if problem:
            raise ValueError(problem)
        return value.strip()

    @field_validator("token")
    @classmethod
    def _token(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class SourceControlConfigurationError(Exception):
    """A source_control adapter configuration that cannot load. Not a
    ValueError on purpose: pydantic would wrap one, and its error text would
    then show the configuration given, a token included."""


_Model = TypeVar("_Model", bound=BaseModel)


# Where an adapter configuration sits under services.source_control, for its
# errors: the default forge's, or ``forges.<name>`` (the validation context's
# "place").
_DEFAULT_PLACE = "source_control_adapter"


def _adapter_configuration(
    adapter: str,
    model: type[_Model],
    config: dict | None,
    place: str = _DEFAULT_PLACE,
) -> _Model:
    try:
        return model.model_validate(config or {})
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in error['loc']) or 'config'}: {error['msg']}"
            for error in exc.errors(include_input=False, include_url=False)
        )
        raise SourceControlConfigurationError(
            "Invalid configuration for services.source_control."
            f"{place} '{adapter}' adapter: {problems}"
        ) from None


def _github_configuration(
    config: dict | None, place: str = _DEFAULT_PLACE
) -> SourceControlAdapterGitHubConfiguration:
    return _adapter_configuration(
        "github", SourceControlAdapterGitHubConfiguration, config, place
    )


def _gitlab_configuration(
    config: dict | None, place: str = _DEFAULT_PLACE
) -> SourceControlAdapterGitLabConfiguration:
    return _adapter_configuration(
        "gitlab", SourceControlAdapterGitLabConfiguration, config, place
    )


class SourceControlAdapterInMemoryConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceControlAdapterLocalGitConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repos_root: str


class SourceControlAdapterNATSConfiguration(BaseModel):
    """Source control adapter NATS RPC client configuration.

    Talks to a remote ``SourceControlPrimaryAdapterNATS`` over NATS
    request/reply -- see naas_abi_core/proto/source_control/v1/source_control.proto.

    source_control_adapter:
      adapter: "nats_rpc"
      config:
        nats_url: "nats://127.0.0.1:4222"
        service_key: "{{ secret.ABI_UPSTREAM_SERVICE_KEY }}"
    """

    model_config = ConfigDict(extra="forbid")

    nats_url: str = "nats://127.0.0.1:4222"
    # A key of the upstream engine (abi_sk_...), exchanged for its tokens.
    service_key: str = Field(repr=False)


class SourceControlAdapterConfiguration(GenericLoader):
    adapter: Literal[
        "forgejo", "github", "gitlab", "in_memory", "local_git", "nats_rpc", "custom"
    ]
    # Never in a repr: it holds the adapter's token.
    config: dict | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def validate_adapter(
        self, info: ValidationInfo
    ) -> "SourceControlAdapterConfiguration":
        if self.adapter != "custom":
            assert self.config is not None, (
                "config is required if adapter is not custom"
            )
        place = (info.context or {}).get("place", _DEFAULT_PLACE)
        message = (
            f"Invalid configuration for services.source_control.{place} "
            f"'{self.adapter}' adapter"
        )

        if self.adapter == "forgejo":
            pydantic_model_validator(
                SourceControlAdapterForgejoConfiguration, self.config, message
            )
        elif self.adapter == "github":
            _github_configuration(self.config, place)
        elif self.adapter == "gitlab":
            _gitlab_configuration(self.config, place)
        elif self.adapter == "in_memory":
            pydantic_model_validator(
                SourceControlAdapterInMemoryConfiguration, self.config or {}, message
            )
        elif self.adapter == "local_git":
            pydantic_model_validator(
                SourceControlAdapterLocalGitConfiguration, self.config, message
            )
        elif self.adapter == "nats_rpc":
            pydantic_model_validator(
                SourceControlAdapterNATSConfiguration, self.config, message
            )

        return self

    def load(self) -> ISourceControlAdapter:
        if self.adapter == "forgejo":
            assert self.config is not None, "config is required for forgejo adapter"
            from naas_abi_core.services.source_control.adapters.secondary.ForgejoAdapter import (
                ForgejoAdapter,
            )

            return ForgejoAdapter(**self.config)
        elif self.adapter == "github":
            from naas_abi_core.services.source_control.adapters.secondary.GitHubAdapter import (
                GitHubAdapter,
            )

            return GitHubAdapter(**_github_configuration(self.config).model_dump())
        elif self.adapter == "gitlab":
            from naas_abi_core.services.source_control.adapters.secondary.GitLabAdapter import (
                GitLabAdapter,
            )

            return GitLabAdapter(**_gitlab_configuration(self.config).model_dump())
        elif self.adapter == "in_memory":
            from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
                InMemoryAdapter,
            )

            return InMemoryAdapter(**(self.config or {}))
        elif self.adapter == "local_git":
            assert self.config is not None, "config is required for local_git adapter"
            from naas_abi_core.services.source_control.adapters.secondary.LocalGitAdapter import (
                LocalGitAdapter,
            )

            return LocalGitAdapter(**self.config)
        elif self.adapter == "nats_rpc":
            assert self.config is not None, "config is required for nats_rpc adapter"
            from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient import (
                SourceControlSecondaryAdapterNATSClient,
            )

            return rpc_client(SourceControlSecondaryAdapterNATSClient, **self.config)
        elif self.adapter == "custom":
            return super().load()
        else:
            raise ValueError(f"Unknown adapter: {self.adapter}")

    def local_storage(self) -> str | None:
        """Where the repositories live (single-serving-engine ADR)."""
        if self.adapter == "in_memory":
            return "this process"
        if self.adapter == "local_git":
            root = config_model(
                SourceControlAdapterLocalGitConfiguration, self.config
            ).repos_root
            return f"repositories under {root}"
        if self.adapter == "custom":
            return self.custom_local_storage()
        return None  # forgejo, github, gitlab; nats_rpc is another engine's


class SourceControlServiceConfiguration(BaseModel):
    """The source control service: its default forge, and named forges.

    services:
      source_control:
        source_control_adapter: {adapter: forgejo, config: {...}}  # the default forge
        forges:                                                    # optional
          github: {adapter: github, config: {...}}
          gitlab: {adapter: gitlab, config: {...}}

    A repository id names its forge: ``github:acme/app`` is on the forge
    ``github``, a bare ``acme/app`` on the default forge, which has no name. A
    forge's name has 1 to 32 lowercase letters, digits and ``-``, and starts
    with a letter. Each forge has the shape of ``source_control_adapter``.

    An engine whose default adapter is ``nats_rpc`` calls another engine's
    service, which routes the ids: it has no ``forges:``. A named forge is not
    ``nats_rpc`` either.
    """

    source_control_adapter: SourceControlAdapterConfiguration
    forges: dict[str, SourceControlAdapterConfiguration] = Field(default_factory=dict)
    forge_access: ForgeAccessConfiguration = Field(
        default_factory=lambda: ForgeAccessConfiguration()
    )

    @model_validator(mode="before")
    @classmethod
    def _load_forges(cls, data: Any) -> Any:
        """Each named forge, checked with its place in its errors
        (``forges.<name>``)."""
        if not isinstance(data, dict) or "forges" not in data:
            return data
        forges = data["forges"]
        if forges is None:
            return {**data, "forges": {}}
        if not isinstance(forges, dict):
            raise SourceControlConfigurationError(
                "services.source_control.forges is a map of forge names to "
                "adapters ({adapter: ..., config: ...})"
            )
        loaded: dict[str, SourceControlAdapterConfiguration] = {}
        for name, entry in forges.items():
            if not forge_ok(name):
                raise SourceControlConfigurationError(
                    f"Invalid forge name {name!r} in services.source_control."
                    "forges: 1 to 32 lowercase letters, digits and '-', "
                    "starting with a letter"
                )
            loaded[name] = (
                entry
                if isinstance(entry, SourceControlAdapterConfiguration)
                else SourceControlAdapterConfiguration.model_validate(
                    entry, context={"place": f"forges.{name}"}
                )
            )
        return {**data, "forges": loaded}

    @model_validator(mode="after")
    def _a_facade_has_no_forges(self) -> "SourceControlServiceConfiguration":
        if self.forges and self.source_control_adapter.adapter == "nats_rpc":
            raise SourceControlConfigurationError(
                "services.source_control.forges must be empty when "
                "source_control_adapter is 'nats_rpc': the engine it calls "
                "has the forges and routes the repository ids"
            )
        for name, entry in self.forges.items():
            if entry.adapter == "nats_rpc":
                raise SourceControlConfigurationError(
                    f"services.source_control.forges.{name} cannot be "
                    "'nats_rpc': a named forge is an adapter of this engine"
                )
        return self

    def load(self) -> SourceControlService:
        return SourceControlService(
            adapter=self.source_control_adapter.load(),
            forges={name: entry.load() for name, entry in self.forges.items()},
        )

    def local_storage(self) -> str | None:
        """Where each forge's repositories live on this host, if any
        (single-serving-engine ADR): the default forge's, then each named
        forge's, by its name."""
        reasons = []
        default = self.source_control_adapter.local_storage()
        if default:
            reasons.append(default)
        for name, entry in self.forges.items():
            reason = entry.local_storage()
            if reason:
                reasons.append(f"forge {name}: {reason}")
        return "; ".join(reasons) or None
