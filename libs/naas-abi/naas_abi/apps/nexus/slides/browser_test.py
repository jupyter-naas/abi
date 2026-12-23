"""How Chromium is launched (#2201): as root, as the image's user ``chromium`` and in
its sandbox, or not at all; never as root when that user exists. No browser needed:
the process's uid, the user and the script are stubbed, and so is Playwright."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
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

    def configure(*, euid: int, user: bool, script: bool = True) -> None:
        monkeypatch.setattr(browser, "_euid", lambda: euid)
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


def test_not_root_a_host_that_cannot_sandbox_is_refused(host: Any) -> None:
    """As before: a browser that only starts without the sandbox is closed and the
    launch refused, with the ways out."""
    host(euid=1000, user=False)
    unsandboxed = FakeBrowser()
    chromium = FakeChromium(RuntimeError("No usable sandbox!"), unsandboxed)
    with pytest.raises(BrowserUnavailable, match="not in its sandbox"):
        launch(_playwright(chromium))
    assert unsandboxed.closed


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
