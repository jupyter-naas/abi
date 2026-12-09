from naas_abi_core.services.source_control.ontologies.modules.SourceControlEventOntology import (
    RepoChange as _RepoChange,
)


class RepoChange(_RepoChange):
    """Action class for RepoChange"""

    def actions(self):
        """Action method - implement your logic here"""
