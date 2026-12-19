"""The features a person may use in a workspace, as IAM decides them: the same answer
as the workspace's ``feature_flags`` (``services/iam/user_features``)."""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import deployment_catalog
from naas_abi.apps.nexus.apps.api.app.services.home_widgets.port import FeatureAccessPort
from naas_abi.apps.nexus.apps.api.app.services.iam import user_features
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_of


class IamFeatureAccess(FeatureAccessPort):
    async def usable_features(self, user: Any, workspace_id: str) -> set[str]:
        scope = await AUTHZ.container_of(workspace_id)
        org = org_of(scope) if scope is not None else None
        flags = await user_features.user_feature_flags(
            user, [(org, workspace_id)], deployment_catalog(settings.feature_flags)
        )
        # Without IAM no feature is shown, as the workspace's flags.
        return {key for key, on in (flags or {}).get(workspace_id, {}).items() if on}
