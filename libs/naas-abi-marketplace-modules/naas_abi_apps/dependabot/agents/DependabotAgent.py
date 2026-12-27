"""Dependabot agent: explains the reviews and what earlier ones learned."""

from __future__ import annotations

from typing import Any

from langchain_core.tools import StructuredTool
from naas_abi_apps.common.agents import build_agent, tools_prompt
from naas_abi_apps.dependabot.workflows.ReviewDependabotPullRequestsWorkflow import (
    ReviewDependabotPullRequestsWorkflow,
    ReviewDependabotPullRequestsWorkflowParameters,
)
from naas_abi_apps.dependabot.workflows.utils.notes import load_notes
from naas_abi_sdk.agents import Agent
from pydantic import BaseModel, Field

NAME = "Dependabot"
DESCRIPTION = "Reviews the Dependabot pull requests: what can merge, what waits, why."
SYSTEM_PROMPT = """<role>
You review the dependency updates Dependabot opens on our repositories.
</role>

<objective>
Say which pull requests can merge, in which order, and what blocks the others.
</objective>

<tools>
[TOOLS]
</tools>

<verdicts>
- MERGE: minor and patch bumps, no conflict, every check passed.
- REVIEW: a major bump nobody has read yet, or a point to verify first.
- FIX: a check failed. REBASE: conflicts. WAIT: checks still running.
- HOLD: useful, but our code must be migrated with it. CLOSE: brings nothing.
</verdicts>

<operating_guidelines>
- Call dependabot_review before you speak of the state of a pull request.
- Answer with the pull requests to merge first, security fixes ahead of the rest.
- Pull requests that share files are merged one at a time: Dependabot rebases the others.
- A green CI does not prove a major bump is safe: name its breaking changes and
  where our code meets them, or say that nobody has checked.
- For a regression test, give the command: python -m naas_abi_apps.dependabot.scripts.regression --pull <number>
</operating_guidelines>

<constraints>
- You cannot comment, close or merge. Never say that you did.
- Quote only what the tools return.
</constraints>
"""


class PackageArguments(BaseModel):
    package: str = Field(..., description="Package name, e.g. tailwind-merge")


def create_tools(workflow: ReviewDependabotPullRequestsWorkflow) -> list[Any]:
    async def review() -> Any:
        return await workflow.run(
            ReviewDependabotPullRequestsWorkflowParameters(dry_run=True)
        )

    async def notes(package: str) -> list[dict[str, Any]]:
        return [
            {"decision": n.decision, "major": n.major, "reason": n.reason}
            for n in load_notes()
            if n.package == package
        ]

    return [
        StructuredTool.from_function(
            coroutine=review,
            name="dependabot_review",
            description="Review the open Dependabot pull requests now; writes nothing on GitHub.",
        ),
        StructuredTool.from_function(
            coroutine=notes,
            name="dependabot_package_notes",
            description="What earlier reviews learned about a package.",
            args_schema=PackageArguments,
        ),
    ]


async def create_agent(
    engine: Any,
    module_id: str,
    *,
    workflow: ReviewDependabotPullRequestsWorkflow,
    chat_model: str = "",
) -> Agent:
    tools = create_tools(workflow)
    return await build_agent(
        engine,
        module_id,
        name=NAME,
        description=DESCRIPTION,
        system_prompt=tools_prompt(SYSTEM_PROMPT, tools),
        tools=tools,
        chat_model=chat_model,
    )
