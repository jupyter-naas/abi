"""How Chromium is launched (#2201): as root, as the image's user ``chromium`` and in
its sandbox, or not at all; never as root when that user exists. No browser needed:
the process's uid, the user and the script are stubbed, and so is Playwright."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from naas_abi.apps.nexus.slides import browser
from naas_abi.apps.nexus.slides.browser import (
    AS_USER,
    BROWSER_USER,
    TARGET_ENV,
    BrowserUnavailable,
    browser_user,
    launch,
    launch_options,
    sandboxed,
)

SCRIPT = browser.AS_USER_SOURCE


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> Any:
    """``host(euid=, user=, script=)``: the process's uid, whether the user
    ``chromium`` exists and whether ``slides-chromium`` is executable."""
    monkeypatch.delenv(browser.SANDBOX_ENV, raising=False)
    monkeypatch.delenv(browser.CHROMIUM_ENV, raising=False)
    monkeypatch.setattr(browser, "chromium_executable", lambda: None)

    def configure(
        *, euid: int, user: bool, script: bool = True, userns: bool | None = True
    ) -> None:
        monkeypatch.setattr(browser, "_euid", lambda: euid)
        monkeypatch.setattr(browser, "user_namespaces", lambda: userns)
        monkeypatch.setattr(browser, "_process_user", lambda: "abi")
        monkeypatch.setattr(browser, "_user_exists", lambda name: user)
        real_access = os.access
        monkeypatch.setattr(
            browser.os,
            "access",
            lambda path, mode: script if path == AS_USER else real_access(path, mode),
        )

    return configure


def test_as_root_with_the_user_chromium_runs_as_it_in_its_sandbox(host: Any) -> None:
    host(euid=0, user=True)
    assert browser_user() == BROWSER_USER
    assert sandboxed({}) is True
    options = launch_options()
    assert options["executable_path"] == AS_USER
    assert options["chromium_sandbox"] is True
    # slides-chromium runs the image's headless shell: no target to name.
    assert TARGET_ENV not in options["env"]


def test_the_browser_it_runs_is_the_configured_one(
    host: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    host(euid=0, user=True)
    monkeypatch.setattr(browser, "chromium_executable", lambda: "/opt/chrome/chrome")
    options = launch_options()
    assert options["executable_path"] == AS_USER
    assert options["env"][TARGET_ENV] == "/opt/chrome/chrome"


def test_as_root_with_the_user_but_no_script_it_is_never_started(host: Any) -> None:
    host(euid=0, user=True, script=False)
    with pytest.raises(BrowserUnavailable, match="never started as root"):
        launch_options()


def test_as_root_without_the_user_it_runs_as_today_without_the_sandbox(
    host: Any,
) -> None:
    """A developer's container running as root: Chromium cannot sandbox, logged at
    the pool's start."""
    host(euid=0, user=False)
    assert browser_user() is None
    assert sandboxed({}) is False
    options = launch_options()
    assert options["executable_path"] is None
    assert options["chromium_sandbox"] is False


def test_not_root_nothing_changes(host: Any) -> None:
    host(euid=1000, user=True)
    assert browser_user() is None
    assert sandboxed({}) is True
    options = launch_options()
    assert options["executable_path"] is None
    assert options["chromium_sandbox"] is True


