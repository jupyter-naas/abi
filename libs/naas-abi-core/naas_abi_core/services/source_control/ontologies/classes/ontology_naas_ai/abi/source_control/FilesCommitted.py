from naas_abi_core.services.source_control.ontologies.modules.SourceControlEventOntology import (
    FilesCommitted as _FilesCommitted,
)


class FilesCommitted(_FilesCommitted):
    """Action class for FilesCommitted"""

    def actions(self):
        """Action method - implement your logic here"""
