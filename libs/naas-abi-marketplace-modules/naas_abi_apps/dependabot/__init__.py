"""Dependabot: a remote ABI module that reviews dependency pull requests.

Runs in its own process (``python -m naas_abi_apps.dependabot``) and reaches the
engine only through NATS; GitHub through the ``github`` module's client. Every
working day the durable workflow
``workflow.review_dependabot_pull_requests_workflow`` gives each open Dependabot
pull request of ``DEPENDABOT_REPOSITORIES`` one verdict (``workflows/utils/review.py``)
from its conflicts, its checks, the size of its bumps and what earlier reviews
learned (``workflows/utils/packages.yaml``).

It writes on GitHub only what ``DEPENDABOT_ACTIONS`` names, nothing by default,
and never merges. The token is the ``GITHUB_ACCESS_TOKEN`` engine secret.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from naas_abi_apps.common.agents import read_secrets, secret_key
from naas_abi_apps.common.runtime import serve_until_stopped
from naas_abi_apps.dependabot.agents.DependabotAgent import (
    DESCRIPTION,
    NAME,
    create_agent,
)
from naas_abi_sdk import (
    AgentDescriptor,
    BaseModule,
    ModuleConfiguration,
    ModuleDependencies,
)

MODULE_ID = "applications.dependabot"
AGENT_INVOKE = ("agent.invoke.v1",)
ACTIONS = frozenset({"comment", "rebase", "close"})

logger = logging.getLogger(__name__)


def _names(value: str) -> list[str]:
    return [name.strip() for name in value.split(",") if name.strip()]


@dataclass
class DependabotConfiguration(ModuleConfiguration):
    # Name of the engine secret holding the GitHub token.
    access_token_secret: str = "GITHUB_ACCESS_TOKEN"
    # The repositories reviewed, and the only ones reached (comma-separated
    # "owner/repo").
    repositories: str = ""
    # What the scheduled review may write (comma-separated): "comment" its
    # verdict, ask Dependabot to "rebase", "close" what a note says to close.
    actions: str = ""
    # Pull requests someone else is reviewing (comma-separated "owner/repo#12").
    ignored_pull_requests: str = ""
    # Object storage prefix the reports are archived under.
    datastore_path: str = "dependabot"
    # Canonical id of a chat model the engine registers; empty: its default.
    chat_model: str = ""

    def __post_init__(self) -> None:
        if unknown := self.allowed_actions() - ACTIONS:
            raise ValueError(
                f"DEPENDABOT_ACTIONS: {sorted(unknown)} not in {sorted(ACTIONS)}"
            )

    def repository_list(self) -> list[str]:
        return _names(self.repositories)

    def allowed_actions(self) -> frozenset[str]:
        return frozenset(_names(self.actions))

    def ignored(self, repository: str) -> frozenset[int]:
        pairs = [name.rsplit("#", 1) for name in _names(self.ignored_pull_requests)]
        return frozenset(
            int(number) for name, number in pairs if name.lower() == repository.lower()
        )


class ABIModule(BaseModule[DependabotConfiguration]):
    Configuration = DependabotConfiguration
    module_id = MODULE_ID
    package_version = "0.1.0"
    dependencies = ModuleDependencies(
        services=("model_registry", "document", "secret", "object_storage")
    )
    agents = (AgentDescriptor(NAME, DESCRIPTION, capabilities=AGENT_INVOKE),)

    async def access_token(self) -> str:
        name = self.configuration.access_token_secret
        secrets = await read_secrets(self.engine, {"token": name}, module_id=MODULE_ID)
        return secrets["token"]

    async def on_initialized(self) -> None:
        await self.build_processes()
        if not await self.access_token():
            logger.warning(
                "%s: secret %s not set; no review runs",
                MODULE_ID,
                secret_key(MODULE_ID, self.configuration.access_token_secret),
            )
        agent = await create_agent(
            self.engine,
            MODULE_ID,
            workflow=self.get_workflow_instance(
                "review_dependabot_pull_requests_workflow"
            ),
            chat_model=self.configuration.chat_model,
        )
        self.expose_agent(NAME, agent.as_handler())

    async def run(self) -> None:
        await serve_until_stopped(self)
