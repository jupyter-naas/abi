from naas_abi_core.services.document.ontologies.modules.DocumentEventOntology import (
    DocumentsDeleted as _DocumentsDeleted,
)


class DocumentsDeleted(_DocumentsDeleted):
    """Action class for DocumentsDeleted"""

    def actions(self):
        """Action method - implement your logic here"""
