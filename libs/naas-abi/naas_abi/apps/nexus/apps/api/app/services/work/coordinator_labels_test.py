"""The workspaces' names the work service gives its agents (``install_workspace_names``)."""

from __future__ import annotations

import asyncio
import threading

from naas_abi.apps.nexus.apps.api.app.services.work.coordinator_labels import (
    install_workspace_names,
    workspace_namer,
)


def _loop() -> tuple[asyncio.AbstractEventLoop, threading.Thread]:
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    return loop, thread


async def _names(workspace_id: str) -> str | None:
    return {"ws-1": "Acme Web"}.get(workspace_id)


def test_a_name_is_read_on_nexus_s_loop_from_the_work_service_s_thread():
    loop, thread = _loop()
    try:
        name = workspace_namer(loop, _names)
        assert name("ws-1") == "Acme Web"
        assert name("ws-2") is None
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(5)


def test_on_nexus_s_own_loop_no_name_is_waited_for():
    async def on_the_loop() -> str | None:
        return workspace_namer(asyncio.get_running_loop(), _names)("ws-1")

    assert asyncio.run(on_the_loop()) is None  # a wait would block the loop: the id names it


def test_the_work_service_gets_the_names_at_start():
    class Work:
        names = None

        def use_workspace_names(self, names):
            self.names = names

    work = Work()
    loop, thread = _loop()
    try:
        install_workspace_names(work, loop)
        assert callable(work.names)
        install_workspace_names(object(), loop)  # a service with no names: nothing
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(5)
