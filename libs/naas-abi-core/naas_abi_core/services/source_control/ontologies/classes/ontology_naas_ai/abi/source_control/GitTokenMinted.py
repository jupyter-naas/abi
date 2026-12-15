from naas_abi_core.services.source_control.ontologies.modules.SourceControlEventOntology import (
    GitTokenMinted as _GitTokenMinted,
)


class GitTokenMinted(_GitTokenMinted):
    """Action class for GitTokenMinted"""

    def actions(self):
        """Action method - implement your logic here"""
