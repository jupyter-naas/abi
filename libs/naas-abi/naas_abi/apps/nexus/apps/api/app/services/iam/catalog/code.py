"""The code section: repositories and code review.

Repositories are kernel resources (``source_control``, placed in the workspace), and
the kernel decides on them with the user's role. What the routes ask of the ``nexus`` catalog is the gate
of the section: the ``code`` feature, and the level of what the route does
(viewers read, members write). The default repository and the GitHub link
(``github_link``, #2210) are settings of the workspace: ``SetDefaultRepo``.
"""

from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.dsl import action, rtype
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.events import CONFIGURATION_CHANGE

TYPES = (
    rtype("code", id="singleton"),
    rtype("code_settings", id="singleton"),
)

ACTIONS = (
    # Browse repositories, branches, proposals and checks.
    action("ReadCode", "read", "code", feature="code"),
    # Create repositories and branches, comment, review, merge, take a git token.
    action("WriteCode", "write", "code", feature="code"),
    action("SetDefaultRepo", "admin", "code_settings", feature="code", events=CONFIGURATION_CHANGE),
)
