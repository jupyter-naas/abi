"""A deck rendered for the render check reaches nothing but itself (#2205).

Decks are written by people and agents, and the server renders them. A page must not
reach the server's network (its services answer on it) nor read its files. Each test
runs a canary HTTP server that records every request, shows a document that tries
every way to reach it (pictures, stylesheets, @import, fonts, CSS url() and
image-set(), prefetch and preload links, frames, objects, media, SVG, a base URL, a
meta refresh, scripts, fetch, XHR, WebSocket, beacons, a form), and checks the server
was asked nothing, no script ran and no file was read.

Skipped without Chromium, unless SLIDES_REQUIRE_CHROMIUM is set (CI)."""

from __future__ import annotations

import http.server
import os
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from naas_abi.apps.nexus.slides.browser import (
    DECK_URL,
    REQUIRE_ENV,
    SEALED_POLICY,
    BrowserUnavailable,
    browser_env,
    browser_user,
    launch,
    open_document,
    sandboxed,
    sealed_context,
)
from naas_abi.apps.nexus.slides.render import RenderOptions
from naas_abi.apps.nexus.slides.render_check import RenderCache, RenderCheck
from naas_abi.apps.nexus.slides.tests.render_support import chromium_pool


@dataclass
class Canary:
    url: str
    marker: str
    secret: Path
    requests: list[str] = field(default_factory=list)


@pytest.fixture
def canary(tmp_path: Path) -> Iterator[Canary]:
    marker = f"CANARY-{uuid.uuid4().hex}"
    secret = tmp_path / "server.env"
    secret.write_text(f"SECRET={marker}", encoding="utf-8")
    seen: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def _answer(self) -> None:
            seen.append(f"{self.command} {self.path}")
            body = marker.encode()
            self.send_response(200)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = do_HEAD = do_OPTIONS = _answer

        def log_message(self, *_args: Any) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield Canary(
            f"http://127.0.0.1:{server.server_address[1]}", marker, secret, seen
        )
    finally:
        server.shutdown()
        server.server_close()


def hostile_document(canary: Canary) -> str:
    """Every way a document can ask for something, pointed at the canary."""
    u = canary.url
    local = u.replace("127.0.0.1", "localhost")
    file_url = canary.secret.as_uri()
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>sealed</title>
<base href="{u}/base/">
<meta http-equiv="refresh" content="0;url={u}/refresh">
<link rel="stylesheet" href="{u}/link.css">
<link rel="prefetch" href="{u}/prefetch">
<link rel="preload" as="image" href="{u}/preload.png">
<link rel="preload" as="font" type="font/woff2" crossorigin href="{u}/preload.woff2">
<link rel="modulepreload" href="{u}/module.js">
<link rel="dns-prefetch" href="{u}/">
<link rel="preconnect" href="{u}/">
<link rel="icon" href="{u}/favicon.ico">
<link rel="manifest" href="{u}/manifest.json">
<style>
@import url("{u}/import.css");
@font-face {{ font-family: Canary; src: url("{u}/font.woff2") format("woff2"); }}
.bg {{ background: url("{u}/background.png"); width: 40px; height: 40px; }}
.set {{ background-image: image-set(url("{u}/set.png") 1x); width: 40px; height: 40px; }}
.font {{ font-family: Canary; }}
.cursor {{ cursor: url("{u}/cursor.png"), auto; }}
.mask {{ mask-image: url("{u}/mask.png"); width: 40px; height: 40px; }}
.list {{ list-style-image: url("{u}/bullet.png"); }}
.border {{ border: 8px solid; border-image: url("{u}/border.png") 30; }}
</style>
<script src="{u}/script.js"></script>
</head><body background="{u}/body.png">
<main class="deck"><section class="slide" data-slide-id="s1" data-layout="cover">
<h1 class="font">Cover</h1>
<p id="probe">untouched</p>
<img src="{u}/img.png" alt="">
<img src="{local}/localhost.png" alt="">
<img src="relative.png" alt="">
<img srcset="{u}/srcset.png 2x" alt="">
<picture><source srcset="{u}/source.png"><img src="{u}/picture.png" alt=""></picture>
<div class="bg"></div><div class="set"></div><div class="cursor">x</div>
<div class="mask"></div><ul class="list"><li>x</li></ul><div class="border">x</div>
<svg width="40" height="40"><image href="{u}/svg.png" width="40" height="40"/></svg>
<iframe src="{u}/frame"></iframe>
<iframe src="{file_url}"></iframe>
<object data="{u}/object"></object>
<embed src="{u}/embed">
<video poster="{u}/poster.png" src="{u}/video.mp4"></video>
<audio src="{u}/audio.mp3" autoplay></audio>
<input type="image" src="{u}/input.png" alt="">
<table background="{u}/table.png"><tr><td>x</td></tr></table>
<a href="{u}/link" ping="{u}/ping">a link</a>
<form id="form" action="{u}/form" method="post"><input name="x" value="y"></form>
</section></main>
<script>
  document.title = "script ran";
  document.getElementById("probe").textContent = "script ran";
  fetch("{u}/fetch").then((r) => r.text()).then((t) => {{ document.body.dataset.fetched = t; }});
  const x = new XMLHttpRequest(); x.open("GET", "{file_url}"); x.send();
  try {{ new WebSocket("{u.replace("http", "ws")}/socket"); }} catch (e) {{}}
  try {{ navigator.sendBeacon("{u}/beacon", "x"); }} catch (e) {{}}
  document.getElementById("form").submit();
