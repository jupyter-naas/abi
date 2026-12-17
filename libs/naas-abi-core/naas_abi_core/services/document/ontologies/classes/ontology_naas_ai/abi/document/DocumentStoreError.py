from naas_abi_core.services.document.ontologies.modules.DocumentEventOntology import (
    DocumentStoreError as _DocumentStoreError,
)


class DocumentStoreError(_DocumentStoreError):
    """Action class for DocumentStoreError"""

    def actions(self):
        """Action method - implement your logic here"""
