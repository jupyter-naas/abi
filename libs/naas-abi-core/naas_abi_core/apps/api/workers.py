"""Several uvicorn workers for the API (#1797).

``api()`` starts uvicorn's own supervisor with ``workers=N`` and the import
string of ``get_worker_app``: each worker is a fresh interpreter (``spawn``)
that imports the API module, loads its engine of role ``api`` (with the bounded
wait for the serving engine) and runs the modules' start-up, once per worker.

Uvicorn restarts a worker that dies. That is what a worker stopped by a lost
NATS connection needs (``naas_abi_sdk.lifeline``), but a worker that cannot
start would be restarted for ever, the same error in a loop. So a worker that
fails to start writes why to the file named by ``ABI_API_START_FAILURE_FILE``
and stops the supervisor (SIGTERM to its parent), which stops every worker;
``api()`` then exits with status 1 and the reason, as one process would, and
its own supervisor (Docker, Kubernetes) decides what comes next.
"""

from __future__ import annotations

import os
import signal
import tempfile
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager

START_FAILURE_ENV = "ABI_API_START_FAILURE_FILE"

# How long a worker may leave uvicorn's liveness ping unanswered before the
# supervisor kills it. Uvicorn's 5 s is short for a worker loading its engine
# (imports that hold the interpreter for seconds); a hung worker is still
# replaced.
WORKER_HEALTHCHECK_SECONDS = 30

# The ASGI factory each worker calls.
WORKER_APP = "naas_abi_core.apps.api.api:get_worker_app"


class WorkerStartFailed(SystemExit):
    """A worker could not start: the API stops, with the reason."""


def worker_start_failed(
    reason: str,
    environ: MutableMapping[str, str] | None = None,
) -> bool:
    """In a worker of several: record ``reason`` and stop the supervisor.

    Returns whether it did (False outside such a worker: nothing to stop).
    """
    environ = os.environ if environ is None else environ
    path = environ.get(START_FAILURE_ENV, "").strip()
    if not path:
        return False
    try:
        with open(path, "a", encoding="utf-8") as record:
            record.write(f"[pid {os.getpid()}] {reason}\n")
    except OSError:
        pass
    try:
        os.kill(os.getppid(), signal.SIGTERM)
    except OSError:
        return False
    return True


@contextmanager
def start_failure_record(
    environ: MutableMapping[str, str] | None = None,
) -> Iterator[str]:
    """A file the workers write a start failure to, named in their environment
    for the duration of the block, then removed. Yields its path."""
    environ = os.environ if environ is None else environ
    descriptor, path = tempfile.mkstemp(prefix="abi-api-start-", suffix=".log")
    os.close(descriptor)
    previous = environ.get(START_FAILURE_ENV)
    environ[START_FAILURE_ENV] = path
    try:
        yield path
    finally:
        if previous is None:
            environ.pop(START_FAILURE_ENV, None)
        else:
            environ[START_FAILURE_ENV] = previous
        try:
            os.unlink(path)
        except OSError:
            pass


def start_failure(path: str) -> str | None:
    """What the workers recorded in ``path``, or None."""
    try:
        with open(path, encoding="utf-8") as record:
            text = record.read().strip()
    except OSError:
        return None
    return text or None
