"""The Pages portals each organization registers (``pages_sso_portals``).

A Pages SSO token is minted only for a hostname registered here to the
organization of the workspace it is asked in (``services/apps/pages_sso.py``)::

    pages_sso_portals:
      - organization: acme        # the organization's slug or id
        hostnames: [portal.acme.example, docs.acme.example]
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class PagesSsoPortal(BaseModel):
    """The portals of one organization: ``organization`` is its slug or its id."""

    model_config = ConfigDict(extra="forbid")

    organization: str = Field(..., min_length=1, max_length=100)
    hostnames: list[str] = Field(default_factory=list)
