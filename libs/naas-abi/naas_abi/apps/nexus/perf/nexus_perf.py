# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx>=0.27"]
# ///
"""Nexus API load test: virtual users signed in, navigating features, measured.

Read-only by design: a scenario may only GET (sign-in is the one exception, and it
runs before the measured window). See README.md next to this file.

    uv run nexus_perf.py signin                     # sign the users in once, cache their sessions
    uv run nexus_perf.py load --users 150 --duration 300
    uv run nexus_perf.py load --ramp 10,25,50,100,150,200 --stage-seconds 60
    uv run nexus_perf.py compare before.json after.json
    uv run nexus_perf.py users-yaml --count 150 --workspace demo --organization acme
"""

from __future__ import annotations

import argparse
import asyncio
import email
import email.policy
import json
import os
import random
import re
import shlex
import socket
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urljoin, urlsplit

import httpx

HERE = Path(__file__).resolve().parent
DEFAULT_SCENARIO = HERE / "scenario.json"
DEFAULT_OUT = HERE / "results"
DEFAULT_SESSIONS = Path.home() / ".cache" / "nexus-perf" / "sessions.json"
SESSION_COOKIE = "nexus_session"
CODE_PATTERN = re.compile(r"sign-in code is:\s*(\d{4,10})", re.IGNORECASE)
# Above this many virtual users the run saturates a stack: it must be asked for.
SAFE_USERS = 2
ALLOW_ENV = "NEXUS_PERF_ALLOW_LOAD"


class PerfError(Exception):
    """A configuration or environment problem the operator must fix."""


class SignInError(PerfError):
    """A sign-in that did not end with a Nexus session."""


class RateLimitedError(SignInError):
    """The identity provider refused for now (HTTP 429)."""

    def __init__(self, retry_after: float) -> None:
        super().__init__(f"rate limited, retry after {retry_after:.0f} s")
        self.retry_after = retry_after


# -- configuration (environment) --------------------------------------------------------------


def env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def read_list(value: str | None) -> list[str]:
    """``a,b,c`` or ``@path`` (one per line, ``#`` comments)."""
    if not value:
        return []
    if value.startswith("@"):
        lines = Path(value[1:]).expanduser().read_text().splitlines()
    else:
        lines = value.split(",")
    return [
        line.strip()
        for line in lines
        if line.strip() and not line.strip().startswith("#")
    ]


def api_url() -> str:
    url = env("NEXUS_API_URL")
    if not url:
        raise PerfError(
            "Set NEXUS_API_URL, the API's base URL (e.g. https://api.example.org)"
        )
    return url.rstrip("/")


def tls_verify() -> bool | str:
    bundle = env("NEXUS_PERF_CA_BUNDLE")
    if bundle:
        return bundle
    return env("NEXUS_PERF_INSECURE", "0") not in ("1", "true", "yes")


_getaddrinfo = socket.getaddrinfo


def _loopback_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
    # anyio passes the IDNA-encoded name (bytes).
    name = host.decode("ascii", "replace") if isinstance(host, bytes) else host
    if isinstance(name, str) and name.lower().rstrip(".").endswith(".localhost"):
        host = "127.0.0.1"
    return _getaddrinfo(host, *args, **kwargs)


def resolve_localhost_names() -> None:
    """``*.localhost`` is the loopback (RFC 6761), as browsers and curl resolve it;
    the system resolver often does not (``api.localhost`` of a local stack)."""
    socket.getaddrinfo = _loopback_getaddrinfo


def new_client(**kwargs: Any) -> httpx.AsyncClient:
    timeout = float(env("NEXUS_PERF_TIMEOUT", "30") or 30)
    return httpx.AsyncClient(
        verify=tls_verify(),
        timeout=httpx.Timeout(timeout),
        follow_redirects=False,
        headers={"User-Agent": "nexus-perf/1", "Accept": "application/json"},
        **kwargs,
    )


# -- sign-in codes ---------------------------------------------------------------------------


class CodeSource:
    """Where the identity provider's sign-in code for an address can be read."""

    async def code(self, address: str, since: float) -> str | None:  # pragma: no cover
        raise NotImplementedError

    async def wait(self, address: str, since: float, timeout: float = 60.0) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            found = await self.code(address, since)
            if found:
                return found
            await asyncio.sleep(0.5)
        raise SignInError(f"no sign-in code reached {address} within {timeout:.0f} s")


def code_in(text: str) -> str | None:
    match = CODE_PATTERN.search(text)
    return match.group(1) if match else None


class MailpitCodes(CodeSource):
    """A Mailpit catcher's API (``mailpit:http://localhost:8025``)."""

    def __init__(self, base: str, client: httpx.AsyncClient | None = None) -> None:
        self.base = base.rstrip("/")
        self.client = client or httpx.AsyncClient(timeout=10)

    async def code(self, address: str, since: float) -> str | None:
        found = await self.client.get(
            f"{self.base}/api/v1/search",
            params={"query": f'to:"{address}"', "limit": 5},
        )
        found.raise_for_status()
        for message in found.json().get("messages", []):
            created = datetime.fromisoformat(message["Created"])
            if created.timestamp() + 1 < since:
                continue
            body = await self.client.get(f"{self.base}/api/v1/message/{message['ID']}")
            body.raise_for_status()
            code = code_in(body.json().get("Text", ""))
            if code:
                return code
        return None


class DirectoryCodes(CodeSource):
    """The ``filesystem`` email adapter's directory: ``<epoch ms>-<id>.eml`` files."""

    def __init__(self, directory: str) -> None:
        self.directory = Path(directory).expanduser()

    async def code(self, address: str, since: float) -> str | None:
        if not self.directory.is_dir():
            return None
        wanted = address.lower()
        names = sorted(
            (p for p in self.directory.iterdir() if re.match(r"^\d+-.+\.eml$", p.name)),
            reverse=True,
        )
        for path in names:
            if int(path.name.split("-", 1)[0]) / 1000 + 1 < since:
                break
            message = email.message_from_bytes(
                path.read_bytes(), policy=email.policy.default
            )
            if wanted not in str(message.get("To", "")).lower():
                continue
            part = message.get_body(preferencelist=("plain", "html"))
            code = code_in(part.get_content() if part is not None else "")
            if code:
                return code
        return None


class CommandCodes(CodeSource):
    """A command that prints the code, ``{email}`` replaced (``abi dev code --email {email}``)."""

    def __init__(self, command: str) -> None:
        self.command = command

    async def code(self, address: str, since: float) -> str | None:
        argv = [part.replace("{email}", address) for part in shlex.split(self.command)]
        done = await asyncio.to_thread(
            subprocess.run, argv, capture_output=True, text=True, check=False
        )
        if done.returncode != 0:
            return None
        match = re.search(r"\b(\d{4,10})\b", done.stdout)
        return match.group(1) if match else None


