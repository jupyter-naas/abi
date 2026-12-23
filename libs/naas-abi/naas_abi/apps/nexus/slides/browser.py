"""Headless Chromium for the slides: capacity measurement, the stress gallery and the
render check (#2205).

Playwright drives it. The browser is ``SLIDES_CHROMIUM`` when set, else an installed
Chrome or Chromium, else Playwright's own (``playwright install chromium``). Without
either, ``BrowserUnavailable`` is raised: the tests skip, unless
``SLIDES_REQUIRE_CHROMIUM`` is set, as in CI.

Every page is **sealed**, since a deck is written by people and agents:

- the browser runs with Chromium's sandbox, none of the process's environment but what
  it needs to run (``browser_env``), and a proxy that answers nothing, so no request
  reaches a network even past the routing. Chromium cannot sandbox as root: a process
  running as root (the Nexus API in a root image) starts it as the unprivileged user
  ``chromium`` instead, through the image's ``slides-chromium`` (``browser_user``,
  ``launch_options``), or not at all; in its sandbox when the container allows user
  namespaces, else without, logged. A non-root process (an image whose API runs as
  its own user) tries the sandbox first too, and runs the browser without it, logged,
  when this process may not create user namespaces (``user_namespaces``, probed once,
  never read from a crash); one that may and still cannot sandbox refuses to launch.
  A root process without that user (a developer's container) runs it as root without
  the sandbox, logged. ``SLIDES_CHROMIUM_SANDBOX=0`` turns the sandbox off,
  for development only;
- its context runs no script of the page (``java_script_enabled=False``: Playwright's
  own evaluation still works), no service worker, no download;
- every request is aborted but the document itself (``DECK_URL``, a name that never
  resolves) and ``data:`` URIs (a navigation away, a meta refresh or a frame, is
  answered with No Content, so the page stays put), and the document is served with
  ``SEALED_POLICY`` (Content-Security-Policy): no fetch, frame, font, stylesheet or
  picture from anywhere but the document.

``OVERFLOW_JS`` is the one overflow rule: a box marked ``data-fit`` (a slot's box, an
agenda row) overflows by how far anything it holds reaches past its edges, in px,
whether its text grows down, up (a box anchored at the bottom) or sideways.
"""

from __future__ import annotations

import contextlib
import functools
import logging
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

CHROMIUM_ENV = "SLIDES_CHROMIUM"
REQUIRE_ENV = "SLIDES_REQUIRE_CHROMIUM"
SANDBOX_ENV = "SLIDES_CHROMIUM_SANDBOX"
# A process running as root starts Chromium as this user, through this script, which
# runs the browser named by TARGET_ENV, else the image's headless shell. The script
# ships with this package (AS_USER_SOURCE, the one copy): the repository's root API
# image (.deploy/docker/images/Dockerfile) and the CLI's project and deploy templates
# install it at AS_USER.
BROWSER_USER = "chromium"
AS_USER = "/usr/local/bin/slides-chromium"
AS_USER_SOURCE = Path(__file__).resolve().with_name("slides-chromium")
TARGET_ENV = "SLIDES_CHROMIUM_TARGET"
_CANDIDATES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")

# The document's own address: ``.invalid`` never resolves (RFC 6761), and the route
# answers it with the deck. Its origin is neither ``file://`` nor the server's.
DECK_URL = "https://slides.invalid/deck.html"
# What the document may load: its own inline styles, and pictures and fonts already
# inside it. Nothing else, from anywhere.
SEALED_POLICY = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; "
    "script-src 'none'; connect-src 'none'; frame-src 'none'; worker-src 'none'; "
    "object-src 'none'; form-action 'none'; base-uri 'none'"
)
# A proxy nothing listens on (the discard port), loopback included: a request that
# would get past the routing reaches no server.
DEAD_PROXY = {"server": "http://127.0.0.1:9", "bypass": "<-loopback>"}
# The only variables of the process's environment the browser sees: what it needs to
# run and find fonts, never a secret.
ENV_KEYS = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "TMPDIR",
    "FONTCONFIG_FILE",
    "FONTCONFIG_PATH",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "XDG_RUNTIME_DIR",
    "PLAYWRIGHT_BROWSERS_PATH",
)
_ARGS = (
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-default-apps",
    "--disable-extensions",
    "--disable-sync",
    "--no-first-run",
    "--no-pings",
    "--dns-prefetch-disable",
)


