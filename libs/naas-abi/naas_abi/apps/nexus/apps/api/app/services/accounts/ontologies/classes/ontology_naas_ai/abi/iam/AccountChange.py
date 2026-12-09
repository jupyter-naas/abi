from naas_abi.apps.nexus.apps.api.app.services.accounts.ontologies.modules.AccountEventOntology import (
    AccountChange as _AccountChange,
)


class AccountChange(_AccountChange):
    """Action class for AccountChange"""

    def actions(self):
        """Action method - implement your logic here"""