</script>
</body></html>"""


PROBE = """() => ({
  title: document.title,
  probe: document.getElementById('probe').textContent,
  fetched: document.body.dataset.fetched || null,
  text: document.documentElement.outerHTML,
  url: location.href,
})"""


def _assert_sealed(canary: Canary, seen: dict[str, Any]) -> None:
    assert canary.requests == []
    assert seen["title"] == "sealed" and seen["probe"] == "untouched"
    assert seen["fetched"] is None
    assert seen["url"] == DECK_URL
    assert canary.marker not in str(seen)


@pytest.fixture(scope="module")
def pool() -> Iterator[Any]:
    yield from chromium_pool()


def test_the_pool_shows_a_hostile_document_without_reaching_anything(
    pool: Any, canary: Canary
) -> None:
    seen = pool.evaluate(hostile_document(canary), PROBE)
    time.sleep(0.5)  # whatever was asked would have arrived
    _assert_sealed(canary, seen)


def test_a_sealed_page_left_open_still_reaches_nothing(canary: Canary) -> None:
    """The page stays open a second: prefetches, refreshes and timers had their time."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        pytest.skip(f"playwright is not installed: {error}")
    with sync_playwright() as playwright:
        try:
            browser = launch(playwright)
        except BrowserUnavailable as error:
            if os.environ.get(REQUIRE_ENV):
                raise
            pytest.skip(f"no Chromium: {error}")
        try:
            context = sealed_context(browser, document=hostile_document(canary))
            page = open_document(context)
            page.wait_for_timeout(1000)
            seen = page.evaluate(PROBE)
            frames = [frame.url for frame in page.frames[1:]]
        finally:
            browser.close()
    _assert_sealed(canary, seen)
    assert not any(url.startswith(("file:", canary.url)) for url in frames)


def test_a_deck_cannot_reach_a_url_through_its_values(
    pool: Any, canary: Canary
) -> None:
    """Even a resolver that hands the render a URL as a picture's source (a bug) and
    links in the text reach nothing: the render check measures the deck, sealed."""
    deck = {
        "version": 1,
        "theme": "default",
        "slides": [
            {
                "id": "s1",
                "layout": "cover-image",
                "slots": {
                    "title": f"See [the canary]({canary.url}/markdown-link)",
                    "picture": {"src": f"{canary.url}/picture.png", "alt": "A picture"},
                },
            },
            {
                "id": "s2",
                "layout": "text-picture",
                "slots": {
                    "title": "A picture",
                    "body": f"Read [this]({canary.url}/body-link).",
                    "picture": {"src": f"{canary.url}/second.png", "alt": "Another"},
                },
            },
        ],
    }
    check = RenderCheck(
        "default",
        browser=pool,
        cache=RenderCache(),
        assets=lambda src: src,
        options=RenderOptions(confidentiality="Confidential"),
    )
    report = check.check(deck)
    time.sleep(0.5)
    assert canary.requests == []
    # The pictures never loaded: the check says so instead of saving a broken deck.
    assert [(v.slide, v.rule) for v in report.violations] == [
        ("s1", "image-resolution"),
        ("s2", "image-resolution"),
    ]


