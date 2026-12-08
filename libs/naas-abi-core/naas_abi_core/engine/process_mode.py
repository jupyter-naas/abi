"""Which part of ABI this process runs (#1796).

* ``all`` (the default): the engine and the HTTP API in one process, as always.
* ``engine``: the serving engine alone. It serves the kernel services on NATS,
  answers the broker's auth callout, hosts discovery and the jobs, loads the
  ontologies and runs each module's ``on_engine_process`` (Nexus: its platform
  pipeline). Its HTTP port serves ``/healthz`` and ``/readyz`` only
  (``python -m naas_abi_core.apps.engine``).
* ``api``: the HTTP API alone, on an engine of role ``api``: every kernel
  service through its NATS client, IAM and identity in process on the store the
  engine shares. It serves nothing on NATS, hosts no jobs and runs no pipeline.

``ABI_PROCESS_MODE`` wins over ``api.process_mode``. The split modes need NATS:
the engine process is reached only through it. See ADR
``docs/adr/20261204_engine_process_apart.md``.
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from typing import Literal, cast, get_args

ProcessMode = Literal["all", "engine", "api"]
PROCESS_MODES: tuple[str, ...] = get_args(ProcessMode)
PROCESS_MODE_ENV = "ABI_PROCESS_MODE"
ENGINE_ROLE_ENV = "ABI_ENGINE_ROLE"
# The engine role of the HTTP API alone (``nats.engine.role``).
API_ROLE = "api"


class ProcessModeError(ValueError):
    """The process mode cannot run with this configuration."""


def _mode(value: str, source: str) -> ProcessMode:
    mode = value.strip().lower()
    if mode not in PROCESS_MODES:
        raise ProcessModeError(
            f"{source}={value!r} is not a process mode: one of "
            f"{', '.join(PROCESS_MODES)}"
        )
    return cast(ProcessMode, mode)


def process_mode_of(
    api_configuration: object, environ: Mapping[str, str]
) -> ProcessMode:
    """This process's mode: ``ABI_PROCESS_MODE``, else ``api.process_mode``."""
    value = environ.get(PROCESS_MODE_ENV, "").strip()
    if value:
        return _mode(value, PROCESS_MODE_ENV)
    configured = str(getattr(api_configuration, "process_mode", "all") or "all")
    return _mode(configured, "api.process_mode")


def current_process_mode(environ: Mapping[str, str]) -> ProcessMode:
    """The mode of the running process, for a module: what ``apply_process_mode``
    wrote, ``all`` when nothing did."""
    value = environ.get(PROCESS_MODE_ENV, "").strip()
    return _mode(value, PROCESS_MODE_ENV) if value else "all"


def apply_process_mode(
    mode: ProcessMode,
    *,
    nats_configured: bool,
    environ: MutableMapping[str, str],
    configured_role: str = "serve",
) -> None:
    """Check ``mode`` against the configuration, before the engine loads.

    A split mode is written to ``ABI_PROCESS_MODE``, which modules read
    (``current_process_mode``). ``api`` sets ``ABI_ENGINE_ROLE=api`` for the
    engine this process loads (an explicit other role is refused). ``engine`` keeps a serving role: ``client``,
    ``api`` and ``auto`` engines may never serve. ``configured_role`` is
    ``nats.engine.role``; the environment's role wins over it.
    """
    if mode == "all":
        return
    if not nats_configured:
        raise ProcessModeError(
            f"{PROCESS_MODE_ENV}={mode} needs the nats: block in the configuration: "
            "the engine and the API reach each other through NATS only"
        )
    role = environ.get(ENGINE_ROLE_ENV, "").strip()
    environ[PROCESS_MODE_ENV] = mode
    if mode == "api":
        if role and role != API_ROLE:
            raise ProcessModeError(
                f"{PROCESS_MODE_ENV}=api runs an engine of role api, not "
                f"{ENGINE_ROLE_ENV}={role}: unset {ENGINE_ROLE_ENV}"
            )
        environ[ENGINE_ROLE_ENV] = API_ROLE
        return
    effective = role or configured_role
    if effective != "serve":
        raise ProcessModeError(
            f"{PROCESS_MODE_ENV}=engine runs the engine that serves the kernel "
            f"services; its role is {effective!r} ({ENGINE_ROLE_ENV} or "
            "nats.engine.role): use serve"
        )
