from naas_abi_core.models.Model import CanonicalModelId, ChatModel, ModelProvider
from naas_abi_core.services.agent.Agent import (
    Agent,
    AgentConfiguration,
    AgentSharedState,
)

DEFAULT_MODEL = CanonicalModelId.MISTRAL_SMALL_3_2_24B_INSTRUCT


class ScalewayAgent(Agent):
    name: str = "Scaleway Agent"
    description: str = (
        "General assistant on open-weight models hosted by Scaleway in Europe."
    )
    system_prompt: str = """
    You are Scaleway Agent, a helpful assistant running on an open-weight model
    served by Scaleway Generative APIs in European data centers.
    Answer clearly and concisely, in the language of the user.
    """
    logo_url: str = "https://www.scaleway.com/favicon.ico"

    @staticmethod
    def get_model() -> ChatModel:
        from naas_abi_marketplace.ai.scaleway import ABIModule

        abi_module = ABIModule.get_instance()
        return abi_module.engine.services.model_registry.get_chat_model(
            DEFAULT_MODEL, provider=ModelProvider.SCALEWAY
        )

    @classmethod
    def New(
        cls,
        agent_shared_state: AgentSharedState | None = None,
        agent_configuration: AgentConfiguration | None = None,
    ) -> "ScalewayAgent":
        if agent_configuration is None:
            agent_configuration = AgentConfiguration(system_prompt=cls.system_prompt)

        if agent_shared_state is None:
            agent_shared_state = AgentSharedState()

        return cls(
            name=cls.name,
            description=cls.description,
            chat_model=cls.get_model(),
            tools=[],
            agents=[],
            memory=None,
            state=agent_shared_state,
            configuration=agent_configuration,
        )
