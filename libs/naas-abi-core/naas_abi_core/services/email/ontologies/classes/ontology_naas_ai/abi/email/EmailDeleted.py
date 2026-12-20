from naas_abi_core.services.email.ontologies.modules.EmailEventOntology import (
    EmailDeleted as _EmailDeleted,
)


class EmailDeleted(_EmailDeleted):
    """Action class for EmailDeleted"""

    def actions(self):
        """Action method - implement your logic here"""
