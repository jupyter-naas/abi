"""Why a task's branch can't change right now, as every TargetRules adapter says it: the board domain owns the words."""

from naas_abi_core.services.work.board.domain.refusals import (
    BUILD_CUTTING,
    DISCARDING,
    LANDING,
)

__all__ = ["BUILD_CUTTING", "DISCARDING", "LANDING"]
