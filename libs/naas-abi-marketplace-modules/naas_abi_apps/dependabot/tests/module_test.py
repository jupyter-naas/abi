"""Offline checks of the module: no broker, no engine."""

from __future__ import annotations

import asyncio

import pytest
from naas_abi_apps.common.testing import (
    bound_tool_names,
    fake_engine,
    module_secrets,
    no_core_import,
)
from naas_abi_apps.dependabot import MODULE_ID, ABIModule
from naas_abi_apps.dependabot.agents.DependabotAgent import NAME

WORKFLOW = "review_dependabot_pull_requests_workflow"


def started(engine, **configuration) -> ABIModule:
    module = ABIModule(engine, ABIModule.Configuration(**configuration))
    asyncio.run(module.on_initialized())
    return module


def test_the_module_declares_its_agent_and_scheduled_workflow() -> None:
    assert ABIModule.module_id == MODULE_ID == "applications.dependabot"
    assert [agent.name for agent in ABIModule.agents] == [NAME]
    workflows = ABIModule.get_workflow_classes()
    assert set(workflows) == {WORKFLOW}
    assert workflows[WORKFLOW].job.triggers


def test_the_agent_only_reads() -> None:
    engine = fake_engine(module_secrets(MODULE_ID, {"GITHUB_ACCESS_TOKEN": "t"}))
    module = started(engine, repositories="o/app", actions="comment, close")

    assert set(module._agent_handlers) == {NAME}
    assert {"dependabot_review", "dependabot_package_notes"} <= bound_tool_names(engine)
    settings = module.get_workflow_instance(WORKFLOW).configuration
    assert settings.repositories == ("o/app",)
    assert settings.actions == {"comment", "close"}


def test_without_a_token_the_module_starts_and_reviews_nothing() -> None:
    module = started(fake_engine(), repositories="o/app")
    flow = module.get_workflow_instance(WORKFLOW)

    output = asyncio.run(flow.run(flow_parameters(flow)))

    assert output["repositories"] == []


def flow_parameters(flow):
    from naas_abi_apps.dependabot.workflows import (
        ReviewDependabotPullRequestsWorkflow as module,
    )

    return module.ReviewDependabotPullRequestsWorkflowParameters()


def test_an_action_it_does_not_have_is_refused() -> None:
    with pytest.raises(ValueError, match="merge"):
        ABIModule.Configuration(actions="comment,merge")


def test_ignored_pull_requests_are_per_repository() -> None:
    settings = ABIModule.Configuration(ignored_pull_requests="o/app#1652, o/other#3")

    assert settings.ignored("O/App") == {1652}
    assert settings.ignored("o/none") == frozenset()


def test_the_module_never_imports_abi_core() -> None:
    assert (
        no_core_import(
            "naas_abi_apps.dependabot",
            "naas_abi_apps.dependabot.__main__",
            "naas_abi_apps.dependabot.scripts.regression",
        )
        is None
    )
