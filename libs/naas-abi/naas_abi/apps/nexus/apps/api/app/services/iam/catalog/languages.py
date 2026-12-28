"""The web app's languages and texts (Platform Settings > Language, ``services/languages``, #2193).

What an administrator changes over the catalogs that ship with the code is a platform
resource, ``abi:nexus:platform_languages/-``. Anyone reads it (``GET /api/languages`` and
``GET /api/languages/{code}/texts`` are public: every page is rendered with them, the
sign-in page included), so no read action is declared. No role reaches the change: the
platform admin holds it, or whoever a policy grants it to. A change is recorded as the
settings' ``ConfigurationChange`` (``audited_change``, #1862).
"""

from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.dsl import action, rtype
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.events import CONFIGURATION_CHANGE

TYPES = (
    rtype(
        "platform_languages",
        id="singleton",
        platform=True,
        description="The languages of Nexus and its texts, over the catalogs of the code.",
    ),
)

ACTIONS = (
    action(
        "UpdatePlatformLanguages",
        "admin",
        "platform_languages",
        description="Change the texts of Nexus in any language; add, rename or remove a language.",
        events=CONFIGURATION_CHANGE,
    ),
)