def code_source(spec: str | None) -> CodeSource:
    if not spec:
        raise PerfError(
            "Set NEXUS_PERF_CODE_SOURCE: mailpit:<url>, dir:<storage/email> or cmd:<command {email}>"
        )
    kind, _, rest = spec.partition(":")
    if kind == "mailpit":
        return MailpitCodes(rest)
    if kind == "dir":
        return DirectoryCodes(rest)
    if kind == "cmd":
        return CommandCodes(rest)
    raise PerfError(f"Unknown NEXUS_PERF_CODE_SOURCE kind {kind!r}")


# -- sign-in ---------------------------------------------------------------------------------

_HIDDEN = re.compile(r'<input[^>]*type="hidden"[^>]*>', re.IGNORECASE)
_ATTR = re.compile(r'(\w+)="([^"]*)"')
_FORM_ACTION = re.compile(r'<form[^>]*action="([^"]*)"', re.IGNORECASE)


def unescape(value: str) -> str:
    return (
        value.replace("&quot;", '"')
        .replace("&#x27;", "'")
        .replace("&#39;", "'")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&amp;", "&")
    )


def code_form(html: str) -> tuple[str, dict[str, str]] | None:
    """The code page's form: its action and hidden fields; None if this is not it."""
    if 'name="code"' not in html:
        return None
    action = _FORM_ACTION.search(html)
    fields: dict[str, str] = {}
    for tag in _HIDDEN.findall(html):
        attrs = dict(_ATTR.findall(tag))
        if "name" in attrs:
            fields[attrs["name"]] = unescape(attrs.get("value", ""))
    return (unescape(action.group(1)) if action else "", fields)


@dataclass
class Session:
    email: str
    cookies: list[dict[str, Any]]
    user_id: str | None = None
    signed_in_at: float = 0.0


def jar_cookies(
    client: httpx.AsyncClient, names: Iterable[str] = (SESSION_COOKIE,)
) -> list[dict[str, Any]]:
    """The client's cookies, in Playwright's ``addCookies`` shape."""
    wanted = set(names)
    out = []
    for cookie in client.cookies.jar:
        if cookie.name not in wanted:
            continue
        out.append(
            {
                "name": cookie.name,
                "value": cookie.value or "",
                "domain": cookie.domain.lstrip("."),
                "path": cookie.path or "/",
                "expires": float(cookie.expires) if cookie.expires else -1,
                "httpOnly": True,
                "secure": bool(cookie.secure),
                "sameSite": "Lax",
            }
        )
    return out


def load_cookies(client: httpx.AsyncClient, cookies: list[dict[str, Any]]) -> None:
    for cookie in cookies:
        client.cookies.set(
            cookie["name"],
            cookie["value"],
            domain=cookie["domain"],
            path=cookie["path"],
        )


async def sign_in(
    client: httpx.AsyncClient,
    base: str,
    address: str,
    codes: CodeSource,
    *,
    max_hops: int = 12,
) -> Session:
    """The browser's sign-in, without a browser: Nexus's OIDC login, the built-in
    provider's code page (the code read from ``codes``), the callback that sets the
    session cookie. Redirects are followed through Nexus's API (``/api/`` on ``base``)
    and its provider (``/idp/``, on any origin: locally Nexus is served on the web
    host, its provider stays on the API host); the first one elsewhere (the web
    app) ends the sign-in."""
    origin = urlsplit(base)
    since = time.time()
    response = await client.get(
        f"{base}/api/auth/oidc/login?{urlencode({'email': address, 'next': '/'})}"
    )
    for _ in range(max_hops):
        status = response.status_code
        if status == 429:
            raise RateLimitedError(
                float(response.headers.get("Retry-After", "60") or 60)
            )
        if status in (301, 302, 303, 307, 308):
            target = urljoin(
                str(response.request.url), response.headers.get("location", "")
            )
            parts = urlsplit(target)
            same = (parts.scheme, parts.netloc) == (origin.scheme, origin.netloc)
            provider = parts.path.startswith("/idp/")
            if not (provider or (same and parts.path.startswith("/api/"))):
                if "sso_error=" in parts.query:
                    raise SignInError(
                        f"{address}: Nexus refused the sign-in ({parts.query})"
                    )
                break  # back to the web app: done
            response = await client.get(target)
            continue
        form = code_form(response.text) if status in (200, 400) else None
        if form is None:
            raise SignInError(
                f"{address}: unexpected HTTP {status} at {response.request.url}"
            )
        if status == 400:
            raise SignInError(f"{address}: the provider refused the code")
        action, fields = form
        code = await codes.wait(address, since)
        target = (
            urljoin(str(response.request.url), action)
            if action
            else str(response.request.url)
        )
        response = await client.post(target, data={**fields, "code": code})
    else:
        raise SignInError(f"{address}: too many redirects")
    session = await client.get(f"{base}/api/auth/oidc/session")
    if session.status_code != 200:
        raise SignInError(
            f"{address}: no Nexus session after sign-in (HTTP {session.status_code})"
        )
    user = session.json().get("user") or {}
    return Session(address, jar_cookies(client), user.get("id"), time.time())


