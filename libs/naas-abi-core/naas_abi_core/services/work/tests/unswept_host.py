"""The start of a work host whose own sweep never comes during a test."""

import time

from naas_abi_core.services.work.host.host import SWEEP_SECONDS, WorkHost


def start_unswept(host: WorkHost) -> None:
    """Starts `host` with its first sweep `SWEEP_SECONDS` (5 minutes) away. Else it comes at the first renewal of the
    lease, about a second after the start and at any point of the test: it reads a session whose report the test lost,
    and a run whose start writes its session while the sweep reads the runs is no longer followed until the next one.
    A test of a sweep asks for it (`_follow_up`, `follow_up`).

    Not for a host with a short sweep of its own (`sweep_seconds`), whose tests need it, as those of the landing
    (`landing_world.py`): the sweep tries an agent's stop again that missed its wait."""
    assert host._sweep_seconds >= SWEEP_SECONDS, "this host needs its own sweep"
    host.start()
    # After the start, which sets it to 0. The first tick only adopts: a sweep waits for the next renewal.
    host._next_sweep = time.monotonic() + SWEEP_SECONDS
