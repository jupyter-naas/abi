"""The IAM names the work activity's reader gives a coordinator's and a Master's changes."""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    org_container,
    workspace_container,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.secondary import (
    work_activity_access as access,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.port import (
    WORK_COORDINATOR,
    WORK_MASTER,
)
from naas_abi_core.services.iam.names import resource_name


def _coordinator(person: str, key: str, container: str) -> str:
    return resource_name("work", "coordinator", [person, key], kind="path", container=container)


def test_a_workspace_or_an_organisation_whose_id_is_encoded_names_its_coordinators():
    """The service's keys hold the decoded ids (``workspace:ws one``): the reader compares
    them with the containers' decoded ids, so the person's own changes stay readable."""
    workspace = workspace_container("org one", "ws one")
    assert "ws%20one" in workspace and "org%20one" in workspace

    assert access._name(None, WORK_COORDINATOR, workspace, "p1/workspace:ws one") == (
        _coordinator("p1", "workspace:ws one", workspace)
    )
    assert access._name(None, WORK_COORDINATOR, workspace, "p1/organisation:org one") == (
        _coordinator("p1", "organisation:org one", org_container("org one"))
    )
    assert access._name(None, WORK_MASTER, workspace, "p1") == resource_name(
        "work", "master", "p1", container=org_container("org one")
    )
    # Another workspace or organisation, encoded or not, names nothing here.
    for other in ("p1/workspace:ws%20one", "p1/workspace:ws-2", "p1/organisation:org%20one"):
        assert access._name(None, WORK_COORDINATOR, workspace, other) is None
