"""How many worker processes serve the HTTP API (#1797).

``ABI_API_WORKERS`` wins over ``api.workers``; 1 by default, which is the one
process of before. Several workers serve the API apart from the engine only
(``ABI_PROCESS_MODE=api``): in ``all`` every worker would load the serving
engine, and the second would fail to take its lease.

The process that starts the workers writes their number to ``ABI_API_WORKERS``
(``publish_api_workers``), so each worker, and the modules it loads, read the
same value (``current_api_workers``): connection pools are sized per process
from it. See ADR ``docs/adr/20261205_api_workers.md``.
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping

from naas_abi_core.engine.process_mode import PROCESS_MODE_ENV

API_WORKERS_ENV = "ABI_API_WORKERS"

# A pool's size and overflow in each worker when there are several and the pool
# was not sized explicitly: N workers multiply every API-side pool by N.
PER_WORKER_POOL_SIZE = 5
PER_WORKER_MAX_OVERFLOW = 5


class ApiWorkersError(ValueError):
    """The API cannot run this number of workers with this configuration."""


def _workers(value: object, source: str) -> int:
    text = str(value).strip()
    try:
        workers = int(text)
    except ValueError:
        raise ApiWorkersError(
            f"{source}={value!r} is not a number of workers (an integer, 1 or more)"
        ) from None
    if workers < 1:
        raise ApiWorkersError(f"{source}={workers}: the API needs at least one worker")
    return workers


def api_workers_of(api_configuration: object, environ: Mapping[str, str]) -> int:
    """The API's worker count: ``ABI_API_WORKERS``, else ``api.workers``, else 1."""
    value = environ.get(API_WORKERS_ENV, "").strip()
    if value:
        return _workers(value, API_WORKERS_ENV)
    configured = getattr(api_configuration, "workers", 1)
    return _workers(1 if configured is None else configured, "api.workers")


def current_api_workers(environ: Mapping[str, str]) -> int:
    """The worker count of the running API, for a worker or a module: what
    ``publish_api_workers`` wrote, 1 when nothing did (or what it wrote is not
    a count: the process that started us already refused that).

    The engine process (``ABI_PROCESS_MODE=engine``) is one process whatever the
    API's count: an ``ABI_API_WORKERS`` shared with it (one ``.env`` for both
    services) does not shrink its pools.
    """
    if environ.get(PROCESS_MODE_ENV, "").strip() == "engine":
        return 1
    try:
        return _workers(environ.get(API_WORKERS_ENV, "") or "1", API_WORKERS_ENV)
    except ApiWorkersError:
        return 1


def publish_api_workers(workers: int, environ: MutableMapping[str, str]) -> None:
    """Hand the count to the workers this process starts (they inherit it)."""
    environ[API_WORKERS_ENV] = str(workers)


def check_api_workers(workers: int, *, mode: str, reload: bool) -> None:
    """Refuse a worker count this process cannot serve.

    Several workers need the engine apart (``mode == "api"``): in ``all``, each
    would load the serving engine (its lease, the kernel services, the jobs).
    Uvicorn's reloader runs one process and ignores the count.
    """
    if workers == 1:
        return
    if mode != "api":
        raise ApiWorkersError(
            f"{API_WORKERS_ENV}={workers} (or api.workers) needs the engine in its own "
            f"process: ABI_PROCESS_MODE={mode} would load the serving engine in every "
            "worker. Run `python -m naas_abi_core.apps.engine` (ABI_PROCESS_MODE=engine) "
            "once, and the API with ABI_PROCESS_MODE=api and the workers; or keep 1 worker"
        )
    if reload:
        raise ApiWorkersError(
            f"{API_WORKERS_ENV}={workers} and auto-reload (api.reload or ABI_API_RELOAD) "
            "do not go together: the reloader runs one process. Turn one of them off"
        )


def per_process_pool(
    size: int,
    overflow: int,
    *,
    size_set: bool,
    overflow_set: bool,
    workers: int,
) -> tuple[int, int]:
    """A pool's size and overflow in one API process.

    What was set explicitly is kept. With several workers, what was not set
    falls to ``PER_WORKER_POOL_SIZE`` / ``PER_WORKER_MAX_OVERFLOW`` (never above
    the single-process default), so N workers do not open N times the pool of
    one process.
    """
    if workers > 1:
        if not size_set:
            size = min(size, PER_WORKER_POOL_SIZE)
        if not overflow_set:
            overflow = min(overflow, PER_WORKER_MAX_OVERFLOW)
    return size, overflow