class SessionStore:
    """Signed-in sessions kept between runs (outside the repo, mode 600): a 150-user
    sign-in takes minutes under the provider's per-IP limits; a session lasts days."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self, base: str) -> dict[str, Session]:
        if not self.path.exists():
            return {}
        data = json.loads(self.path.read_text())
        if data.get("api_url") != base:
            return {}
        return {k: Session(**v) for k, v in data.get("sessions", {}).items()}

    def save(self, base: str, sessions: dict[str, Session]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "api_url": base,
            "sessions": {k: asdict(v) for k, v in sessions.items()},
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=1))
        tmp.chmod(0o600)
        tmp.replace(self.path)


async def session_alive(base: str, session: Session) -> bool:
    async with new_client() as client:
        load_cookies(client, session.cookies)
        response = await client.get(f"{base}/api/auth/oidc/session")
        return response.status_code == 200


async def sign_in_all(
    base: str,
    addresses: list[str],
    codes: CodeSource,
    store: SessionStore,
    *,
    concurrency: int = 2,
    attempts: int = 6,
    log: Callable[[str], None] = print,
) -> dict[str, Session]:
    """Every address signed in: a cached session that still answers is kept."""
    sessions = store.load(base)
    gate = asyncio.Semaphore(concurrency)
    lock = asyncio.Lock()

    async def one(address: str) -> None:
        cached = sessions.get(address)
        if cached is not None and await session_alive(base, cached):
            return
        async with gate:
            for attempt in range(attempts):
                try:
                    async with new_client() as client:
                        session = await sign_in(client, base, address, codes)
                except RateLimitedError as limited:
                    log(
                        f"{address}: {limited}; waiting (attempt {attempt + 1}/{attempts})"
                    )
                    await asyncio.sleep(min(limited.retry_after, 300))
                    continue
                async with lock:
                    sessions[address] = session
                    store.save(base, sessions)
                log(f"{address}: signed in")
                return
            raise SignInError(
                f"{address}: still rate limited after {attempts} attempts"
            )

    await asyncio.gather(*(one(a) for a in addresses))
    return {a: sessions[a] for a in addresses}


# -- scenario --------------------------------------------------------------------------------


@dataclass
class Call:
    name: str
    path: str
    # Where the list's item ids are: "items.*.id", "*.id"; a last part like
    # "{namespace}/{name}" makes one id of several fields.
    ids: str | None = None
    method: str = "GET"
    json: Any = None  # the body of a read-only POST (templated as the path)
    read_only: bool = False  # a POST that only reads (search, a SPARQL query)
    note: str | None = None
    feature: str | None = (
        None  # made only when the user has this feature (Search's scopes)
    )


@dataclass
class Feature:
    name: str
    weight: float
    list: list[Call]
    detail: list[Call] = field(default_factory=list)
    search: list[Call] = field(default_factory=list)
    then: list[Call] = field(
        default_factory=list
    )  # after the list, with one of its ids
    page: str | None = None
    detail_page: str | None = None


@dataclass
class Scenario:
    auth: bool
    boot: list[Call]  # once per user: the app's start
    every_page: list[Call]  # on each page: the shell's own calls
    features: list[Feature]
    search_terms: list[str]
    detail_ratio: float = 0.5
    search_ratio: float = 0.3


def _calls(items: list[dict[str, Any]] | None) -> list[Call]:
    calls = [Call(**item) for item in items or []]
    for call in calls:
        call.method = call.method.upper()
        if call.method == "GET" or (call.method == "POST" and call.read_only):
            continue
        raise PerfError(
            f"{call.name}: a scenario only reads (GET, or a POST marked read_only), not {call.method}"
        )
    return calls


def load_scenario(path: Path) -> Scenario:
    data = json.loads(path.read_text())
    features = [
        Feature(
            name=name,
            weight=float(spec.get("weight", 1)),
            list=_calls(spec.get("list")),
            detail=_calls(spec.get("detail")),
            search=_calls(spec.get("search")),
            then=_calls(spec.get("then")),
            page=spec.get("page"),
            detail_page=spec.get("detail_page"),
        )
        for name, spec in data.get("features", {}).items()
        if float(spec.get("weight", 1)) > 0
    ]
    return Scenario(
        auth=bool(data.get("auth", True)),
        boot=_calls(data.get("boot")),
        every_page=_calls(data.get("every_page")),
        features=features,
        search_terms=list(data.get("search_terms") or ["report"]),
        detail_ratio=float(data.get("detail_ratio", 0.5)),
        search_ratio=float(data.get("search_ratio", 0.3)),
    )


def pick_ids(payload: Any, spec: str) -> list[str]:
    """Ids found at ``spec`` (dots; ``*`` walks a list) in a JSON payload. A last part
    ``{a}/{b}`` joins fields of each item (``namespace/name``)."""
    parts = spec.split(".")
    composite = parts[-1] if parts[-1].startswith("{") else None
    nodes = [payload]
    for part in parts[:-1] if composite else parts:
        found: list[Any] = []
        for node in nodes:
            if part == "*" and isinstance(node, list):
                found.extend(node)
            elif isinstance(node, dict) and part in node:
                found.append(node[part])
        nodes = found
    if composite:
        keys = re.findall(r"\{(\w+)\}", composite)
        nodes = [
            re.sub(r"\{(\w+)\}", lambda m, n=n: str(n[m.group(1)]), composite)
            for n in nodes
            if isinstance(n, dict) and all(n.get(k) not in (None, "") for k in keys)
        ]
    return [str(n) for n in nodes if isinstance(n, (str, int)) and str(n)]


_PLACEHOLDER = re.compile(r"\{(\w+)(?:\.(\d+))?\}")


def fill(template: str, values: dict[str, str], *, quoted: bool = True) -> str:
    """``{ws}``, ``{id}``, ``{q}`` replaced; ``{id.0}`` is the id's first ``/`` part.
    In a URL the values are quoted (``/`` kept, but in ``{q}``)."""
    from urllib.parse import quote

    def sub(match: re.Match[str]) -> str:
        key, part = match.group(1), match.group(2)
        if key not in values:
            return match.group(0)
        value = values[key]
        if part is not None:
            pieces = value.split("/")
            value = pieces[int(part)] if int(part) < len(pieces) else ""
        if not quoted:
            return value
        return quote(value, safe="" if key == "q" else "/")

    return _PLACEHOLDER.sub(sub, template)


def fill_body(body: Any, values: dict[str, str]) -> Any:
    if isinstance(body, str):
        return fill(body, values, quoted=False)
    if isinstance(body, list):
        return [fill_body(item, values) for item in body]
    if isinstance(body, dict):
        return {k: fill_body(v, values) for k, v in body.items()}
    return body


def unfilled(call: Call, values: dict[str, str]) -> bool:
    """A call whose placeholders have no value (no id listed): it is not made."""
    text = call.path + (json.dumps(call.json) if call.json is not None else "")
    return any(m.group(1) not in values for m in _PLACEHOLDER.finditer(text))


# -- measurement -----------------------------------------------------------------------------


@dataclass
class Sample:
    t: float  # seconds since the run started
    stage: int
    name: str
    status: int  # 0: no response (timeout, connection error)
    ms: float
    bytes: int
    error: str | None = None

    @property
    def failed(self) -> bool:
        return self.status == 0 or self.status >= 400


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile; 0 for no values."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, min(len(ordered), int(-(-p * len(ordered) // 100))))
    return ordered[rank - 1]


@dataclass
class Stats:
    count: int
    errors: int
    rps: float
    p50: float
    p95: float
    p99: float
    max: float
    mean_bytes: float

    @property
    def error_rate(self) -> float:
        return 100.0 * self.errors / self.count if self.count else 0.0


def stats_of(samples: list[Sample], seconds: float) -> Stats:
    ms = [s.ms for s in samples]
    return Stats(
        count=len(samples),
        errors=sum(1 for s in samples if s.failed),
        rps=len(samples) / seconds if seconds > 0 else 0.0,
        p50=percentile(ms, 50),
        p95=percentile(ms, 95),
        p99=percentile(ms, 99),
        max=max(ms) if ms else 0.0,
        mean_bytes=statistics.fmean([s.bytes for s in samples]) if samples else 0.0,
    )


@dataclass
class Stage:
    users: int
    seconds: float


def parse_stages(
    ramp: str | None, users: int, duration: float, stage_seconds: float
) -> list[Stage]:
    if ramp:
        counts = [int(x) for x in ramp.split(",") if x.strip()]
        if not counts or any(c < 1 for c in counts) or counts != sorted(counts):
            raise PerfError(
                "--ramp is an increasing list of user counts, e.g. 10,25,50,100,150"
            )
        return [Stage(c, stage_seconds) for c in counts]
    return [Stage(users, duration)]


@dataclass
class RunContext:
    base: str
    scenario: Scenario
    workspace: str | None
    started: float = 0.0
    stage: int = 0
    samples: list[Sample] = field(default_factory=list)
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    think: tuple[float, float] = (1.0, 3.0)

    def now(self) -> float:
        return time.monotonic() - self.started


async def timed(
    ctx: RunContext,
    client: httpx.AsyncClient,
    name: str,
    path: str,
    *,
    method: str = "GET",
    body: Any = None,
) -> Any:
    """Make the request, record it, return its JSON (or None)."""
    start = time.monotonic()
    status, size, error, payload = 0, 0, None, None
    try:
        response = await client.request(method, f"{ctx.base}{path}", json=body)
        status, size = response.status_code, len(response.content)
        if response.headers.get("content-type", "").startswith("application/json"):
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        error = type(exc).__name__
    ctx.samples.append(
        Sample(
            t=ctx.now(),
            stage=ctx.stage,
            name=name,
            status=status,
            ms=(time.monotonic() - start) * 1000,
            bytes=size,
            error=error,
        )
    )
    return payload


async def run_calls(
    ctx: RunContext,
    client: httpx.AsyncClient,
    calls: list[Call],
    values: dict[str, str],
) -> list[str]:
    """The calls of one page, in parallel as the browser makes them; the ids they list."""
    calls = [call for call in calls if not unfilled(call, values)]
    payloads = await asyncio.gather(
        *(
            timed(
                ctx,
                client,
                call.name,
                fill(call.path, values),
                method=call.method,
                body=fill_body(call.json, values) if call.json is not None else None,
            )
            for call in calls
        )
    )
    ids: list[str] = []
    for call, payload in zip(calls, payloads):
        if call.ids and payload is not None:
            ids.extend(pick_ids(payload, call.ids))
    return ids


def _workspaces(payload: Any) -> list[dict[str, Any]]:
    items = payload.get("items", payload) if isinstance(payload, dict) else payload
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def feature_flags(payload: Any, workspace: str | None) -> dict[str, bool]:
    """The features ``workspace``'s sidebar shows the user, from ``/api/workspaces``
    (its ``feature_flags``: the workspace's offer and the user's level together)."""
    for item in _workspaces(payload):
        if str(item.get("id")) == workspace:
            flags = item.get("feature_flags")
            if isinstance(flags, dict):
                return {str(k): bool(v) for k, v in flags.items()}
    return {}


def offered(features: list[Feature], flags: dict[str, bool]) -> list[Feature]:
    """The scenario's features the user is offered, as a browser only opens what its
    sidebar shows: one its flags turn off is never visited, one without a flag
    (Home) always is. Every feature when none would be left. A call naming another
    feature (a Search scope) is left out when the flags turn that one off."""
    kept = [f for f in features if flags.get(f.name, True)] or features

    def calls(items: list[Call]) -> list[Call]:
        return [c for c in items if c.feature is None or flags.get(c.feature, True)]

    return [
        replace(
            f,
            list=calls(f.list),
            detail=calls(f.detail),
            search=calls(f.search),
            then=calls(f.then),
        )
        for f in kept
    ]


async def resolve_workspace(ctx: RunContext, client: httpx.AsyncClient) -> str | None:
    workspace, _ = await workspace_and_flags(ctx, client)
    return workspace


async def workspace_and_flags(
    ctx: RunContext, client: httpx.AsyncClient
) -> tuple[str | None, dict[str, bool] | None]:
    """The workspace to navigate (``NEXUS_PERF_WORKSPACE``, else the user's first) and
    its ``feature_flags``; None when not read here (the boot's list gives them)."""
    if ctx.workspace:
        return ctx.workspace, None
    payload = await timed(ctx, client, "workspaces.list", "/api/workspaces")
    items = _workspaces(payload)
    workspace = str(items[0].get("id")) if items else None
    return workspace, feature_flags(payload, workspace)


async def virtual_user(
    ctx: RunContext, client: httpx.AsyncClient, rng: random.Random
) -> None:
    scenario = ctx.scenario
    flags: dict[str, bool] | None = None
    if scenario.auth:
        workspace, flags = await workspace_and_flags(ctx, client)
    else:
        workspace = ctx.workspace
    values = {"ws": workspace or ""}
    for call in scenario.boot:  # one after the other, as the app starts
        payload = await timed(ctx, client, call.name, fill(call.path, values))
        if isinstance(payload, dict) and payload.get("csrf_token"):
            # A cookie session's POSTs carry it (the read-only ones too).
            client.headers["X-CSRF-Token"] = str(payload["csrf_token"])
        if flags is None and call.name == "workspaces.list":
            flags = feature_flags(payload, workspace)
    features = offered(scenario.features, flags or {})
    weights = [f.weight for f in features]
    while not ctx.stop.is_set():
        feature = rng.choices(features, weights)[0]
        ids = await run_calls(ctx, client, scenario.every_page + feature.list, values)
        if feature.then and ids:
            await run_calls(
                ctx, client, feature.then, {**values, "id": rng.choice(ids)}
            )
        if feature.detail and ids and rng.random() < scenario.detail_ratio:
            await pause(ctx, rng)
            await run_calls(
                ctx,
                client,
                scenario.every_page + feature.detail,
                {**values, "id": rng.choice(ids)},
            )
        if feature.search and rng.random() < scenario.search_ratio:
            await pause(ctx, rng)
            found = {"id": rng.choice(ids)} if ids else {}
            await run_calls(
                ctx,
                client,
                feature.search,
                {**values, **found, "q": rng.choice(scenario.search_terms)},
            )
        await pause(ctx, rng)


async def pause(ctx: RunContext, rng: random.Random) -> None:
    low, high = ctx.think
    try:
        await asyncio.wait_for(ctx.stop.wait(), timeout=rng.uniform(low, high))
    except TimeoutError:
        pass


async def run_load(
    ctx: RunContext,
    stages: list[Stage],
    client_for: Callable[[int], httpx.AsyncClient],
    *,
    ramp_up: float = 0.0,
    seed: int = 1,
    on_stage: Callable[[int, Stage], None] | None = None,
) -> list[tuple[float, float]]:
    """Run the stages; returns each stage's (start, end) in run seconds."""
    ctx.started = time.monotonic()
    tasks: list[asyncio.Task[None]] = []
    clients: list[httpx.AsyncClient] = []
    windows: list[tuple[float, float]] = []

    async def spawn(index: int) -> None:
        client = client_for(index)
        clients.append(client)
        tasks.append(
            asyncio.create_task(virtual_user(ctx, client, random.Random(seed + index)))
        )

    try:
        for number, stage in enumerate(stages):
            ctx.stage = number
            if on_stage:
                on_stage(number, stage)
            start = ctx.now()
            new = stage.users - len(tasks)
            spread = ramp_up if number == 0 else min(ramp_up, stage.seconds / 4)
            for i in range(new):
                await spawn(len(tasks))
                if spread and new > 1 and i < new - 1:
                    await asyncio.sleep(spread / (new - 1))
            remaining = stage.seconds - (ctx.now() - start)
            if remaining > 0:
                await asyncio.sleep(remaining)
            windows.append((start, ctx.now()))
    finally:
        ctx.stop.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.gather(*(c.aclose() for c in clients), return_exceptions=True)
    return windows


# -- server-side load ------------------------------------------------------------------------

_SIZE = re.compile(r"([\d.]+)\s*([KMGT]?i?B)", re.IGNORECASE)
_UNITS = {
    "b": 1,
    "kb": 1e3,
    "mb": 1e6,
    "gb": 1e9,
    "tb": 1e12,
    "kib": 1024,
    "mib": 1024**2,
    "gib": 1024**3,
    "tib": 1024**4,
}


def parse_size(text: str) -> float:
    match = _SIZE.search(text)
    if not match:
        return 0.0
    return float(match.group(1)) * _UNITS.get(match.group(2).lower(), 1)


def default_containers() -> dict[str, str]:
    """``role=container`` pairs: NEXUS_PERF_CONTAINERS, else the Compose project's names."""
    given = env("NEXUS_PERF_CONTAINERS")
    if given:
        return dict(pair.split("=", 1) for pair in read_list(given))
    project = env("NEXUS_PERF_COMPOSE_PROJECT", "abi")
    return {
        "api": f"{project}-abi-1",
        "web": f"{project}-nexus-web-1",
        "postgres": f"{project}-postgres-1",
        "nats": f"{project}-nats-1",
        "qdrant": f"{project}-qdrant-1",
        "triplestore": f"{project}-fuseki-1",
        "idp": f"{project}-idp-1",
    }


PG_ACTIVITY = (
    "select count(*), count(*) filter (where state = 'active'), "
    "count(*) filter (where state = 'idle'), "
    "count(*) filter (where state like 'idle in transaction%'), "
    "count(*) filter (where wait_event_type = 'Lock'), "
    "coalesce(max(extract(epoch from now() - query_start)) filter (where state = 'active'), 0), "
    "current_setting('max_connections') "
    "from pg_stat_activity where datname = current_database() and pid <> pg_backend_pid()"
)
PG_STATEMENTS = (
    "select s.queryid, s.calls, s.total_exec_time, replace(left(s.query, 160), E'\\n', ' ') "
    "from pg_stat_statements s join pg_database d on d.oid = s.dbid "
    "where d.datname = current_database()"
)


class Sampler:
    """Reads the stack's load every few seconds in a thread: ``docker stats`` of the
    containers, Postgres's ``pg_stat_activity`` (and ``pg_stat_statements`` when the
    extension is there), NATS's ``/varz``. All read-only; any probe that fails is
    reported as missing, never fatal."""

    def __init__(
        self,
        containers: dict[str, str],
        every: float = 5.0,
        nats_url: str | None = None,
        runner: Callable[[list[str]], str | None] | None = None,
    ) -> None:
        self.containers = containers
        self.every = every
        self.nats_url = nats_url
        self.run = runner or self._run
        self.rows: list[dict[str, Any]] = []
        self.statements_before: dict[str, tuple[int, float, str]] | None = None
        self.statements_after: dict[str, tuple[int, float, str]] | None = None
        self.missing: set[str] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.started = time.monotonic()

    @staticmethod
    def _run(argv: list[str]) -> str | None:
        try:
            done = subprocess.run(
                argv, capture_output=True, text=True, timeout=20, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return done.stdout if done.returncode == 0 else None

    def psql(self, sql: str) -> str | None:
        container = self.containers.get("postgres")
        if not container:
            return None
        script = 'psql -X -q -At -F "|" -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-${POSTGRES_USER:-postgres}}" -c "$0"'
        return self.run(["docker", "exec", container, "sh", "-c", script, sql])

    def docker_stats(self) -> dict[str, dict[str, float]]:
        names = list(self.containers.values())
        out = self.run(
            ["docker", "stats", "--no-stream", "--format", "{{json .}}", *names]
        )
        if out is None:
            self.missing.add("docker stats")
            return {}
        by_name = {}
        for line in out.splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            by_name[row.get("Name")] = {
                "cpu": float(str(row.get("CPUPerc", "0")).rstrip("%") or 0),
                "mem": parse_size(str(row.get("MemUsage", "0B")).split("/")[0]),
            }
        return {
            role: by_name[name]
            for role, name in self.containers.items()
            if name in by_name
        }

    def pg_activity(self) -> dict[str, float] | None:
        out = self.psql(PG_ACTIVITY)
        if not out or not out.strip():
            self.missing.add("pg_stat_activity")
            return None
        values = [float(v or 0) for v in out.strip().splitlines()[0].split("|")]
        keys = [
            "total",
            "active",
            "idle",
            "idle_in_tx",
            "lock_waits",
            "longest_active_s",
            "max_connections",
        ]
        return dict(zip(keys, values))

    def pg_statements(self) -> dict[str, tuple[int, float, str]] | None:
        out = self.psql(PG_STATEMENTS)
        if out is None:
            self.missing.add("pg_stat_statements")
            return None
        rows = {}
        for line in out.splitlines():
            parts = line.split("|", 3)
            if len(parts) == 4:
                rows[parts[0]] = (int(parts[1]), float(parts[2]), parts[3])
        return rows

    def nats(self) -> dict[str, float] | None:
        if not self.nats_url:
            return None
        try:
            data = httpx.get(f"{self.nats_url.rstrip('/')}/varz", timeout=5).json()
        except (httpx.HTTPError, ValueError):
            self.missing.add("nats /varz")
            return None
        return {
            "connections": float(data.get("connections", 0)),
            "in_msgs": float(data.get("in_msgs", 0)),
            "out_msgs": float(data.get("out_msgs", 0)),
            "slow_consumers": float(data.get("slow_consumers", 0)),
        }

    def sample(self) -> dict[str, Any]:
        row = {
            "t": time.monotonic() - self.started,
            "containers": self.docker_stats(),
            "postgres": self.pg_activity(),
            "nats": self.nats(),
        }
        self.rows.append(row)
        return row

    def start(self, started: float) -> None:
        self.started = started
        self.statements_before = self.pg_statements()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.sample()
            self._stop.wait(self.every)

    def finish(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=30)
        self.statements_after = self.pg_statements()

    def top_statements(self, limit: int = 10) -> list[dict[str, Any]]:
        before, after = self.statements_before or {}, self.statements_after or {}
        rows = []
        for key, (calls, total, query) in after.items():
            calls0, total0, _ = before.get(key, (0, 0.0, ""))
            if calls > calls0:
                spent = total - total0
                rows.append(
                    {
                        "calls": calls - calls0,
                        "total_ms": spent,
                        "mean_ms": spent / (calls - calls0),
                        "query": query,
                    }
                )
        return sorted(rows, key=lambda r: r["total_ms"], reverse=True)[:limit]


def server_by_stage(
    rows: list[dict[str, Any]], windows: list[tuple[float, float]]
) -> list[dict[str, Any]]:
    """Per stage: CPU (avg/max) and memory (max) per role, Postgres maxima, NATS msg rate."""
    out = []
    for start, end in windows:
        inside = [r for r in rows if start <= r["t"] <= end]
        roles: dict[str, dict[str, float]] = {}
        for role in sorted({k for r in inside for k in r["containers"]}):
            cpu = [
                r["containers"][role]["cpu"] for r in inside if role in r["containers"]
            ]
            mem = [
                r["containers"][role]["mem"] for r in inside if role in r["containers"]
            ]
            roles[role] = {
                "cpu_avg": statistics.fmean(cpu),
                "cpu_max": max(cpu),
                "mem_max": max(mem),
            }
        pg = [r["postgres"] for r in inside if r.get("postgres")]
        postgres = {k: max(p[k] for p in pg) for k in pg[0]} if pg else None
        nats_rows = [r for r in inside if r.get("nats")]
        nats = None
        if len(nats_rows) >= 2:
            first, last = nats_rows[0], nats_rows[-1]
            span = max(last["t"] - first["t"], 1e-6)
            nats = {
                "connections": max(r["nats"]["connections"] for r in nats_rows),
                "msgs_per_s": (last["nats"]["in_msgs"] - first["nats"]["in_msgs"])
                / span,
                "slow_consumers": last["nats"]["slow_consumers"],
            }
        out.append({"roles": roles, "postgres": postgres, "nats": nats})
    return out


# -- report ----------------------------------------------------------------------------------


def saturation(
    stage_stats: list[tuple[Stage, Stats]], p95_limit: float, error_limit: float
) -> str | None:
    """The first stage where the stack stopped keeping up, and why."""
    previous: tuple[Stage, Stats] | None = None
    for number, (stage, stats) in enumerate(stage_stats, start=1):
        reasons = []
        if stats.error_rate > error_limit:
            reasons.append(f"errors {stats.error_rate:.1f}% > {error_limit:g}%")
        if stats.p95 > p95_limit:
            reasons.append(f"p95 {stats.p95:.0f} ms > {p95_limit:.0f} ms")
        if previous is not None:
            more_users = stage.users / previous[0].users
            if more_users >= 1.2 and stats.rps < previous[1].rps * 1.1:
                reasons.append(
                    f"throughput flat ({previous[1].rps:.1f} -> {stats.rps:.1f} rps for x{more_users:.1f} users)"
                )
        if reasons:
            return f"stage {number} ({stage.users} users): " + "; ".join(reasons)
        previous = (stage, stats)
    return None


def _mb(value: float) -> str:
    return f"{value / 1e6:.0f}"


def render_report(result: dict[str, Any]) -> str:
    """The markdown report of a run's JSON result."""
    lines = [
        f"# Nexus load test, {result['when']}",
        "",
        f"- Target: `{result['api_url']}`, scenario `{result['scenario']}`, "
        + f"think time {result['think'][0]:g}-{result['think'][1]:g} s, "
        + (
            f"{result['accounts']} signed-in account(s)"
            if result["accounts"]
            else "anonymous"
        ),
        "- Stages: "
        + ", ".join(
            f"{s['users']} users x {s['seconds']:g} s" for s in result["stages"]
        ),
        "",
        "## Results by stage",
        "",
        "| Stage | Users | Requests | RPS | p50 ms | p95 ms | p99 ms | Max ms | Errors % |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for number, (stage, stats) in enumerate(
        zip(result["stages"], result["stage_stats"]), start=1
    ):
        lines.append(
            f"| {number} | {stage['users']} | {stats['count']} | {stats['rps']:.1f} | {stats['p50']:.0f} | "
            f"{stats['p95']:.0f} | {stats['p99']:.0f} | {stats['max']:.0f} | {stats['error_rate']:.2f} |"
        )
    lines += [
        "",
        "## Endpoints (whole run, slowest p95 first)",
        "",
        "| Endpoint | Calls | p50 ms | p95 ms | p99 ms | Max ms | Errors | Avg KB |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, stats in sorted(
        result["endpoints"].items(), key=lambda kv: -kv[1]["p95"]
    ):
        lines.append(
            f"| `{name}` | {stats['count']} | {stats['p50']:.0f} | {stats['p95']:.0f} | {stats['p99']:.0f} | "
            f"{stats['max']:.0f} | {stats['errors']} | {stats['mean_bytes'] / 1024:.1f} |"
        )
    if result.get("errors"):
        lines += [
            "",
            "## Errors",
            "",
            "| Endpoint | Status | Count |",
            "|---|---:|---:|",
        ]
        for row in result["errors"]:
            lines.append(
                f"| `{row['name']}` | {row['status'] or row['error']} | {row['count']} |"
            )
    server = result.get("server") or []
    if any(s["roles"] or s["postgres"] or s["nats"] for s in server):
        roles = sorted({r for s in server for r in s["roles"]})
        head = " | ".join(f"{r} CPU % avg/max, MB" for r in roles)
        lines += [
            "",
            "## Server load by stage",
            "",
            f"| Stage | {head} | PG conns max (active / idle in tx / lock waits / limit) | PG longest query s | NATS conns, msgs/s |",
            "|---|" + "---|" * len(roles) + "---|---|---|",
        ]
        for number, row in enumerate(server, start=1):
            cells = []
            for role in roles:
                r = row["roles"].get(role)
                cells.append(
                    f"{r['cpu_avg']:.0f}/{r['cpu_max']:.0f}, {_mb(r['mem_max'])}"
                    if r
                    else "n/a"
                )
            pg = row["postgres"]
            pg_cell = (
                f"{pg['total']:.0f} ({pg['active']:.0f} / {pg['idle_in_tx']:.0f} / {pg['lock_waits']:.0f} / {pg['max_connections']:.0f})"
                if pg
                else "n/a"
            )
            longest = f"{pg['longest_active_s']:.1f}" if pg else "n/a"
            nats = row["nats"]
            nats_cell = (
                f"{nats['connections']:.0f}, {nats['msgs_per_s']:.0f}"
                if nats
                else "n/a"
            )
            lines.append(
                f"| {number} | {' | '.join(cells)} | {pg_cell} | {longest} | {nats_cell} |"
            )
    if result.get("statements"):
        lines += [
            "",
            "## Postgres: statements that took the most time during the run",
            "",
            "| Calls | Total ms | Mean ms | Statement |",
            "|---:|---:|---:|---|",
        ]
        for row in result["statements"]:
            query = row["query"].replace("|", "\\|")
            lines.append(
                f"| {row['calls']} | {row['total_ms']:.0f} | {row['mean_ms']:.1f} | `{query}` |"
            )
    if result.get("missing"):
        lines += ["", f"Not measured: {', '.join(sorted(result['missing']))}."]
    lines += [
        "",
        "## Saturation",
        "",
        result.get("saturation") or "Not reached within the stages run.",
        "",
        "## Bottlenecks",
        "",
    ]
    lines += [
        f"- {hint}" for hint in result.get("hints") or ["None flagged automatically."]
    ]
    lines += [
        "",
        "<!-- Write here what the numbers mean and what S3 should change. -->",
        "",
    ]
    return "\n".join(lines)


def hints(result: dict[str, Any], p95_limit: float) -> list[str]:
    """Bottlenecks the numbers point at, for the reader to confirm."""
    out = []
    for name, stats in sorted(
        result["endpoints"].items(), key=lambda kv: -kv[1]["p95"]
    ):
        if stats["p95"] > p95_limit:
            out.append(
                f"`{name}`: p95 {stats['p95']:.0f} ms over {stats['count']} calls"
            )
    for number, row in enumerate(result.get("server") or [], start=1):
        api = row["roles"].get("api")
        if api and api["cpu_max"] >= 90:
            out.append(
                f"stage {number}: API container CPU at {api['cpu_max']:.0f}% (one core is 100%)"
            )
        pg = row["postgres"]
        if pg and pg["max_connections"] and pg["total"] >= 0.8 * pg["max_connections"]:
            out.append(
                f"stage {number}: Postgres at {pg['total']:.0f} of {pg['max_connections']:.0f} connections"
            )
        if pg and pg["lock_waits"] > 0:
            out.append(
                f"stage {number}: {pg['lock_waits']:.0f} Postgres sessions waiting on locks"
            )
        if row["nats"] and row["nats"]["slow_consumers"] > 0:
            out.append(
                f"stage {number}: NATS reports {row['nats']['slow_consumers']:.0f} slow consumers"
            )
    return out


def summarize(
    samples: list[Sample],
    stages: list[Stage],
    windows: list[tuple[float, float]],
) -> tuple[list[Stats], dict[str, Stats], list[dict[str, Any]]]:
    per_stage = []
    for number, (start, end) in enumerate(windows):
        inside = [s for s in samples if s.stage == number]
        per_stage.append(stats_of(inside, end - start))
    total = sum(end - start for start, end in windows)
    endpoints = {}
    for name in sorted({s.name for s in samples}):
        endpoints[name] = stats_of([s for s in samples if s.name == name], total)
    counted: dict[tuple[str, int, str | None], int] = {}
    for s in samples:
        if s.failed:
            key = (s.name, s.status, s.error)
            counted[key] = counted.get(key, 0) + 1
    errors = [
        {"name": n, "status": st, "error": e, "count": c}
        for (n, st, e), c in sorted(counted.items(), key=lambda kv: -kv[1])
    ]
    return per_stage, endpoints, errors


def stats_json(stats: Stats) -> dict[str, Any]:
    return {**asdict(stats), "error_rate": stats.error_rate}


def compare(before: dict[str, Any], after: dict[str, Any]) -> str:
    """A before/after markdown table of two runs' JSON results."""
    lines = [
        f"# Nexus load test: {before['when']} vs {after['when']}",
        "",
        "| Stage | Users | RPS before -> after | p95 ms before -> after | p99 ms before -> after | Errors % before -> after |",
        "|---|---:|---|---|---|---|",
    ]
    for number, (b, a) in enumerate(
        zip(before["stage_stats"], after["stage_stats"]), start=1
    ):
        users = after["stages"][number - 1]["users"]
        lines.append(
            f"| {number} | {users} | {b['rps']:.1f} -> {a['rps']:.1f} | {b['p95']:.0f} -> {a['p95']:.0f} | "
            f"{b['p99']:.0f} -> {a['p99']:.0f} | {b['error_rate']:.2f} -> {a['error_rate']:.2f} |"
        )
    lines += [
        "",
        "| Endpoint | Calls before -> after | p95 ms before -> after |",
        "|---|---|---|",
    ]
    for name in sorted(set(before["endpoints"]) | set(after["endpoints"])):
        b = before["endpoints"].get(name)
        a = after["endpoints"].get(name)
        calls = f"{b['count'] if b else '-'} -> {a['count'] if a else '-'}"
        p95 = f"{format(b['p95'], '.0f') if b else '-'} -> {format(a['p95'], '.0f') if a else '-'}"
        lines.append(f"| `{name}` | {calls} | {p95} |")
    return "\n".join(lines) + "\n"


# -- commands --------------------------------------------------------------------------------


def accounts(
    base: str, scenario: Scenario
) -> list[tuple[str, dict[str, str], list[dict[str, Any]]]]:
    """``(label, headers, cookies)`` per account: API keys, else cached sessions."""
    if not scenario.auth:
        return [("anonymous", {}, [])]
    keys = read_list(env("NEXUS_PERF_API_KEYS"))
    if keys:
        return [
            (f"key-{i + 1}", {"Authorization": f"Bearer {k}"}, [])
            for i, k in enumerate(keys)
        ]
    addresses = read_list(env("NEXUS_PERF_USERS"))
    if not addresses:
        raise PerfError(
            "Set NEXUS_PERF_USERS (emails, or @file) or NEXUS_PERF_API_KEYS (@file)"
        )
    sessions = SessionStore(
        Path(env("NEXUS_PERF_SESSIONS", str(DEFAULT_SESSIONS)) or "")
    ).load(base)
    missing = [a for a in addresses if a not in sessions]
    if missing:
        raise PerfError(
            f"{len(missing)} user(s) not signed in yet (first: {missing[0]}): run `signin` first"
        )
    return [(a, {}, sessions[a].cookies) for a in addresses]


def guard(users: int) -> None:
    if users > SAFE_USERS and env(ALLOW_ENV) != "1":
        raise PerfError(
            f"{users} virtual users saturate a stack: set {ALLOW_ENV}=1 when nobody else uses it"
        )


async def command_load(args: argparse.Namespace) -> int:
    base = api_url()
    scenario_path = Path(args.scenario)
    scenario = load_scenario(scenario_path)
    stages = parse_stages(args.ramp, args.users, args.duration, args.stage_seconds)
    guard(max(s.users for s in stages))
    found = accounts(base, scenario)
    limits = httpx.Limits(
        max_connections=args.connections, max_keepalive_connections=args.connections
    )

    def client_for(index: int) -> httpx.AsyncClient:
        _, headers, cookies = found[index % len(found)]
        client = new_client(limits=limits)
        client.headers.update(headers)
        load_cookies(client, cookies)
        return client

    low, _, high = args.think.partition("-")
    ctx = RunContext(
        base=base,
        scenario=scenario,
        workspace=env("NEXUS_PERF_WORKSPACE"),
        think=(float(low), float(high or low)),
    )
    sampler = None
    if not args.no_server_stats:
        sampler = Sampler(
            default_containers(),
            every=args.sample_every,
            nats_url=env("NEXUS_PERF_NATS_MONITOR"),
        )
        sampler.start(time.monotonic())

    def announce(number: int, stage: Stage) -> None:
        print(
            f"stage {number + 1}/{len(stages)}: {stage.users} users for {stage.seconds:g} s",
            flush=True,
        )

    try:
        windows = await run_load(
            ctx,
            stages,
            client_for,
            ramp_up=args.ramp_up,
            seed=args.seed,
            on_stage=announce,
        )
    finally:
        if sampler:
            sampler.finish()
    if sampler:
        # Align the sampler's clock on the run's.
        offset = ctx.started - sampler.started
        for row in sampler.rows:
            row["t"] -= offset
    per_stage, endpoints, errors = summarize(ctx.samples, stages, windows)
    result: dict[str, Any] = {
        "when": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "api_url": base,
        "scenario": scenario_path.name,
        "think": list(ctx.think),
        "accounts": len(found) if scenario.auth else 0,
        "stages": [asdict(s) for s in stages],
        "windows": windows,
        "stage_stats": [stats_json(s) for s in per_stage],
        "endpoints": {k: stats_json(v) for k, v in endpoints.items()},
        "errors": errors,
        "server": server_by_stage(sampler.rows, windows) if sampler else [],
        "statements": sampler.top_statements() if sampler else [],
        "missing": sorted(sampler.missing)
        if sampler
        else ["server stats (--no-server-stats)"],
    }
    result["saturation"] = saturation(
        list(zip(stages, per_stage)), args.p95_limit, args.error_limit
    )
    result["hints"] = hints(result, args.p95_limit)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (out / f"load-{stamp}.json").write_text(json.dumps(result, indent=1))
    report = render_report(result)
    (out / f"load-{stamp}.md").write_text(report)
    print(report)
    print(f"Wrote {out / f'load-{stamp}.md'} and .json")
    return 0


async def command_signin(args: argparse.Namespace) -> int:
    base = api_url()
    addresses = read_list(env("NEXUS_PERF_USERS"))
    if not addresses:
        raise PerfError("Set NEXUS_PERF_USERS (emails, or @file)")
    store = SessionStore(Path(env("NEXUS_PERF_SESSIONS", str(DEFAULT_SESSIONS)) or ""))
    sessions = await sign_in_all(
        base,
        addresses,
        code_source(env("NEXUS_PERF_CODE_SOURCE")),
        store,
        concurrency=args.concurrency,
    )
    print(f"{len(sessions)} session(s) in {store.path}")
    return 0


def command_users_yaml(args: argparse.Namespace) -> int:
    """A people snapshot of N load-test users, for ``core/users_import.py``."""
    print(
        "# Load-test users: import with core/users_import.py (create-only). Not real people."
    )
    print("users:")
    for i in range(1, args.count + 1):
        address = f"{args.prefix}-{i:03d}@{args.domain}"
        print(f"  - email: {address}")
        print(f"    name: Perf {i:03d}")
        print(f"    level: {args.level}")
        print(f"    organizations:\n      - slug: {args.organization}")
        print(f"    workspaces:\n      - slug: {args.workspace}")
    return 0


def command_compare(args: argparse.Namespace) -> int:
    before = json.loads(Path(args.before).read_text())
    after = json.loads(Path(args.after).read_text())
    print(compare(before, after))
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = root.add_subparsers(dest="command", required=True)

    signin = sub.add_parser(
        "signin", help="sign NEXUS_PERF_USERS in and cache their sessions"
    )
    signin.add_argument("--concurrency", type=int, default=2)

    load = sub.add_parser("load", help="run the load test")
    load.add_argument("--users", type=int, default=SAFE_USERS)
    load.add_argument(
        "--duration", type=float, default=60.0, help="seconds (without --ramp)"
    )
    load.add_argument(
        "--ramp", help="increasing user counts, one stage each: 10,25,50,100,150"
    )
    load.add_argument("--stage-seconds", type=float, default=60.0)
    load.add_argument(
        "--ramp-up",
        type=float,
        default=10.0,
        help="seconds to start the first stage's users",
    )
    load.add_argument("--think", default="1-3", help="seconds between pages, low-high")
    load.add_argument("--scenario", default=str(DEFAULT_SCENARIO))
    load.add_argument("--out", default=env("NEXUS_PERF_OUT", str(DEFAULT_OUT)))
    load.add_argument(
        "--connections", type=int, default=6, help="per virtual user, as a browser"
    )
    load.add_argument("--sample-every", type=float, default=5.0)
    load.add_argument("--no-server-stats", action="store_true")
    load.add_argument(
        "--p95-limit",
        type=float,
        default=2000.0,
        help="ms; above it a stage is saturated",
    )
    load.add_argument(
        "--error-limit",
        type=float,
        default=1.0,
        help="%%; above it a stage is saturated",
    )
    load.add_argument("--seed", type=int, default=1)

    users = sub.add_parser(
        "users-yaml", help="print a people snapshot of load-test users"
    )
    users.add_argument("--count", type=int, default=150)
    users.add_argument("--prefix", default="perf")
    users.add_argument("--domain", default="example.org")
    users.add_argument("--organization", default="acme")
    users.add_argument("--workspace", default="demo")
    users.add_argument("--level", default="member", choices=["viewer", "member"])

    cmp_ = sub.add_parser("compare", help="before/after table of two load JSON results")
    cmp_.add_argument("before")
    cmp_.add_argument("after")
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    resolve_localhost_names()
    try:
        if args.command == "load":
            return asyncio.run(command_load(args))
        if args.command == "signin":
            return asyncio.run(command_signin(args))
        if args.command == "users-yaml":
            return command_users_yaml(args)
        return command_compare(args)
    except PerfError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
