from naas_abi_core.services.agent.ontologies.modules.AgentEventOntology import (
    AgentRunCancelled as _AgentRunCancelled,
)


class AgentRunCancelled(_AgentRunCancelled):
    """Action class for AgentRunCancelled"""

    def actions(self):
        """Action method - implement your logic here"""
