"""The world of ``ontology_create_test`` (a real IAM, the embedded Oxigraph, the real
offers and ontology service, the version history in SQLite), shared with the other tests
of a workspace's ontologies (``ontology_maintain_test``, ``ontology_versions_test``), and
the routes of ``ontology_maintain_test`` with the activity they record."""

from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_create_test import (  # noqa: F401
    app,
    team,
    world,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_maintain_test import (  # noqa: F401
    routes,
)
