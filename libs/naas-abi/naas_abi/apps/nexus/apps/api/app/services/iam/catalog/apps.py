"""Apps, app projects and the marketplace of modules."""

from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.dsl import action, rtype
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.events import APP_PROJECT_SUBMITTED

TYPES = (rtype("app"), rtype("app_project"), rtype("module"))

ACTIONS = (
    # Listing and opening a module's app is its module scope
    # (``module:OpenApp``, ``services/apps/scopes.py``), not the "apps"
    # section: the section is the settings page and the app projects.
    action("ListApps", "list", "app"),
    # Deprecated, no route: a workspace's app on/off switch and its config rows,
    # gone (who opens an app is ``module:OpenApp`` alone), and ``UseApp``, which
    # the portal sign-in without an app asked (a portal's token is now for one
    # app, ``module:OpenApp`` on it, ``services/apps/AGENTS.md``). Kept declared so a
    # policy that still names the actions never blocks the catalog's
    # registration (IAM refuses dropping an action a policy names); they
    # authorize nothing.
    action("UseApp", "read", "app"),
    action("GetApp", "read", "app"),
    action("InstallApp", "admin", "app", feature="apps"),
    action("UpdateApp", "admin", "app", feature="apps"),
    action("UninstallApp", "admin", "app", feature="apps"),
    action("ListAppProjects", "list", "app_project", feature="apps"),
    action("GetAppProject", "read", "app_project", feature="apps"),
    action("CreateAppProject", "write", "app_project", feature="apps"),
    # Files, saves, discards and archiving of a project.
    action("UpdateAppProject", "write", "app_project", feature="apps"),
    action("DeleteAppProject", "write", "app_project", feature="apps"),
    # The link that serves a project's draft in a sandbox: viewing, not editing.
    action("PreviewAppProject", "read", "app_project", feature="apps"),
    action(
        "SubmitAppProject", "write", "app_project", feature="apps", events=APP_PROJECT_SUBMITTED
    ),
    # The marketplace of modules and its pricing.
    action("ListModules", "list", "module", feature="marketplace"),
    action("GetMarketplaceConfig", "read", "module", feature="marketplace"),
    # Every module's agents, apps, workflows, pipelines and declared actions:
    # what the policy builder grants.
    action("ListModuleScopes", "admin", "module"),
)
