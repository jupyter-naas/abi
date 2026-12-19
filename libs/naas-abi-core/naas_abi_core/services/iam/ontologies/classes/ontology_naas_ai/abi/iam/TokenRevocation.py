from naas_abi_core.services.iam.ontologies.modules.IAMEventOntology import (
    TokenRevocation as _TokenRevocation,
)


class TokenRevocation(_TokenRevocation):
    """Action class for TokenRevocation"""

    def actions(self):
        """Action method - implement your logic here"""