def test_the_development_opt_out_turns_the_sandbox_off_but_not_the_user(
    host: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    host(euid=0, user=True)
    monkeypatch.setenv(browser.SANDBOX_ENV, "0")
    options = launch_options()
    assert options["executable_path"] == AS_USER
    assert options["chromium_sandbox"] is False


class FakeChromium:
    """``playwright.chromium``: ``launch`` answers by its ``chromium_sandbox``."""

    def __init__(self, sandboxed: Any, unsandboxed: Any) -> None:
        self.answers = {True: sandboxed, False: unsandboxed}
        self.launches: list[dict[str, Any]] = []

    def launch(self, **options: Any) -> Any:
        self.launches.append(options)
        answer = self.answers[options["chromium_sandbox"]]
        if isinstance(answer, Exception):
            raise answer
        return answer


class FakeBrowser:
    closed = False

    def close(self) -> None:
        self.closed = True


def _playwright(chromium: FakeChromium) -> Any:
    return type("Playwright", (), {"chromium": chromium})()


def test_as_the_user_a_container_without_user_namespaces_runs_it_unsandboxed_logged(
    host: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """Docker's default seccomp profile forbids user namespaces: the browser runs
    as chromium without its sandbox, and says so; never as root."""
    host(euid=0, user=True)
    unsandboxed = FakeBrowser()
    chromium = FakeChromium(
        RuntimeError("Browser closed.\n[err] FATAL:zygote_host No usable sandbox!"),
        unsandboxed,
    )
    with caplog.at_level(logging.WARNING):
        assert launch(_playwright(chromium)) is unsandboxed
    assert [o["executable_path"] for o in chromium.launches] == [AS_USER, AS_USER]
    assert "runs as the user chromium, but without its sandbox" in caplog.text
    assert "No usable sandbox!" in caplog.text
    # It names the way out, the profile shipped next to this module (#2281).
    assert "chromium-seccomp.json" in caplog.text
    assert (SCRIPT.parent / "chromium-seccomp.json").is_file()


def test_as_the_user_when_dropping_fails_it_is_refused(host: Any) -> None:
    host(euid=0, user=True)
    failed = RuntimeError(
        "Browser closed.\n[pid=1][err] slides-chromium: no user chromium"
    )
    chromium = FakeChromium(failed, failed)
    with pytest.raises(BrowserUnavailable) as refused:
        launch(_playwright(chromium))
    assert "never started as root" in str(refused.value)
    assert "slides-chromium: no user chromium" in str(refused.value)
    assert all(o["executable_path"] == AS_USER for o in chromium.launches)


@pytest.mark.parametrize("userns", [True, None])
def test_not_root_a_host_that_allows_user_namespaces_and_cannot_sandbox_is_refused(
    host: Any, userns: bool | None
) -> None:
    """User namespaces allowed (or nothing could tell), and still no sandbox: the
    browser that only starts without it is closed and the launch refused."""
    host(euid=1000, user=False, userns=userns)
    unsandboxed = FakeBrowser()
    chromium = FakeChromium(RuntimeError("No usable sandbox!"), unsandboxed)
    with pytest.raises(BrowserUnavailable, match="not in its sandbox"):
        launch(_playwright(chromium))
    assert unsandboxed.closed


def test_not_root_without_user_namespaces_it_runs_unsandboxed_logged(
    host: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """An API running as its own user (Dockerfile.linux.x86_64, user abi) in a
    container that forbids user namespaces: as for root through slides-chromium, the
    browser runs without its sandbox, as that user, sealed and logged; no 503."""
    host(euid=1001, user=False, userns=False)
    unsandboxed = FakeBrowser()
    chromium = FakeChromium(
        RuntimeError("Browser closed.\n[err] FATAL:zygote_host No usable sandbox!"),
        unsandboxed,
    )
    with caplog.at_level(logging.WARNING):
        assert launch(_playwright(chromium)) is unsandboxed
    assert [o["chromium_sandbox"] for o in chromium.launches] == [True, False]
    assert [o["executable_path"] for o in chromium.launches] == [None, None]
    assert all(o["proxy"] == browser.DEAD_PROXY for o in chromium.launches)
    assert not unsandboxed.closed
    assert "runs as the user abi, but without its sandbox" in caplog.text


def test_not_root_without_user_namespaces_a_sandbox_that_starts_is_kept(
    host: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """The sandbox is tried first: a Chrome with its setuid sandbox needs no user
    namespace, and nothing is logged."""
    host(euid=1001, user=False, userns=False)
    sandboxed_browser = FakeBrowser()
    chromium = FakeChromium(sandboxed_browser, FakeBrowser())
    with caplog.at_level(logging.WARNING):
        assert launch(_playwright(chromium)) is sandboxed_browser
    assert [o["chromium_sandbox"] for o in chromium.launches] == [True]
    assert "without its sandbox" not in caplog.text


def test_not_root_the_development_opt_out_launches_without_the_sandbox_at_once(
    host: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    host(euid=1001, user=False, userns=True)
    monkeypatch.setenv(browser.SANDBOX_ENV, "0")
    unsandboxed = FakeBrowser()
    chromium = FakeChromium(AssertionError("never tried"), unsandboxed)
    assert launch(_playwright(chromium)) is unsandboxed
    assert [o["chromium_sandbox"] for o in chromium.launches] == [False]


def test_not_root_a_browser_that_does_not_start_at_all_is_refused(host: Any) -> None:
    host(euid=1001, user=False, userns=False)
    missing = RuntimeError("Executable doesn't exist at /ms-playwright/chrome")
    chromium = FakeChromium(missing, missing)
    with pytest.raises(BrowserUnavailable, match="Executable doesn't exist"):
        launch(_playwright(chromium))


# -- user_namespaces: the kernel's switches, then a probe, once -------------------


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """``probe(switches=, command=, exit=)``: the switch files' values, the probe
    found (or None) and its exit code; returns the commands run."""
    ran: list[list[str]] = []

    def configure(
        *,
        switches: tuple[str | None, ...] = ("1", "15000"),
        command: list[str] | None = None,
        exit: int = 0,
    ) -> list[list[str]]:
        paths = []
        for index, value in enumerate(switches):
            path = tmp_path / f"switch{index}"
            if value is not None:
                path.write_text(f"{value}\n")
            paths.append(str(path))
        monkeypatch.setattr(browser, "USERNS_SWITCHES", tuple(paths))
        found = ["unshare", "--user", "--map-root-user", "true"]
        monkeypatch.setattr(
            browser, "_userns_probe", lambda: found if command is None else command
        )

        def run(args: list[str], **_: Any) -> Any:
            ran.append(list(args))
            return subprocess.CompletedProcess(args, exit)

        monkeypatch.setattr(browser.subprocess, "run", run)
        browser.user_namespaces.cache_clear()
        return ran

    yield configure
    browser.user_namespaces.cache_clear()


def test_user_namespaces_off_by_a_kernel_switch_is_no_without_a_probe(
    probe: Any,
) -> None:
    ran = probe(switches=("0", "15000"))
    assert browser.user_namespaces() is False
    ran = probe(switches=(None, "0"))
    assert browser.user_namespaces() is False
    assert ran == []


def test_user_namespaces_are_what_the_probe_says_once(probe: Any) -> None:
    ran = probe(exit=0)
    assert browser.user_namespaces() is True
    assert browser.user_namespaces() is True
    assert ran == [["unshare", "--user", "--map-root-user", "true"]]

    probe(exit=1)  # a seccomp profile or AppArmor refuses it
    assert browser.user_namespaces() is False


def test_user_namespaces_unknown_without_a_probe(
    probe: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    probe()
    monkeypatch.setattr(browser, "_userns_probe", lambda: None)
    browser.user_namespaces.cache_clear()
    assert browser.user_namespaces() is None


def test_the_probe_is_unshare_else_this_python(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser.shutil, "which", lambda name: "/usr/bin/unshare")
    assert browser._userns_probe() == [
        "/usr/bin/unshare",
        "--user",
        "--map-root-user",
        "true",
    ]
    monkeypatch.setattr(browser.shutil, "which", lambda name: None)
    if hasattr(os, "unshare"):
        command = browser._userns_probe()
        assert command is not None and command[:3] == [sys.executable, "-I", "-c"]
        compile(command[3], "<probe>", "exec")


# -- slides-chromium itself, as any user (the drop itself needs root: the image) -----


def _run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(SCRIPT), *args],
        check=False,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **env},
        capture_output=True,
        text=True,
        timeout=30,
    )


needs_sh = pytest.mark.skipif(
    shutil.which("sh") is None or os.name != "posix", reason="POSIX shell only"
)


@needs_sh
def test_the_script_is_valid_and_executable() -> None:
    assert os.access(SCRIPT, os.X_OK)
    subprocess.run(["sh", "-n", str(SCRIPT)], check=True)


@needs_sh
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0, reason="checks a non-root run"
)
def test_the_script_never_starts_the_browser_unless_it_can_drop_from_root(
    tmp_path: Path,
) -> None:
    ran = tmp_path / "ran"
    target = tmp_path / "chrome"
    target.write_text(f"#!/bin/sh\ntouch {ran}\n")
    target.chmod(0o755)
    (tmp_path / "profile").mkdir()
    result = _run(
        {TARGET_ENV: str(target), "TMPDIR": str(tmp_path)},
        f"--user-data-dir={tmp_path}/profile",
    )
    assert result.returncode != 0
    assert "slides-chromium: runs as root only" in result.stderr
    assert not ran.exists()


@pytest.fixture
def temporary(tmp_path: Path) -> Path:
    """A temporary folder holding Playwright's profile, ``profile``, and a symlink
    to a directory outside it, ``link``."""
    folder = tmp_path / "tmp"
    (folder / "profile" / "nested").mkdir(parents=True)
    (tmp_path / "elsewhere").mkdir()
    (folder / "link").symlink_to(tmp_path / "elsewhere")
    return folder


@needs_sh
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0, reason="checks a non-root run"
)
@pytest.mark.parametrize(
    ("profiles", "refusal"),
    [
        (["{tmp}/.."], "has a . or .. in its path"),
        (["{tmp}/profile/.."], "has a . or .. in its path"),
        (["{tmp}/./profile"], "has a . or .. in its path"),
        (["."], "has a . or .. in its path"),
        ([".."], "has a . or .. in its path"),
        (["{tmp}"], "is not in"),
        (["{tmp}/"], "is not in"),
        (["{tmp}/profile/nested"], "is not in"),
        (["{root}/elsewhere"], "is not in"),
        (["{tmp}/link"], "no profile directory"),
        (["{tmp}/missing"], "no profile directory"),
        ([""], "an empty --user-data-dir"),
        (["{tmp}/profile", "{tmp}/profile"], "more than one --user-data-dir"),
        ([], "no --user-data-dir to run in"),
    ],
)
def test_the_script_gives_away_playwrights_profile_and_nothing_else(
    temporary: Path, profiles: list[str], refusal: str
) -> None:
    """The profile is checked before anything else, so these run as any user: the
    one directory Playwright made right in the temporary folder, never the folder
    itself, its parent, a path through ``.`` or ``..``, or a symlink."""
    arguments = [
        "--user-data-dir=" + profile.format(tmp=temporary, root=temporary.parent)
        for profile in profiles
    ]
    result = _run({"TMPDIR": str(temporary)}, "--headless", *arguments)
    assert result.returncode != 0
    assert result.stderr.startswith("slides-chromium: ")
    assert refusal in result.stderr
    assert "runs as root only" not in result.stderr


@needs_sh
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0, reason="checks a non-root run"
)
def test_the_script_takes_the_profile_through_a_linked_temporary_folder(
    temporary: Path,
) -> None:
    """A temporary folder reached through a symlink is the folder it resolves to:
    the profile passes the check, and only the drop from root stops a non-root run."""
    linked = temporary.parent / "linked-tmp"
    linked.symlink_to(temporary)
    for folder in (temporary, linked):
        result = _run({"TMPDIR": f"{folder}/"}, f"--user-data-dir={folder}/profile")
        assert result.returncode != 0
        assert "slides-chromium: runs as root only" in result.stderr, result.stderr
