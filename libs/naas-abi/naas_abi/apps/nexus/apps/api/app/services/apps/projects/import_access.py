"""Who may copy a module app into an app project: the one check the route
(``POST /api/app-projects/import``) and the App Builder agent's
``edit_module_app`` both make (#904 C7).

1. ``CreateAppProject`` in the workspace;
2. the app is one of the catalog's, named by its exact id (``<module path>:<app>``):
   an id split another way (``a:b/c`` for module ``a.b``'s app ``c``) names the
   same folder but another IAM resource, which a wider grant (a parent module
   offered whole) would allow;
3. ``module:OpenApp`` on that app in the workspace, as opening it asks.

The copy then holds the app's browser files alone (``ModuleAppSourceDisk``).
"""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.apps.projects.port import (
    AppProjectNotFoundError,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.scopes import app_scope


async def authorize_module_app_import(user: Any, workspace_id: str, app_id: str) -> str:
    """The catalog id of the app ``user`` may copy in the workspace. Raises
    ``authz.AuthzDenied`` (403) or ``AppProjectNotFoundError`` (no such app)."""
    from naas_abi.apps.nexus.apps.api.app.services.apps.adapters.primary.apps__primary_adapter__FastAPI import (  # noqa: E501
        catalog_app,
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

    await AUTHZ.require("CreateAppProject", user=user, workspace=workspace_id, id="-")
    app = catalog_app(app_id)
    scope = app_scope(app.app_id) if app is not None else None
    if app is None or scope is None:
        raise AppProjectNotFoundError(f"Unknown module app: {app_id}")
    await AUTHZ.require_scope(scope, user=user, workspace=workspace_id)
    return app.app_id
