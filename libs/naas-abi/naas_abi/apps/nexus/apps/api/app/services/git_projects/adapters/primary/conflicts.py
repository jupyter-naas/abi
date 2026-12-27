"""What the Sheets and Documents routes share to refuse a stale save."""

from __future__ import annotations

from typing import Annotated

from fastapi import HTTPException
from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import (
    ProjectConflictError,
)
from pydantic import Field

# The commit a page or a script read, which its save starts from.
Revision = Annotated[str, Field(pattern=r"^[0-9a-fA-F]{7,64}$")]


def conflict_http_error(noun: str, exc: ProjectConflictError) -> HTTPException:
    """409 as Slides answers it: ``base`` is the revision to read again, or to save on."""
    return HTTPException(
        status_code=409,
        detail={
            "message": f"This {noun} changed since you opened it. Nothing was saved.",
            "base": exc.current,
            "conflict": True,
        },
    )
