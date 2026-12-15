from naas_abi_core.services.iam.ontologies.modules.IAMChangeEventOntology import (
    ServiceAccountChange as _ServiceAccountChange,
)


class ServiceAccountChange(_ServiceAccountChange):
    """Action class for ServiceAccountChange"""

    def actions(self):
        """Action method - implement your logic here"""
