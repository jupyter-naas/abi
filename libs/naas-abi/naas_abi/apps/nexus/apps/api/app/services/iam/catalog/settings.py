"""Workspace secrets, providers and ABI servers: the settings section."""

from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.dsl import action, rtype
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.events import CONFIGURATION_CHANGE
from naas_abi_core.services.iam.catalog import PlatformAccess

TYPES = (
    rtype("secret"),
    rtype("provider_model", platform=True),
    rtype("abi_server"),
)

ACTIONS = (
    # Masked values: listing never reveals a secret. The keys and their last
    # characters are the admins' (catalog 27, #904 B8).
    action("ListSecrets", "admin", "secret", feature="settings"),
    action("CreateSecret", "admin", "secret", feature="settings", events=CONFIGURATION_CHANGE),
    action("UpdateSecret", "admin", "secret", feature="settings", events=CONFIGURATION_CHANGE),
    action("DeleteSecret", "admin", "secret", feature="settings", events=CONFIGURATION_CHANGE),
    action("ImportSecrets", "admin", "secret", feature="settings", events=CONFIGURATION_CHANGE),
    action("ListProviderModels", "list", "provider_model"),
    action("GetProviderModel", "read", "provider_model"),
    action("UpdateProviderModel", "admin", "provider_model", events=CONFIGURATION_CHANGE),
    action("ListAbiServers", "list", "abi_server", feature="settings"),
    action("GetAbiServer", "read", "abi_server", feature="settings"),
    action(
        "CreateAbiServer", "admin", "abi_server", feature="settings", events=CONFIGURATION_CHANGE
    ),
    action(
        "UpdateAbiServer", "admin", "abi_server", feature="settings", events=CONFIGURATION_CHANGE
    ),
    action(
        "DeleteAbiServer", "admin", "abi_server", feature="settings", events=CONFIGURATION_CHANGE
    ),
)

# The provider models are read by every workspace viewer.
PLATFORM_ACCESS = (
    PlatformAccess(("provider_model/*",), viewer=("ListProviderModels", "GetProviderModel")),
)
