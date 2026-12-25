"""GitHub: a remote ABI module (REST and GraphQL APIs).

Runs in its own process (``python -m naas_abi_apps.github``) and reaches the
engine only through NATS. Replaces the in-engine
``naas_abi_marketplace.applications.github`` (still imported in-process by the
in-engine ``support`` module, see jupyter-naas/abi#1423). The token is the
``GITHUB_ACCESS_TOKEN`` engine secret, read at start. ``ontologies/`` goes to
the engine's schema graph.

Everyone who may use the agent acts with that one token, so the agent reads,
and writes only through the tools ``GITHUB_AGENT_WRITE_TOOLS`` names, within
``GITHUB_REPOSITORIES`` when set.

The ``collect_github`` job (``collection/``, daily at 05:00 UTC by default)
collects the issues, pull requests and project board items of the repositories
and boards ``collection`` lists into the module's own dataset namespace
(``issues_v1``, ``pull_requests_v1``, ``project_items_v1``,
``sync_state_v1``), and each item's full content to object storage under
``applications.github/<owner>/<repo>/``. Without a token only that job fails;
the agent starts as before. See README.md.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from naas_abi_apps.common.agents import read_secrets, secret_key
from naas_abi_apps.common.runtime import serve_until_stopped
from naas_abi_apps.github.agents.GitHubAgent import DESCRIPTION, NAME, create_agent
from naas_abi_apps.github.collection import COLLECT_JOB
from naas_abi_apps.github.collection.config import (
    GitHubCollectionConfiguration,
    collection_configuration,
)
from naas_abi_sdk import (
    AgentDescriptor,
    BaseModule,
    ModuleConfiguration,
    ModuleDependencies,
)
from naas_abi_sdk.permissions import default_manifest

MODULE_ID = "applications.github"
AGENT_INVOKE = ("agent.invoke.v1",)

logger = logging.getLogger(__name__)


@dataclass
class GitHubConfiguration(ModuleConfiguration):
    # Name of the engine secret holding the personal access token.
    access_token_secret: str = "GITHUB_ACCESS_TOKEN"
    # Canonical id of a chat model the engine registers; empty: its default.
    chat_model: str = ""
    # Everyone who may use the GitHub agent acts with this module's token. The
    # agent carries the read tools (READ_TOOLS) and, besides, only the write
    # tools named here (comma-separated, e.g. "github_create_issue").
    agent_write_tools: str = ""
    # When set, the agent reaches only these repositories (comma-separated
    # "owner/repo").
    repositories: str = ""
    # The daily collection (collect_github): repositories, project boards,
    # schedule. GITHUB_COLLECTION takes it as JSON.
    collection: GitHubCollectionConfiguration = field(
        default_factory=GitHubCollectionConfiguration
    )

    def __post_init__(self) -> None:
        # From a GITHUB_COLLECTION variable or a YAML file: text or a mapping.
        self.collection = collection_configuration(self.collection)

    def write_tools(self) -> set[str]:
        return {
            name.strip() for name in self.agent_write_tools.split(",") if name.strip()
        }

    def repository_list(self) -> list[str] | None:
        names = [name.strip() for name in self.repositories.split(",") if name.strip()]
        return names or None


DEPENDENCIES = ModuleDependencies(
    services=(
        "model_registry",
        "document",
        "secret",
        "triple_store",
        # The collection: its tables, and each item's full content.
        "dataset",
        "object_storage",
    )
)


class ABIModule(BaseModule[GitHubConfiguration]):
    Configuration = GitHubConfiguration
    module_id = MODULE_ID
    package_version = "0.1.0"
    dependencies = DEPENDENCIES
    # collect_github is declared in on_load (its schedule comes from the
    # configuration), which the default manifest cannot see: name it here, or
    # the broker refuses the module the job's consumer (discovery:ListJobs).
    permissions = default_manifest(DEPENDENCIES, jobs=(COLLECT_JOB,))
    agents = (AgentDescriptor(NAME, DESCRIPTION, capabilities=AGENT_INVOKE),)
    # The httpx transport of the collection's requests (tests: an
    # httpx.MockTransport); None: the network.
    http_transport: Any = None

    def on_load(self) -> None:
        # Its schedule comes from the configuration: declared before the
        # module's jobs go to its job host.
        from naas_abi_apps.github.collection import declare_collection_job

        declare_collection_job(self)

    async def on_initialized(self) -> None:
        name = self.configuration.access_token_secret
        token = (await read_secrets(self.engine, {"token": name}, module_id=MODULE_ID))[
            "token"
        ]
        if not token:
            logger.warning(
                "%s: secret %s not set; no GitHub tools",
                MODULE_ID,
                secret_key(MODULE_ID, name),
            )
        agent = await create_agent(
            self.engine,
            MODULE_ID,
            access_token=token,
            chat_model=self.configuration.chat_model,
            write_tools=self.configuration.write_tools(),
            repositories=self.configuration.repository_list(),
        )
        self.expose_agent(NAME, agent.as_handler())

    async def run(self) -> None:
        await serve_until_stopped(self)
