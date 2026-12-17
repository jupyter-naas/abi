"""The platform's own branding (Platform Settings > General, ``services/tenant``, #1972).

The platform's colors are a platform resource, ``abi:nexus:platform_branding/-``. Anyone
reads them (``GET /api/tenant`` is public: the sign-in page needs them), so no read action
is declared. No role reaches the change: the platform admin holds it, or whoever a policy
grants it to. An organization's own branding is its admins' (``UpdateOrganization``), a
workspace's its admins' (``UpdateWorkspace``): both take over inside them. A change
is recorded as the settings' ``ConfigurationChange`` (``audited_change``, #1862).
"""

from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.dsl import action, rtype
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.events import CONFIGURATION_CHANGE

TYPES = (
    rtype(
        "platform_branding",
        id="singleton",
        platform=True,
        description="The platform's own colors, over its configuration.",
    ),
)

ACTIONS = (
    action(
        "UpdatePlatformColors",
        "admin",
        "platform_branding",
        description=(
            "Change the platform's primary and accent colors, or reset them to the configuration's."
        ),
        events=CONFIGURATION_CHANGE,
    ),
)
