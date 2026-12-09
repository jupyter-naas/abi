"""Configuration keys that no longer do anything.

Deployments may still set them, and the configuration refuses unknown keys,
so they are accepted and dropped. Each one set is named in one warning per
process, however many times the configuration is parsed.
"""

from threading import Lock

from naas_abi_core.utils.Logger import logger

_warned: set[str] = set()
_lock = Lock()


def warn_retired_key(path: str) -> None:
    """Log, once per process, that the key at ``path`` does nothing."""
    with _lock:
        if path in _warned:
            return
        _warned.add(path)
    logger.warning(
        f"Configuration key {path} is retired and does nothing: remove it "
        "from the configuration."
    )


def reset_retired_key_warnings() -> None:
    """For tests: warn again about keys already named."""
    with _lock:
        _warned.clear()
