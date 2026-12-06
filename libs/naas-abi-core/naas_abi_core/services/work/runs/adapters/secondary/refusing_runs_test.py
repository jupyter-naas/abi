import pytest

from naas_abi_core.services.work.runs.adapters.secondary.refusing_runs import (
    NOT_AVAILABLE,
    RefusingRuns,
)
from naas_abi_core.services.work.runs.domain.models import SessionFailed

pytestmark = pytest.mark.anyio


async def test_every_start_and_resume_is_refused_with_a_clear_error():
    runs = RefusingRuns()
    with pytest.raises(SessionFailed, match=NOT_AVAILABLE):
        await runs.start(None)  # type: ignore[arg-type]
    with pytest.raises(SessionFailed, match=NOT_AVAILABLE):
        await runs.resume("s1", "go on")
    assert await runs.state("s1") is None
    await runs.stop("s1")