class BrowserUnavailable(RuntimeError):
    """No Chromium to render with."""


def chromium_executable() -> str | None:
    """``SLIDES_CHROMIUM``, else the first Chrome or Chromium on ``PATH``, else None
    (Playwright's own browser)."""
    configured = os.environ.get(CHROMIUM_ENV, "").strip()
    if configured:
        return configured
    for name in _CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    return None


def browser_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment the browser runs with: ``ENV_KEYS`` only."""
    env = os.environ if env is None else env
    return {key: env[key] for key in ENV_KEYS if env.get(key)}


def _euid() -> int | None:
    geteuid = getattr(os, "geteuid", None)
    return None if geteuid is None else geteuid()


def _user_exists(name: str) -> bool:
    try:
        import pwd
    except ImportError:  # not a POSIX system
        return False
    try:
        pwd.getpwnam(name)
    except KeyError:
        return False
    return True


# The kernel's switches for unprivileged user namespaces: "0" in either turns them off.
USERNS_SWITCHES = (
    "/proc/sys/kernel/unprivileged_userns_clone",
    "/proc/sys/user/max_user_namespaces",
)
# What Chromium's namespace sandbox does first: a user namespace with this process's
# uid mapped in it. A container's seccomp profile (Docker's default) or an AppArmor
# rule refuses it while the switches above say yes, hence the probe.
_USERNS_PROBE = (
    "import os; uid = os.geteuid(); os.unshare(os.CLONE_NEWUSER);"
    " open('/proc/self/setgroups', 'w').write('deny');"
    " open('/proc/self/uid_map', 'w').write(f'0 {uid} 1')"
)


def _userns_probe() -> list[str] | None:
    """A command that exits 0 when this process may create a user namespace: util-linux
    ``unshare``, else this Python (3.12+, ``os.unshare``), else None."""
    found = shutil.which("unshare")
    if found:
        return [found, "--user", "--map-root-user", "true"]
    if hasattr(os, "unshare"):
        return [sys.executable, "-I", "-c", _USERNS_PROBE]
    return None


@functools.cache
def user_namespaces() -> bool | None:
    """Whether this process may create the user namespaces Chromium sandboxes a
    non-root browser with: False when a kernel switch is off or the probe is refused,
    True when it succeeds, None when nothing can tell. Probed once per process (the
    pool's first launch)."""
    for switch in USERNS_SWITCHES:
        try:
            value = Path(switch).read_text(encoding="ascii").strip()
        except (OSError, ValueError):
            continue
        if value == "0":
            return False
    command = _userns_probe()
    if command is None:
        return None
    try:
        probe = subprocess.run(
            command,
            check=False,
            capture_output=True,
            timeout=10,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return probe.returncode == 0


def _process_user() -> str:
    """This process's user name (its uid when it has none)."""
    euid = _euid()
    try:
        import pwd

        return pwd.getpwuid(euid if euid is not None else os.getuid()).pw_name
    except (ImportError, KeyError, AttributeError):
        return str(euid)


def browser_user() -> str | None:
    """The user Chromium runs as instead of the process: ``BROWSER_USER`` when the
    process is root and that user exists (a root Nexus API image), else None."""
    if _euid() == 0 and _user_exists(BROWSER_USER):
        return BROWSER_USER
    return None


def sandboxed(env: Mapping[str, str] | None = None) -> bool:
    """Whether Chromium runs in its sandbox: ``SLIDES_CHROMIUM_SANDBOX`` (0 or 1) when
    set, else unless the process is root with no ``BROWSER_USER`` to run it as
    (Chromium refuses to sandbox as root)."""
    env = os.environ if env is None else env
    value = env.get(SANDBOX_ENV, "").strip().lower()
    if value:
        return value not in ("0", "false", "no", "off")
    return _euid() != 0 or browser_user() is not None


NO_AS_USER = (
    "Chromium would run as the user {user} (this process is root, where it cannot"
    " sandbox), but {script} is missing or not executable: it is never started as"
    " root instead. Build the image from .deploy/docker/images/Dockerfile or a project's"
    " Dockerfile made by `abi new project` or `abi deploy local`, which install it."
)


def launch_options() -> dict[str, Any]:
    """``playwright.chromium.launch`` keyword arguments of a sealed browser. As root,
    the executable is ``AS_USER``, which starts the browser as ``browser_user()``
    (``BrowserUnavailable`` when it is missing)."""
    executable = chromium_executable()
    env = browser_env()
    user = browser_user()
    if user is not None:
        if not os.access(AS_USER, os.X_OK):
            raise BrowserUnavailable(NO_AS_USER.format(user=user, script=AS_USER))
        if executable:
            env[TARGET_ENV] = executable
        executable = AS_USER
    return {
        "executable_path": executable,
        "chromium_sandbox": sandboxed(),
        "env": env,
        "proxy": dict(DEAD_PROXY),
        "args": list(_ARGS),
    }


NO_SANDBOX = (
    "Chromium runs here, but not in its sandbox, although this process may create the"
    " user namespaces it needs (or nothing could tell): use a Chrome or Chromium with"
    " its setuid sandbox (SLIDES_CHROMIUM), or run it without the sandbox"
    f" ({SANDBOX_ENV}=0)"
)
AS_USER_FAILED = (
    "Chromium did not start as the user {user} ({reason}). It is never started as"
    " root instead: check that the image has the user and its slides-chromium"
    " (.deploy/docker/images/Dockerfile, or the project's Dockerfile from the abi CLI)."
)
# Logged at every launch without the sandbox because user namespaces are refused, as
# root through slides-chromium or as a non-root API's own user.
AS_USER_UNSANDBOXED = (
    "Slides render check: Chromium runs as the user %s, but without its sandbox (%s):"
    " this container forbids the user namespaces it needs, as Docker's default"
    " seccomp profile does. Start the API's container with naas-abi's"
    " chromium-seccomp.json (security_opt: seccomp=<path>, as the abi CLI's"
    " deployments do) to sandbox it; pages stay sealed."
)
# What a failed launch's log says that matters: slides-chromium's refusal, setpriv's,
# Chromium's own fatal error.
_SAID = ("slides-chromium:", "setpriv:", "FATAL:", "Failed to move to new namespace")


def _reason(error: Exception) -> str:
    """The first line of a launch error, and what the browser's log said that
    matters (``_SAID``)."""
    lines = str(error).splitlines()
    said: list[str] = []
    for line in lines:
        for marker in _SAID:
            if marker in line:
                text = line[line.index(marker) :].strip()
                if text not in said:
                    said.append(text)
                break
    return "; ".join([lines[0] if lines else type(error).__name__, *said])


def launch(playwright: Any) -> Any:
    """A sealed headless Chromium, or ``BrowserUnavailable``.

    - As root (``browser_user()``), it starts as that user, or not at all. In its
      sandbox when the container allows it, else without, logged (``AS_USER_UNSANDBOXED``):
      the container's rules are the deployment's, and a browser without the sandbox
      as an unprivileged user is still never root.
    - Not root, the same when this process may not create user namespaces
      (``user_namespaces() is False``): in its sandbox first (a setuid Chrome needs
      none), else without, as the process's own user, logged.
    - Otherwise, when it cannot start in its sandbox, it is never started without:
      the error says so (``NO_SANDBOX``)."""
    options = launch_options()
    try:
        return playwright.chromium.launch(**options)
    except Exception as error:  # no browser installed, no sandbox…
        reason = _reason(error)
        user = browser_user()
        if options["chromium_sandbox"]:
            try:
                unsandboxed = playwright.chromium.launch(
                    **{**options, "chromium_sandbox": False}
                )
            except Exception:  # noqa: BLE001,S110 - it does not start at all
                pass
            else:
                if user is not None or user_namespaces() is False:
                    logger.warning(AS_USER_UNSANDBOXED, user or _process_user(), reason)
                    return unsandboxed
                unsandboxed.close()
                raise BrowserUnavailable(NO_SANDBOX) from error
        if user is not None:
            raise BrowserUnavailable(
                AS_USER_FAILED.format(user=user, reason=reason)
            ) from error
        raise BrowserUnavailable(reason) from error


def sealed_context(
    browser: Any,
    width: int = 1280,
    height: int = 720,
    scale: float = 1,
    *,
    document: str | None = None,
) -> Any:
    """A context of ``browser`` that runs no script, registers no service worker and
    reaches nothing: every request is aborted, but ``DECK_URL``, answered with
    ``document`` under ``SEALED_POLICY``."""
    context = browser.new_context(
        viewport={"width": width, "height": height},
        device_scale_factor=scale,
        java_script_enabled=False,
        service_workers="block",
        accept_downloads=False,
    )
    body = (document or "").encode("utf-8")

    def serve(route: Any) -> None:
        if document is not None and route.request.url == DECK_URL:
            route.fulfill(
                status=200,
                content_type="text/html; charset=utf-8",
                headers={
                    "Content-Security-Policy": SEALED_POLICY,
                    "Referrer-Policy": "no-referrer",
                },
                body=body,
            )
        elif route.request.is_navigation_request():
            # A navigation away (a meta refresh, a frame) is answered here with No
            # Content: the page stays where it is, and nothing left the browser.
            route.fulfill(status=204, body=b"")
        else:
            route.abort("blockedbyclient")

    context.route("**/*", serve)
    return context


def open_document(context: Any, timeout_ms: float = 30_000) -> Any:
    """A page of ``context`` showing its document (``sealed_context(document=…)``),
    its fonts loaded."""
    page = context.new_page()
    page.goto(DECK_URL, wait_until="load", timeout=timeout_ms)
    page.evaluate("() => document.fonts.ready.then(() => true)")
    return page


@contextlib.contextmanager
def chromium_page(
    width: int = 1280, height: int = 720, scale: float = 1
) -> Iterator[Any]:
    """A sealed page of a headless Chromium, closed on exit (``load`` shows HTML)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise BrowserUnavailable(f"playwright is not installed: {error}") from error
    with sync_playwright() as playwright:
        browser = launch(playwright)
        try:
            yield sealed_context(browser, width, height, scale).new_page()
        finally:
            browser.close()


def load(page: Any, html: str) -> None:
    """Show ``html`` and wait for its fonts."""
    page.set_content(html, wait_until="load")
    page.evaluate("() => document.fonts.ready.then(() => true)")


# How far, in px, what a [data-fit] box holds reaches past its edges.
OVERFLOW_JS = """() => {
window.__slidesOverflow = (box) => {
  const r = box.getBoundingClientRect();
  let top = r.top, bottom = r.bottom, left = r.left, right = r.right;
  for (const el of box.querySelectorAll('*')) {
    const c = el.getBoundingClientRect();
    if (!c.width && !c.height) continue;
    top = Math.min(top, c.top); bottom = Math.max(bottom, c.bottom);
    left = Math.min(left, c.left); right = Math.max(right, c.right);
  }
  return Math.max(r.top - top, bottom - r.bottom, r.left - left, right - r.right,
                  box.scrollWidth - box.clientWidth, 0);
};
return true;
}"""

# Every [data-fit] box of the page that overflows: [slide id, slot, item, px].
CHECK_JS = """() => {
  const out = [];
  for (const box of document.querySelectorAll('[data-fit]')) {
    const px = window.__slidesOverflow(box);
    if (px <= 0.5) continue;
    const slide = box.closest('section.slide');
    const slot = box.closest('[data-slot]');
    let item = null;
    if (slot && slot !== box) item = [...slot.querySelectorAll('[data-fit]')].indexOf(box) + 1;
    out.push([slide ? slide.dataset.slideId : null, slot ? slot.dataset.slot : null, item,
              Math.round(px * 10) / 10]);
  }
  return out;
}"""


def overflows(page: Any) -> list[tuple[str | None, str | None, int | None, float]]:
    """The boxes of the loaded page that overflow: slide id, slot, item (from 1, in a
    slot of rows) and by how many px."""
    page.evaluate(OVERFLOW_JS)
    return [tuple(row) for row in page.evaluate(CHECK_JS)]  # type: ignore[misc]
