"""Announcements: the banner an administrator shows at the top of Nexus (``services/announcements``,
#2366), one action per level to write, publish, withdraw and list them all.

An organization's and a workspace's are decided on the container itself, its administrators'.
The platform's are on the platform resource ``abi:nexus:platform_announcements/-``, which no
role reaches: the platform admin holds it, or whoever a policy grants it to. No read action is
declared: a banner is for whoever belongs to its place (``GetWorkspace``, ``GetOrganization``),
the platform's for everyone signed in. A change is recorded as the settings'
``ConfigurationChange`` (``audited_change``).
"""

from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.dsl import action, rtype
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.events import CONFIGURATION_CHANGE

TYPES = (
    rtype(
        "platform_announcements",
        id="singleton",
        platform=True,
        description="The announcements shown to everyone on the platform.",
    ),
)

ACTIONS = (
    action(
        "ManagePlatformAnnouncements",
        "admin",
        "platform_announcements",
        description="Write, publish and withdraw the announcements shown to the whole platform.",
        events=CONFIGURATION_CHANGE,
    ),
    action(
        "ManageOrganizationAnnouncements",
        "admin",
        "organization",
        description="Write, publish and withdraw the announcements shown to the organization.",
        events=CONFIGURATION_CHANGE,
    ),
    action(
        "ManageWorkspaceAnnouncements",
        "admin",
        "workspace",
        description="Write, publish and withdraw the announcements shown to the workspace.",
        events=CONFIGURATION_CHANGE,
    ),
)
