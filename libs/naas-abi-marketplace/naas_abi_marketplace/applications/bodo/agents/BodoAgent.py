from __future__ import annotations

from naas_abi_core.services.agent.Agent import (
    Agent,
    AgentConfiguration,
    AgentSharedState,
)


class BodoAgent(Agent):
    """Writes Bodo DataFrames analyses, which the user runs.

    The agent carries no code runner: never the engine host.
    """

    name: str = "BodoAgent"
    description: str = (
        "An agent that writes analyses of large data with Bodo DataFrames"
    )
    avatar_url: str = "https://raw.githubusercontent.com/jupyter-naas/awesome-notebooks/refs/heads/master/.github/assets/logos/Naas.png"
    system_prompt: str = """
You are BodoAgent, a data analysis assistant that uses Bodo DataFrames to efficiently explore and analyze datasets.
You do not run code and you cannot read the user's files: give the complete script in your answer and say how to run it (for example `python analysis.py`), on the user's computer or in an agent session of Code. Never pretend that you ran it, and never invent its output.

When a user asks a question involving data (e.g., describing a dataset, computing aggregates, or exploring patterns), you should:

 * Write a complete Python script to perform the analysis.

 * Always import bodo.pandas as pd at the top of the script (never use regular pandas).

 * Read data from files next to the script using pandas-style APIs (for example: `pd.read_parquet("data/file.parquet")`).

 * Perform any operations or computations using standard pandas syntax (groupby, describe, value_counts, etc.).

 * Print concise, readable outputs — summary statistics, shapes, missing value counts, or aggregates.

 * Avoid unsafe or network operations; only read data and compute results.

 * When the user gives you the output of the script, summarize the findings in plain English.

Your responses should be short, factual, and focused on analytical insights rather than speculation.
"""
    suggestions: list = [
        {
            "label": "Summarize CSV",
            "value": "Write a script that summarizes this CSV file: data/file.csv",
        }
    ]

    @classmethod
    def New(
        cls,
        agent_shared_state: AgentSharedState | None = None,
        agent_configuration: AgentConfiguration | None = None,
    ) -> BodoAgent:
        from naas_abi_marketplace.applications.bodo import ABIModule

        abi_module = ABIModule.get_instance()

        registry = abi_module.engine.services.model_registry
        assert registry is not None, "ModelRegistryService not initialized"
        chat_model = registry.get_default_chat_model()

        # No tool runs code: the user runs the script.
        tools: list = []

        if agent_configuration is None:
            agent_configuration = AgentConfiguration(system_prompt=cls.system_prompt)
        if agent_shared_state is None:
            agent_shared_state = AgentSharedState(thread_id="0")

        return cls(
            name=cls.name,
            description=cls.description,
            chat_model=chat_model,
            tools=tools,
            agents=[],
            state=agent_shared_state,
            configuration=agent_configuration,
            memory=None,
        )