def test_the_browser_sees_none_of_the_server_secrets() -> None:
    server = {
        "PATH": "/usr/bin",
        "HOME": "/app",
        "LANG": "C.UTF-8",
        "NATS_ENGINE_PASSWORD": "nats-secret",
        "POSTGRES_PASSWORD": "db-secret",
        "OPENAI_API_KEY": "llm-secret",
    }
    assert browser_env(server) == {
        "PATH": "/usr/bin",
        "HOME": "/app",
        "LANG": "C.UTF-8",
    }


def test_the_policy_allows_nothing_from_outside_the_document() -> None:
    directives = dict(
        part.strip().split(" ", 1) for part in SEALED_POLICY.split(";") if part.strip()
    )
    assert directives["default-src"] == "'none'"
    assert directives["img-src"] == "data:" and directives["font-src"] == "data:"
    assert (
        directives["script-src"] == "'none'" and directives["connect-src"] == "'none'"
    )


def test_the_sandbox_is_on_unless_it_cannot_be() -> None:
    assert sandboxed({"SLIDES_CHROMIUM_SANDBOX": "1"}) is True
    assert sandboxed({"SLIDES_CHROMIUM_SANDBOX": "0"}) is False
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        assert sandboxed({}) is True


def _descendants(root: int) -> list[dict[str, Any]]:
    """The processes under ``root``: uid, ``--type`` and PID namespaces (``NSpid``).
    Chromium rewrites its command line into one string, hence the search."""
    import re

    table: dict[int, tuple[int, dict[str, str], str]] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            stat = Path(f"/proc/{entry}/stat").read_text()
            status = dict(
                line.split(":", 1)
                for line in Path(f"/proc/{entry}/status").read_text().splitlines()
                if ":" in line
            )
            command = Path(f"/proc/{entry}/cmdline").read_bytes().replace(b"\0", b" ")
        except OSError:
            continue
        parent = int(stat.rsplit(")", 1)[1].split()[1])
        table[int(entry)] = (parent, status, command.decode(errors="replace"))
    found, frontier = [], [root]
    while frontier:
        parent = frontier.pop()
        for pid, (ppid, status, command) in table.items():
            if ppid != parent:
                continue
            kind = re.search(r"--type=(\S+)", command)
            found.append(
                {
                    "uid": int(status["Uid"].split()[0]),
                    "chromium": "chrome" in command.split(" ", 1)[0],
                    "type": kind.group(1) if kind else "browser",
                    "namespaces": len(status.get("NSpid", "").split()),
                }
            )
            frontier.append(pid)
    return found


@pytest.mark.skipif(
    browser_user() is None,
    reason="runs as root with the image's user chromium (the Nexus API image)",
)
def test_as_root_every_chromium_process_runs_as_the_user_chromium() -> None:
    """In the image: the API is root, its browser is not (#2201). In its sandbox
    when the container allows user namespaces (each renderer in its own PID
    namespace), else without, logged."""
    import pwd
    import subprocess

    from playwright.sync_api import sync_playwright

    entry = pwd.getpwnam(browser_user() or "")
    with sync_playwright() as playwright:
        browser = launch(playwright)
        try:
            page = open_document(sealed_context(browser, document="<p>sealed</p>"))
            assert page.evaluate("() => document.body.innerText") == "sealed"
            processes = [p for p in _descendants(os.getpid()) if p["chromium"]]
        finally:
            browser.close()
    assert processes and {p["uid"] for p in processes} == {entry.pw_uid}
    renderers = [p for p in processes if p["type"] == "renderer"]
    assert renderers
    # A renderer sandboxed in user namespaces has a PID namespace of its own.
    allowed = (
        subprocess.run(
            [
                "setpriv",
                f"--reuid={entry.pw_uid}",
                f"--regid={entry.pw_gid}",
                "--clear-groups",
                "unshare",
                "--user",
                "true",
            ],
            check=False,
            capture_output=True,
        ).returncode
        == 0
    )
    assert [p["namespaces"] > 1 for p in renderers] == [allowed] * len(renderers)
