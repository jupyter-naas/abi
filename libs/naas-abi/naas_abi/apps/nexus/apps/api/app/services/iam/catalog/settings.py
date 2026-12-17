"""Workspace secrets and providers: the settings section."""

from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.dsl import action, rtype
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.events import CONFIGURATION_CHANGE
from naas_abi_core.services.iam.catalog import PlatformAccess

_DEPRECATED = "Deprecated: authorizes nothing (the ABI server routes are gone)."

TYPES = (
    rtype("secret"),
    rtype("provider_model", platform=True),
    rtype("abi_server", description=_DEPRECATED),
)

ACTIONS = (
    # Masked values: listing never reveals a secret. The keys and their last
    # characters are the admins' (catalog 28, #904 B8).
    action("ListSecrets", "admin", "secret", feature="settings"),
    action("CreateSecret", "admin", "secret", feature="settings", events=CONFIGURATION_CHANGE),
    action("UpdateSecret", "admin", "secret", feature="settings", events=CONFIGURATION_CHANGE),
    action("DeleteSecret", "admin", "secret", feature="settings", events=CONFIGURATION_CHANGE),
    action("ImportSecrets", "admin", "secret", feature="settings", events=CONFIGURATION_CHANGE),
    action("ListProviderModels", "list", "provider_model"),
    action("GetProviderModel", "read", "provider_model"),
    action("UpdateProviderModel", "admin", "provider_model", events=CONFIGURATION_CHANGE),
    # Deprecated (catalog 26): the ABI server routes are removed (#1458), and an agent
    # of the provider ``abi`` always runs in process. Kept declared for the policies
    # that may name them; no route asks for them.
    action("ListAbiServers", "list", "abi_server", feature="settings", description=_DEPRECATED),
    action("GetAbiServer", "read", "abi_server", feature="settings", description=_DEPRECATED),
    action(
        "CreateAbiServer",
        "admin",
        "abi_server",
        feature="settings",
        events=CONFIGURATION_CHANGE,
        description=_DEPRECATED,
    ),
    action(
        "UpdateAbiServer",
        "admin",
        "abi_server",
        feature="settings",
        events=CONFIGURATION_CHANGE,
        description=_DEPRECATED,
    ),
    action(
        "DeleteAbiServer",
        "admin",
        "abi_server",
        feature="settings",
        events=CONFIGURATION_CHANGE,
        description=_DEPRECATED,
    ),
)

# The provider models are read by every workspace viewer.
PLATFORM_ACCESS = (
    PlatformAccess(("provider_model/*",), viewer=("ListProviderModels", "GetProviderModel")),
)
