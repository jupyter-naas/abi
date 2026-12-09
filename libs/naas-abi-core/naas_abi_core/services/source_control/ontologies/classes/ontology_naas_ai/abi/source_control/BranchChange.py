from naas_abi_core.services.source_control.ontologies.modules.SourceControlEventOntology import (
    BranchChange as _BranchChange,
)


class BranchChange(_BranchChange):
    """Action class for BranchChange"""

    def actions(self):
        """Action method - implement your logic here"""
