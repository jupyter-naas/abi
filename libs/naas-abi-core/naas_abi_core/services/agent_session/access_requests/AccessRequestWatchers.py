"""The watchers of the sandboxes' drafts: the serving engine runs them, as it
runs the session runner.

One follower thread for each live sandbox of an agent session (a session in a
live state, on ABI, with an environment id): it follows the sandbox's events
(``SandboxPolicyWriter.watch_drafts``) and, at each draft update, reads the
pending chunks (``drafts``) and gives each to ``AccessRequestService.on_chunk``
(the same chunk again does nothing new). At its start and after each
reconnect it reads the pending chunks again: a dropped watch loses nothing. A
dropped watch reconnects after the last event it read, with a back-off.

The poll: each ``poll_seconds``, one thread reads the pending chunks of each
followed sandbox too. OpenShell 0.1.10's gateway sends no draft update on its
stream (its supervisors send their denials every 10 s, and the gateway
publishes no event for them), so the poll is what finds a new chunk there.
Two reads of the same chunk at once are safe (``on_chunk``: one record, one
event).

A scan, at the start and then each ``scan_seconds``: followers for the new
live sandboxes, no follower for a session that is not live any more, and the
close of each pending request whose session ended or whose sandbox is gone.
A follower whose thread ended leaves the list. When it ended because its
sandbox went, the sandbox is remembered: a scan follows it again only when
the backend gives it again (no new watch each scan for a sandbox that is
gone). Everything runs as the engine's service account.

A stop (``signal``, then ``join``; ``stop`` does both) ends each follower,
the scan and the poll, and waits for them ``stop_seconds`` in all (the followers that a
scan ended too). Threads start under the followers' lock, so a stop never
meets one that is not started. A scan checks the stop under that lock before
it starts followers, and again before it closes requests; each ``start`` has
its own stop signal, so an earlier scan loop that did not end in time does
not go on after a new start.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.agent_session.access_requests.AccessRequestService import (
    ENGINE,
    AccessRequestService,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    FINAL_STATES,
    LIVE_STATES,
    Session,
    SessionStore,
    StoredSessionNotFound,
)

SESSION_ENDED = "The session ended"
SANDBOX_GONE = "The sandbox is gone"


def _close(watch: Any) -> None:
    """Close a watch; a failure is logged (it ends all the same)."""
    try:
        watch.close()
    except Exception as exc:  # noqa: BLE001
        logger.debug(
            f"agent_session: a draft watch did not close ({type(exc).__name__})"
        )


class _Follower:
    def __init__(self, sandbox_id: str, session_id: str) -> None:
        self.sandbox_id = sandbox_id
        self.session_id = session_id
        self.stop = threading.Event()
        self.watch: Any = None
        self.thread: threading.Thread | None = None
        # It ended because its sandbox went (not because of a stop).
        self.went = False

    def end(self) -> None:
        self.stop.set()
        watch = self.watch
        if watch is not None:
            _close(watch)


class AccessRequestWatchers:
    """See the module docstring. ``follow=False``: a scan starts no thread
    (tests call ``scan`` and ``drain``)."""

    def __init__(
        self,
        *,
        ops: AccessRequestService,
        sessions: SessionStore,
        scan_seconds: float = 30.0,
        poll_seconds: float = 5.0,
        backoff: tuple[float, float] = (0.5, 30.0),
        stop_seconds: float = 5.0,
        follow: bool = True,
        wait: Callable[[threading.Event, float], bool] | None = None,
    ) -> None:
        self.ops = ops
        self.sessions = sessions
        self.scan_seconds = scan_seconds
        self.poll_seconds = poll_seconds
        self.backoff = backoff
        self.stop_seconds = stop_seconds
        self.follow = follow
        self._wait = wait or (lambda event, seconds: event.wait(seconds))
        self._lock = threading.Lock()
        self._followers: dict[str, _Follower] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._poller: threading.Thread | None = None
        self._ending: list[threading.Thread] = []
        # The sandboxes whose follower ended because they went.
        self._absent: set[str] = set()

    @property
    def writer(self) -> Any:
        return self.ops.writer

    @property
    def followed(self) -> set[str]:
        """The sandboxes with a follower."""
        with self._lock:
            return set(self._followers)

    # -- start and stop --------------------------------------------------------------

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            stop = self._stop = threading.Event()  # this start's own
            thread = threading.Thread(
                target=self._scan_loop,
                args=(stop,),
                name="access-request-watchers",
                daemon=True,
            )
            thread.start()  # under the lock: a stop meets it started
            self._thread = thread
            if self.follow:
                poller = threading.Thread(
                    target=self._poll_loop,
                    args=(stop,),
                    name="access-request-poll",
                    daemon=True,
                )
                poller.start()
                self._poller = poller

    def signal(self) -> None:
        """End the scan and each follower, and wait for none (``join``)."""
        with self._lock:
            self._stop.set()
            thread, self._thread = self._thread, None
            poller, self._poller = self._poller, None
            followers = list(self._followers.values())
            self._followers.clear()
            self._ending.extend(f.thread for f in followers if f.thread is not None)
            self._ending.extend(t for t in (thread, poller) if t is not None)
        for follower in followers:
            follower.end()

    def join(self, seconds: float | None = None) -> bool:
        """Wait for the threads that ``signal`` ended, ``seconds`` (default
        ``stop_seconds``) in all; True when all ended."""
        deadline = time.monotonic() + (
            self.stop_seconds if seconds is None else seconds
        )
        with self._lock:
            threads, self._ending = self._ending, []
        left = [t for t in threads if t is not threading.current_thread()]
        for thread in left:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        return not any(t.is_alive() for t in left)

    def stop(self) -> bool:
        self.signal()
        return self.join()

    def _scan_loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.scan(stop)
            except Exception as exc:  # noqa: BLE001 - the next scan tries again
                logger.warning(
                    f"agent_session: access request scan failed ({type(exc).__name__})"
                )
            if self._wait(stop, self.scan_seconds):
                return

    def _poll_loop(self, stop: threading.Event) -> None:
        while not self._wait(stop, self.poll_seconds):
            try:
                self.poll(stop)
            except Exception as exc:  # noqa: BLE001 - the next poll tries again
                logger.warning(
                    f"agent_session: access request poll failed ({type(exc).__name__})"
                )

    # -- the poll --------------------------------------------------------------------

    def poll(self, stop: threading.Event | None = None) -> int:
        """Read the pending chunks of each followed sandbox once (``stop``:
        the signal of the loop that runs it); how many it gave. A sandbox
        whose read fails is read again at the next poll."""
        signal = stop or self._stop
        with self._lock:
            followers = list(self._followers.values())
        given = 0
        with as_service_account(ENGINE):
            for follower in followers:
                if signal.is_set():
                    break
                if follower.stop.is_set():
                    continue
                try:
                    given += self.drain(
                        follower.sandbox_id, follower.session_id, follower.stop
                    )
                except Exception as exc:  # noqa: BLE001 - the next poll tries again
                    logger.info(
                        f"agent_session: the drafts of sandbox {follower.sandbox_id} "
                        f"not read ({type(exc).__name__})"
                    )
        return given

    # -- a scan ----------------------------------------------------------------------

    def scan(self, stop: threading.Event | None = None) -> None:
        """One scan (``stop``: the signal of the loop that runs it; None: the
        current one)."""
        signal = stop or self._stop
        with as_service_account(ENGINE):
            live = self._live_sandboxes()
            if self.follow:
                with self._lock:
                    absent = self._absent & set(live)
                # Back: the backend gives it again (read with no lock held).
                back = {s for s in absent if self._sandbox_there(s)}
                with self._lock:
                    if signal.is_set():
                        return  # stopped meanwhile: no follower, no close
                    self._absent = (self._absent & set(live)) - back
                    gone = [f for s, f in self._followers.items() if s not in live]
                    for follower in gone:
                        del self._followers[follower.sandbox_id]
                    self._ending = [t for t in self._ending if t.is_alive()]
                    self._ending.extend(f.thread for f in gone if f.thread is not None)
                    for sandbox_id, session_id in live.items():
                        if sandbox_id in self._followers or sandbox_id in self._absent:
                            continue
                        follower = _Follower(sandbox_id, session_id)
                        follower.thread = threading.Thread(
                            target=self._follow,
                            args=(follower,),
                            name=f"access-requests-{sandbox_id}",
                            daemon=True,
                        )
                        follower.thread.start()  # under the lock, as start()
                        self._followers[sandbox_id] = follower
                for follower in gone:
                    follower.end()
            if signal.is_set():
                return  # stopped meanwhile: no close
            self.sweep()

    def _live_sandboxes(self) -> dict[str, str]:
        """Sandbox id -> session id, for each live session on ABI with a
        sandbox."""
        live: dict[str, str] = {}
        for session in self.sessions.sessions_in_states(LIVE_STATES):
            if session.environment_id and session.machine_id is None:
                live[session.environment_id] = session.id
        return live

    def sweep(self) -> int:
        """Close each pending request whose session ended or whose sandbox is
        gone; how many."""
        closed = 0
        sandboxes: dict[str, bool] = {}
        for request in list(self.ops.store.pending()):
            session = self._session(request.session_id)
            if session is None or session.state in FINAL_STATES:
                why = SESSION_ENDED
            else:
                there = sandboxes.get(request.sandbox_id)
                if there is None:
                    there = self._sandbox_there(request.sandbox_id)
                    sandboxes[request.sandbox_id] = there
                if there:
                    continue
                why = SANDBOX_GONE
            # An ended session's status event closes its card: no event.
            if self.ops.close(request, why, show=why != SESSION_ENDED) is not None:
                closed += 1
        return closed

    def _sandbox_there(self, sandbox_id: str) -> bool:
        try:
            return self.writer.sandbox(sandbox_id) is not None
        except Exception:  # noqa: BLE001 - unknown: keep the request open
            return True

    def _session(self, session_id: str) -> Session | None:
        try:
            return self.sessions.get_session(session_id)
        except StoredSessionNotFound:
            return None

    # -- one sandbox ----------------------------------------------------------------

    def drain(
        self,
        sandbox_id: str,
        session_id: str,
        stop: threading.Event | None = None,
    ) -> int:
        """Give each pending chunk of a sandbox to the service, until ``stop``;
        how many it gave."""
        session = self._session(session_id)
        if session is None or session.state in FINAL_STATES:
            return 0
        sandbox = self.writer.sandbox(sandbox_id)
        if sandbox is None:
            return 0
        given = 0
        for chunk in self.writer.drafts(sandbox_id):
            if stop is not None and stop.is_set():
                break
            given += 1
            try:
                self.ops.on_chunk(sandbox, session, chunk)
            except Exception as exc:  # noqa: BLE001 - the next read tries again
                logger.warning(
                    f"agent_session: a draft chunk of sandbox {sandbox_id} "
                    f"not taken ({type(exc).__name__})"
                )
        return given

    def _follow(self, follower: _Follower) -> None:
        try:
            with as_service_account(ENGINE):
                self._follow_loop(follower)
        finally:
            # Off the list (a follower that a scan replaced is not removed):
            # the next scan follows the sandbox again, at once if it ended
            # for another reason, when the backend gives it again if it went.
            with self._lock:
                if self._followers.get(follower.sandbox_id) is follower:
                    del self._followers[follower.sandbox_id]
                    if follower.went and not follower.stop.is_set():
                        self._absent.add(follower.sandbox_id)

    def _follow_loop(self, follower: _Follower) -> None:
        low, high = self.backoff
        delay = low
        cursor = ""
        while not follower.stop.is_set():
            try:
                watch = self.writer.watch_drafts(
                    follower.sandbox_id, after_cursor=cursor
                )
            except Exception as exc:  # noqa: BLE001 - try again later
                logger.info(
                    f"agent_session: no watch of sandbox {follower.sandbox_id} "
                    f"({type(exc).__name__})"
                )
                if self._wait(follower.stop, delay):
                    return
                delay = min(delay * 2, high)
                continue
            follower.watch = watch
            if follower.stop.is_set():
                watch.close()
                return
            try:
                # The pending chunks first: those of the time with no watch.
                self.drain(follower.sandbox_id, follower.session_id, follower.stop)
                delay = low
                for _ in watch:
                    if follower.stop.is_set():
                        return
                    self.drain(follower.sandbox_id, follower.session_id, follower.stop)
                cursor = watch.cursor or cursor
                if follower.stop.is_set():
                    return
                if not self._sandbox_there(follower.sandbox_id):
                    follower.went = True
                    return  # the sandbox is gone: the scan closes what stays
            except Exception as exc:  # noqa: BLE001 - reconnect after the cursor
                cursor = getattr(watch, "cursor", "") or cursor
                logger.info(
                    f"agent_session: the watch of sandbox {follower.sandbox_id} "
                    f"dropped ({type(exc).__name__}); it reconnects"
                )
            finally:
                follower.watch = None
                _close(watch)
            if self._wait(follower.stop, delay):
                return
            delay = min(delay * 2, high)
