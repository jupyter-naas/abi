# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx>=0.27"]
# ///
"""Load test of Work: people with a board open, live agents, and the saves of access.

It writes: it makes a workspace of its own (``scenario.work.json``: ``workspace``), and moves
and notes tasks there. So it runs on a test stack only: a host that is not this machine is
refused, unless ``NEXUS_PERF_ALLOW_WRITES=1``. See README.md, "The Work scenario".

    uv run work_perf.py all       # one command: sign in, seed, saves, load, report
    uv run work_perf.py seed      # the workspace, its people, tasks and the access store's size
    uv run work_perf.py saves     # the saves of a feature offer and of an access policy
    uv run work_perf.py load      # the people and the agents
    uv run work_perf.py clean     # close the agents' sessions
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import os
import random
import re
import sys
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import httpx
import nexus_perf as perf
from nexus_perf import PerfError, Sample, env

HERE = Path(__file__).resolve().parent
DEFAULT_SCENARIO = HERE / "scenario.work.json"
ALLOW_WRITES = "NEXUS_PERF_ALLOW_WRITES"
FEATURES = ("work", "agent_session")
LANGUAGE = "2026-10-13"  # the version of a policy document
# The board reads the tasks that a change names after this time, in one read (use-board.ts).
BOARD_READ_DELAY = 0.25
# A service that starts after the API: how long a read of the setup waits for it, in seconds.
READY_WITHIN = 180.0
READY_PAUSE = 2.0
SAVED = "Perf save"  # the policy that a save makes, and removes
# The documents of a change that a card shows (their id starts with the task's).
TASK_DOCUMENTS = frozenset(
    {
        "task_cards",
        "task_bodies",
        "task_events",
        "task_links",
        "task_landings",
        "pull_requests",
        "run_briefs",
        "runs",
    }
)


def say(text: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


def is_this_machine(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def guard_writes(url: str) -> None:
    """This test writes and saturates: on a stack set aside for it only."""
    if env(perf.ALLOW_ENV) != "1":
        raise PerfError(
            f"This test saturates a stack and writes in it: set {perf.ALLOW_ENV}=1 when nobody else uses it"
        )
    if not is_this_machine(url) and env(ALLOW_WRITES) != "1":
        raise PerfError(
            f"{url} is not this machine, and this test writes tasks, policies and workspaces: "
            f"set {ALLOW_WRITES}=1 for a test stack elsewhere. Never for a stack that people use"
        )


# -- calls -----------------------------------------------------------------------------------


@dataclass
class Record:
    """What is measured. ``stage``: the part of the run that a call is counted in."""

    started: float = field(default_factory=time.monotonic)
    stage: int = 0
    samples: list[Sample] = field(default_factory=list)

    def add(
        self, name: str, status: int, ms: float, size: int = 0, error: str | None = None
    ) -> None:
        self.samples.append(
            Sample(
                time.monotonic() - self.started,
                self.stage,
                name,
                status,
                ms,
                size,
                error,
            )
        )


class Api:
    """One signed-in person's calls."""

    def __init__(
        self,
        base: str,
        record: Record,
        client: httpx.AsyncClient,
        email: str = "",
    ) -> None:
        self.base, self.record, self.client, self.email = base, record, client, email

    @classmethod
    async def of(
        cls,
        base: str,
        record: Record,
        session: perf.Session,
        make: Callable[..., httpx.AsyncClient] = perf.new_client,
    ) -> Api:
        client = make(
            # As a browser: six connections, and the stream of changes (HTTP/1.1).
            limits=httpx.Limits(max_connections=7, max_keepalive_connections=7)
        )
        perf.load_cookies(client, session.cookies)
        api = cls(base, record, client, session.email)
        answer = await client.get(f"{base}/api/auth/oidc/session")
        if answer.status_code != 200:
            raise PerfError(
                f"{session.email}: the session ended, run `all` or `seed` again"
            )
        client.headers["X-CSRF-Token"] = str(answer.json().get("csrf_token") or "")
        return api

    async def timed(
        self,
        name: str,
        method: str,
        path: str,
        body: Any = None,
        *,
        also_ok: Iterable[int] = (),
        timeout: float | None = None,
    ) -> tuple[int, Any]:
        """The call, recorded as ``name``; its status (0: no answer) and JSON. A status of
        ``also_ok`` is an answer, not an error."""
        start = time.monotonic()
        status, size, error, payload = 0, 0, None, None
        kwargs: dict[str, Any] = {} if timeout is None else {"timeout": timeout}
        try:
            response = await self.client.request(
                method, f"{self.base}{path}", json=body, **kwargs
            )
            status, size = response.status_code, len(response.content)
            if response.headers.get("content-type", "").startswith("application/json"):
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            error = type(exc).__name__
        counted = 200 if status in set(also_ok) else status
        self.record.add(
            name, counted, (time.monotonic() - start) * 1000, size, error=error
        )
        return status, payload

    async def ask(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        ok: Iterable[int] = (),
        timeout: float = 120,
    ) -> Any:
        """A call of the setup: not recorded, and an error stops the run. A read is asked
        again while the API says that a service is not ready (503), for ``READY_WITHIN``."""
        end = time.monotonic() + READY_WITHIN
        while True:
            answer = await self.client.request(
                method, f"{self.base}{path}", json=body, timeout=timeout
            )
            waits = method == "GET" and answer.status_code == 503
            if not waits or time.monotonic() > end:
                break
            await asyncio.sleep(READY_PAUSE)
        if answer.status_code >= 400 and answer.status_code not in set(ok):
            raise PerfError(
                f"{method} {path}: HTTP {answer.status_code} {answer.text[:300]}"
            )
        return answer.json() if answer.content else None


def items_of(payload: Any) -> list[dict[str, Any]]:
    """The items of a list route: a bare list, or its ``items``."""
    found = payload.get("items", []) if isinstance(payload, dict) else payload
    return [i for i in found or [] if isinstance(i, dict)]


async def in_groups(
    calls: Iterable[Callable[[], Awaitable[Any]]], size: int
) -> list[Any]:
    gate = asyncio.Semaphore(size)

    async def one(call: Callable[[], Awaitable[Any]]) -> Any:
        async with gate:
            return await call()

    return await asyncio.gather(*(one(c) for c in calls))


# -- the seed --------------------------------------------------------------------------------


def shares(stages: dict[str, float], count: int) -> list[str]:
    """``count`` stages in the proportions given, mixed: each stage at its share."""
    total = sum(stages.values())
    out: list[str] = []
    given = dict.fromkeys(stages, 0)
    for n in range(1, count + 1):
        # The stage that is the most behind its share takes the next task.
        stage = max(stages, key=lambda s: stages[s] / total * n - given[s])
        given[stage] += 1
        out.append(stage)
    return out


def text_of(rng: random.Random, low: int, high: int) -> str:
    words = ["the", "board", "shows", "each", "task", "and", "what", "waits", "for"]
    size = rng.randint(low, high)
    out: list[str] = []
    while sum(len(w) + 1 for w in out) < size:
        out.append(rng.choice(words))
    return " ".join(out)[:size]


def task_title(number: int) -> str:
    return f"Perf task {number:04d}"


def agent_title(number: int) -> str:
    return f"Perf agent {number}"


@dataclass
class Place:
    """Where the test acts, read again from the stack at each run."""

    workspace: str
    organization: str
    projects: list[int]
    tasks: dict[int, int]  # by number, the task's id
    agent_tasks: dict[int, int]

    @property
    def scope(self) -> str:
        """The workspace's container, where its policies are attached."""
        return f"abi:nexus:organization/{self.organization}/nexus:workspace/{self.workspace}"


async def find_place(admin: Api, scenario: dict[str, Any]) -> Place | None:
    slug = scenario["workspace"]["slug"]
    found = [
        w
        for w in items_of(await admin.ask("GET", "/api/workspaces"))
        if w.get("slug") == slug
    ]
    if not found:
        return None
    workspace = str(found[0]["id"])
    projects = [
        int(p["id"])
        for p in items_of(
            await admin.ask("GET", f"/api/work/workspaces/{workspace}/projects")
        )
    ]
    board = await admin.ask("GET", f"/api/work/workspaces/{workspace}/board")
    tasks: dict[int, int] = {}
    agents: dict[int, int] = {}
    for task in board["tasks"]:
        for pattern, kept in (
            (r"Perf task (\d+)$", tasks),
            (r"Perf agent (\d+)$", agents),
        ):
            match = re.match(pattern, task["title"])
            if match:
                kept[int(match.group(1))] = int(task["id"])
    return Place(
        workspace,
        str(found[0]["organization_id"]),
        sorted(projects),
        tasks,
        agents,
    )


async def offer(admin: Api, prefix: str, features: Iterable[str]) -> None:
    await admin.ask(
        "PUT",
        f"{prefix}/feature-access",
        {"changes": [{"feature": f, "choice": "everyone"} for f in features]},
    )


async def policies_of(admin: Api) -> list[dict[str, Any]]:
    """Every policy: the list comes in pages."""
    found: list[dict[str, Any]] = []
    path = after = "/api/iam/admin/policies"
    while True:
        page = await admin.ask("GET", after)
        found += items_of(page)
        last = page.get("next_after") if isinstance(page, dict) else None
        if not last:
            return found
        after = f"{path}?after={quote(str(last))}"


async def store_size(admin: Api) -> dict[str, int]:
    """The access store, as the admin's lists give it. Containers: the organizations, the
    workspaces and the projects of Work in the test's own workspace."""
    policies = await policies_of(admin)
    attachments = items_of(await admin.ask("GET", "/api/iam/admin/attachments"))
    workspaces = items_of(await admin.ask("GET", "/api/workspaces"))
    return {
        "policies": len(policies),
        "attachments": len(attachments),
        "containers": len(workspaces)
        + len({w.get("organization_id") for w in workspaces}),
    }


async def pad_store(admin: Api, scenario: dict[str, Any], place: Place) -> None:
    """Workspaces, then small policies, then attachments, up to the store's size. A new
    workspace brings its own policies, groups and attachments."""
    wanted = scenario["store"]
    size = await store_size(admin)
    missing = wanted["containers"] - size["containers"] - len(place.projects)
    slug = scenario["workspace"]["slug"]
    for n in range(1, max(0, missing) + 1):
        await admin.ask(
            "POST",
            "/api/workspaces",
            {
                "name": f"Perf more {n}",
                "slug": f"{slug}-more-{n}",
                "organization_id": place.organization,
            },
            ok=(409,),
        )
    size = await store_size(admin)
    for n in range(1, max(0, wanted["policies"] - size["policies"]) + 1):
        await admin.ask(
            "POST",
            "/api/iam/admin/policies",
            {"name": f"Perf policy {n}", "document": small_policy()},
        )
    size = await store_size(admin)
    missing = wanted["attachments"] - size["attachments"]
    if missing > 0:
        policies = [
            p["id"]
            for p in await policies_of(admin)
            if p["name"].startswith("Perf policy")
        ]
        people = [
            p["id"]
            for p in items_of(
                await admin.ask("GET", "/api/iam/admin/principals?kind=user")
            )
            if str(p.get("email") or "").startswith("perf-")
        ]
        pairs = [(policy, person) for person in people for policy in policies]
        for policy, person in pairs[:missing]:
            await admin.ask(
                "POST",
                "/api/iam/admin/attachments",
                {"policy_id": policy, "principal_id": person, "scope": place.scope},
                ok=(409,),
            )


def small_policy() -> dict[str, Any]:
    """Confined to the scope it is attached at, as the policies that a workspace makes."""
    return {
        "version": LANGUAGE,
        "statements": [
            {
                "effect": "Allow",
                "actions": ["work:GetTask"],
                "resources": ["${scope}/work:project/*"],
            }
        ],
    }


async def people_workflow(admin: Api, workspace: str) -> int:
    """A copy of the default workflow with no agent: a task that a person moves in it starts
    none."""
    name = "Perf people"
    path = f"/api/work/workspaces/{workspace}/workflows"
    found = items_of(await admin.ask("GET", path))
    mine = next((w for w in found if w["name"] == name), None)
    if mine is None:
        default = next(w for w in found if w["default"])
        mine = await admin.ask("POST", path, {"name": name, "copy_of": default["id"]})
    definition = mine["definition"]
    if any(column["agents"] for column in definition["columns"]):
        for column in definition["columns"]:
            column["agents"] = []
        await admin.ask(
            "PUT",
            f"{path}/{mine['id']}",
            {"definition": definition, "version": mine["version"]},
        )
    return int(mine["id"])


async def seed(
    base: str,
    scenario: dict[str, Any],
    sessions: Callable[[list[str]], Awaitable[dict[str, perf.Session]]],
) -> Place:
    """What the test needs, made where it is missing. The offers are saved each time: a seed that stopped may have made
    the workspace alone."""
    address = env("NEXUS_PERF_ADMIN")
    if not address:
        raise PerfError(
            "Set NEXUS_PERF_ADMIN, the address of a platform admin of the test stack"
        )
    record = Record()
    admin = await Api.of(base, record, (await sessions([address]))[address])
    try:
        await offer(admin, "/api/platform", FEATURES)
        place = await find_place(admin, scenario)
        spec = scenario["workspace"]
        if place is None:
            first = items_of(await admin.ask("GET", "/api/workspaces"))
            if not first:
                raise PerfError(
                    "The admin sees no workspace: the stack needs an organization"
                )
            organization = str(first[0]["organization_id"])
            made = await admin.ask(
                "POST", "/api/workspaces", {**spec, "organization_id": organization}
            )
            say(f"workspace {spec['slug']} made")
            place = Place(str(made["id"]), organization, [], {}, {})
        await offer(admin, f"/api/organizations/{place.organization}", FEATURES)
        await offer(
            admin,
            f"/api/workspaces/{place.workspace}",
            [*FEATURES, scenario["save_feature"]],
        )
        members = {
            str(m.get("email") or "").lower()
            for m in items_of(
                await admin.ask("GET", f"/api/workspaces/{place.workspace}/members")
            )
        }
        for address in people_addresses(scenario["people"]):
            if address not in members:
                await invite(admin, place.workspace, address)
        for n in range(len(place.projects) + 1, scenario["projects"] + 1):
            made = await admin.ask(
                "POST",
                f"/api/work/workspaces/{place.workspace}/projects",
                {"name": f"Perf {n}"},
            )
            place.projects.append(int(made["id"]))
        workflow = await people_workflow(admin, place.workspace)
        await seed_tasks(admin, scenario, place, workflow)
        await pad_store(admin, scenario, place)
        size = await store_size(admin)
        say(
            f"seeded: {len(place.tasks)} tasks in {len(place.projects)} projects; access store: "
            f"{size['policies']} policies, {size['attachments']} attachments, "
            f"{size['containers'] + len(place.projects)} containers"
        )
        return place
    finally:
        await admin.client.aclose()


async def invite(admin: Api, workspace: str, address: str) -> None:
    """A Member of the workspace. The API limits the invitations of one person: a stack of
    its own turns the limit off (``rate_limit_enabled: false`` in ``nexus_config``)."""
    path = f"{admin.base}/api/workspaces/{workspace}/members/invite"
    body = {"email": address, "name": address.split("@")[0], "level": "member"}
    while True:
        answer = await admin.client.post(
            path, json={**body, "notify": False}, timeout=120
        )
        if answer.status_code != 429:
            break
        wait = min(float(answer.headers.get("Retry-After") or 60), 300)
        say(
            f"the invitations are limited: next try in {wait:.0f} s "
            "(rate_limit_enabled: false in nexus_config turns the limit off)"
        )
        await asyncio.sleep(wait)
    if answer.status_code >= 400:
        raise PerfError(f"{address}: HTTP {answer.status_code} {answer.text[:300]}")


async def seed_tasks(
    admin: Api, scenario: dict[str, Any], place: Place, workflow: int
) -> None:
    stages = shares(scenario["stages"], scenario["tasks"])
    low, high = scenario["description_characters"]

    async def one(number: int) -> None:
        rng = random.Random(number)
        made = await admin.ask(
            "POST",
            f"/api/work/projects/{place.projects[number % len(place.projects)]}/tasks",
            {
                "title": task_title(number),
                "description": text_of(rng, low, high),
                "stage": stages[number - 1],
                "workflow_id": workflow,
                "idempotency_key": f"perf-task-{number}",
            },
        )
        place.tasks[number] = int(made["id"])

    missing = [n for n in range(1, scenario["tasks"] + 1) if n not in place.tasks]
    if missing:
        say(f"making {len(missing)} tasks")
    await in_groups([lambda n=n: one(n) for n in missing], 6)
    for n in range(1, scenario["agents"] + 1):
        if n not in place.agent_tasks:
            made = await admin.ask(
                "POST",
                f"/api/work/projects/{place.projects[0]}/tasks",
                {
                    "title": agent_title(n),
                    "description": "Load test: an agent works here.",
                    "stage": "ready",
                    "idempotency_key": f"perf-agent-{n}",
                },
            )
            place.agent_tasks[n] = int(made["id"])


def people_addresses(count: int) -> list[str]:
    return perf.read_list(env("NEXUS_PERF_USERS")) or [
        f"perf-{n:03d}@example.org" for n in range(1, count + 1)
    ]


# -- the people ------------------------------------------------------------------------------


def tasks_of_change(change: dict[str, Any]) -> tuple[set[int], int | None]:
    """The tasks that a change names, and the project to read whole (``all``)."""
    if change.get("project") is None:
        return set(), None
    if change.get("all"):
        return set(), int(change["project"])
    ids = set()
    for document in change.get("documents") or []:
        first = str(document.get("id", "")).split(":", 1)[0]
        if document.get("collection") in TASK_DOCUMENTS and first.isdigit():
            ids.add(int(first))
    return ids, None


class Moves:
    """The moves in flight, to time how soon each open board hears one."""

    def __init__(self) -> None:
        self.sent: dict[int, float] = {}

    def heard(self, task: int, seen: dict[int, float]) -> float | None:
        """The time since the last move of ``task``, once for each board."""
        at = self.sent.get(task)
        if at is None or seen.get(task) == at:
            return None
        seen[task] = at
        return (time.monotonic() - at) * 1000


class PersonAtBoard:
    """A browser with the board of the workspace open: the stream of its changes, the reads
    that follow each change, and what the person does."""

    def __init__(
        self,
        api: Api,
        place: Place,
        scenario: dict[str, Any],
        moves: Moves,
        own: list[int],
        rng: random.Random,
        stop: asyncio.Event,
    ) -> None:
        self.api, self.place, self.scenario = api, place, scenario
        self.moves, self.own, self.rng, self.stop = moves, own, rng, stop
        self.all_tasks = list(place.tasks.values())
        self.stages: dict[int, str] = {}
        self.named: set[int] = set()
        self.reads: set[asyncio.Task[None]] = set()
        self.seen: dict[int, float] = {}
        self.board = f"/api/work/workspaces/{place.workspace}/board"

    async def run(self) -> None:
        # People do not all come in the same second.
        if await self.stopped(self.rng.uniform(0, self.scenario["think"][0])):
            return
        stream = asyncio.create_task(self.follow())
        try:
            await self.open_shell()
            while not await self.stopped(self.rng.uniform(*self.scenario["think"])):
                await self.act()
        finally:
            stream.cancel()
            await asyncio.gather(stream, *self.reads, return_exceptions=True)

    async def stopped(self, seconds: float) -> bool:
        try:
            await asyncio.wait_for(self.stop.wait(), timeout=seconds)
        except TimeoutError:
            return False
        return True

    async def open_shell(self) -> None:
        workspace = f"/api/work/workspaces/{self.place.workspace}"
        await asyncio.gather(
            self.api.timed("projects", "GET", f"{workspace}/projects"),
            self.api.timed("workflows", "GET", f"{workspace}/workflows"),
        )

    async def follow(self) -> None:
        """The stream: at each connect the whole board, then the tasks of each change."""
        path = f"{self.api.base}/api/work/workspaces/{self.place.workspace}/changes"
        while not self.stop.is_set():
            start = time.monotonic()
            try:
                async with self.api.client.stream(
                    "GET",
                    path,
                    headers={"Accept": "text/event-stream"},
                    timeout=httpx.Timeout(30, read=60),
                ) as answer:
                    self.api.record.add(
                        "stream.open",
                        answer.status_code,
                        (time.monotonic() - start) * 1000,
                    )
                    if answer.status_code == 200:
                        self.later(self.read_board())
                        await self.events(answer)
            except httpx.HTTPError as exc:
                self.api.record.add("stream.lost", 0, 0, error=type(exc).__name__)
            await asyncio.sleep(1)

    async def events(self, answer: httpx.Response) -> None:
        event = ""
        async for line in answer.aiter_lines():
            if line.startswith("event:"):
                event = line[6:].strip()
                if event == "reset":
                    self.later(self.read_board())
            elif line.startswith("data:") and event == "work.changed":
                self.changed(json.loads(line[5:]))

    def changed(self, change: dict[str, Any]) -> None:
        tasks, project = tasks_of_change(change)
        for task in tasks:
            ms = self.moves.heard(task, self.seen)
            if ms is not None:
                self.api.record.add("live.move_heard", 200, ms)
        if project is not None:
            self.later(self.read("board.project", f"?project_id={project}"))
        elif tasks:
            waits = bool(self.named)
            self.named |= tasks
            if not waits:
                self.later(self.read_named())

    def later(self, work: Any) -> None:
        task = asyncio.create_task(work)
        self.reads.add(task)
        task.add_done_callback(self.reads.discard)

    async def read_named(self) -> None:
        await asyncio.sleep(BOARD_READ_DELAY)
        named, self.named = sorted(self.named), set()
        await self.read(
            "board.tasks", "?" + "&".join(f"task_id={n}" for n in named[:100])
        )

    async def read_board(self) -> None:
        await self.read("board.read", "")

    async def read(self, name: str, query: str) -> None:
        # With each read, the page asks for the sessions that wait for the person. A person
        # with no right to agent sessions gets 404.
        waiting = f"/api/agent-sessions?workspace_id={self.place.workspace}&state=waiting&limit=100"
        (_, board), _ = await asyncio.gather(
            self.api.timed(name, "GET", self.board + query),
            self.api.timed("sessions.waiting", "GET", waiting, also_ok=(403, 404)),
        )
        for task in (board or {}).get("tasks", ()):
            self.stages[int(task["id"])] = task["stage"]

    async def act(self) -> None:
        actions = self.scenario["actions"]
        action = self.rng.choices(list(actions), list(actions.values()))[0]
        if action == "open_task":
            task = self.rng.choice(self.all_tasks)
            await asyncio.gather(
                self.api.timed("task.open", "GET", f"/api/work/tasks/{task}"),
                self.api.timed(
                    "task.landing",
                    "GET",
                    f"/api/work/tasks/{task}/landing",
                ),
            )
        elif action == "open_board":
            await asyncio.gather(self.open_shell(), self.read_board())
        elif action == "note":
            await self.api.timed(
                "task.note",
                "POST",
                f"/api/work/tasks/{self.rng.choice(self.own)}/notes",
                {"body": "Load test: a person's note."},
            )
        else:
            await self.move(self.rng.choice(self.own))

    async def move(self, task: int) -> None:
        """To the next of the stages that people move tasks between: the moves that need no approval, so that a member
        may make each. A task that is in none of them stays."""
        between = self.scenario["move_between"]
        if (now := self.stages.get(task)) not in between:
            return
        stage = between[(between.index(now) + 1) % len(between)]
        self.moves.sent[task] = time.monotonic()
        status, _ = await self.api.timed(
            "task.move", "POST", f"/api/work/tasks/{task}/move", {"stage": stage}
        )
        if status == 200:
            self.stages[task] = stage


# -- the agents ------------------------------------------------------------------------------


def calls_text(calls: Iterable[Iterable[Any]]) -> str:
    """The test agent's prompt: one line ``call <tool> <JSON>`` for each call."""
    return "\n".join(f"call {tool} {json.dumps(args)}" for tool, args in calls)


def tool_answers(events: Iterable[dict[str, Any]]) -> list[tuple[str, bool, float]]:
    """The answers that the test agent said: the tool, whether it failed, its time in ms
    (with ``FAKE_ACP_TIMES=1``)."""
    found = []
    for event in events:
        if event.get("kind") != "text":
            continue
        for line in str((event.get("data") or {}).get("text", "")).splitlines():
            match = re.match(r"(\w+): (\{.*\})$", line.strip())
            if not match:
                continue
            try:
                answer = json.loads(match.group(2))
            except ValueError:
                continue
            if "ms" in answer:
                failed = bool(answer.get("is_error") or answer.get("error"))
                found.append((match.group(1), failed, float(answer["ms"])))
    return found


class LiveAgent:
    """One run's agent: turn after turn, it calls the tools of its task over MCP."""

    def __init__(
        self,
        admin: Api,
        number: int,
        task: int,
        scenario: dict[str, Any],
        rng: random.Random,
    ) -> None:
        self.admin, self.number, self.task = admin, number, task
        self.scenario, self.rng = scenario, rng
        self.session = ""
        self.seq = 0

    async def state(self) -> str:
        found = await self.admin.ask("GET", f"/api/agent-sessions/{self.session}")
        return str(found["state"])

    async def start(self, seconds: float = 180) -> None:
        """Its agent live and idle: the one it has, else a new run."""
        last = await self.last_run()
        if last is None:
            await self.admin.ask(
                "POST", f"/api/work/tasks/{self.task}/move", {"stage": "in_progress"}
            )
        elif last["status"] in ("exited", "failed", "stopped"):
            await self.admin.ask(
                "POST", f"/api/work/tasks/{self.task}/runs", {"agent": last["agent"]}
            )
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            run = await self.last_run()
            if run is not None and run["status"] == "failed":
                raise PerfError(
                    f"The run of {agent_title(self.number)} failed: {run['error']}"
                )
            if run is not None and run["session_id"]:
                self.session = str(run["session_id"])
                if await self.state() == "idle":
                    self.seq = await self.end_of_events()
                    return
            await asyncio.sleep(1)
        raise PerfError(
            f"{agent_title(self.number)} is not live after {seconds:.0f} s: does the profile of "
            "Work's agents name the test agent, and is there a free place (max_live_agents)?"
        )

    async def last_run(self) -> dict[str, Any] | None:
        runs = items_of(
            await self.admin.ask("GET", f"/api/work/tasks/{self.task}/runs")
        )
        return max(runs, key=lambda r: r["started_at"]) if runs else None

    async def events(self, measured: bool = False) -> list[dict[str, Any]]:
        """What it said since the last read. ``measured``: a read that fails is an error of the run, not its end: the
        next one starts where this one did."""
        path = (
            f"/api/agent-sessions/{self.session}/events?limit=500&after_seq={self.seq}"
        )
        if measured:
            status, page = await self.admin.timed("agent.events", "GET", path)
            if status != 200:
                return []
        else:
            page = await self.admin.ask("GET", path)
        found = items_of(page)
        if found:
            self.seq = int(found[-1]["seq"])
        return found

    async def end_of_events(self) -> int:
        while await self.events():
            pass
        return self.seq

    async def run(self, stop: asyncio.Event) -> None:
        text = calls_text(self.scenario["agent_calls"])
        while not stop.is_set():
            status, _ = await self.admin.timed(
                "agent.prompt",
                "POST",
                f"/api/agent-sessions/{self.session}/prompt",
                {"content": text},
            )
            answers: list[tuple[str, bool, float]] = []
            wanted = len(self.scenario["agent_calls"]) if 0 < status < 400 else 0
            end = time.monotonic() + 60
            while len(answers) < wanted and time.monotonic() < end:
                await asyncio.sleep(0.5)
                answers += tool_answers(await self.events(measured=True))
            for tool, failed, ms in answers:
                self.admin.record.add(f"mcp.{tool}", 500 if failed else 200, ms)
            for _ in range(wanted - len(answers)):
                self.admin.record.add("mcp.no_answer", 0, 60_000, error="NoAnswer")
            try:
                await asyncio.wait_for(
                    stop.wait(), self.rng.uniform(*self.scenario["agent_pause"])
                )
            except TimeoutError:
                pass


# -- the saves -------------------------------------------------------------------------------


def with_more(document: dict[str, Any]) -> dict[str, Any]:
    """The policy with one statement more: each workspace's own reads of tasks."""
    more = {
        "sid": "PerfMore",
        "effect": "Allow",
        "actions": ["work:GetTask"],
        "resources": ["${scope}/work:project/*"],
    }
    kept = without_more(document)
    return {**kept, "statements": [*kept["statements"], more]}


def without_more(document: dict[str, Any]) -> dict[str, Any]:
    """The policy as it was, also after a run that stopped before it put it back."""
    kept = [s for s in document["statements"] if s.get("sid") != "PerfMore"]
    return {**document, "statements": kept}


async def save_offers(admin: Api, scenario: dict[str, Any], place: Place) -> None:
    """One save at each level: the feature is taken back and offered in turns, and ends as
    offered."""
    feature = scenario["save_feature"]
    for name, prefix in (
        ("workspace", f"/api/workspaces/{place.workspace}"),
        ("organization", f"/api/organizations/{place.organization}"),
        ("platform", "/api/platform"),
    ):
        status = 0
        try:
            for choice in ("nobody", "everyone"):
                status = 0
                status, _ = await admin.timed(
                    f"save.offer_{name}",
                    "PUT",
                    f"{prefix}/feature-access",
                    {"changes": [{"feature": feature, "choice": choice}]},
                    timeout=300,
                )
        finally:
            if status != 200:
                await offer(admin, prefix, [feature])


async def save_policies(admin: Api, scenario: dict[str, Any], place: Place) -> None:
    """The broadest policy that people hold edited and put back; a new small policy, given to
    a person, then removed."""
    name = scenario["save_policy"]
    found = await policies_of(admin)
    policy = next((p for p in found if p["name"] == name), None)
    if policy is None:
        raise PerfError(f"No policy {name!r} (save_policy of the scenario)")
    original, revision = without_more(policy["document"]), policy["revision"]
    status = 0
    try:
        for document in (with_more(original), original):
            status = 0
            status, saved = await admin.timed(
                "save.policy",
                "PUT",
                f"/api/iam/admin/policies/{policy['id']}",
                {"document": document, "expected_revision": revision},
                timeout=300,
            )
            if status != 200:
                break
            revision = saved["revision"]
    finally:
        if status != 200:
            await put_back(admin, policy["id"], original)
    status, made = await admin.timed(
        "save.new_policy",
        "POST",
        "/api/iam/admin/policies",
        {"name": SAVED, "document": small_policy()},
        timeout=300,
    )
    if status != 201:
        # It may be made, with no answer.
        for left in [p for p in await policies_of(admin) if p["name"] == SAVED]:
            await admin.ask(
                "DELETE", f"/api/iam/admin/policies/{left['id']}", ok=(404,)
            )
        return
    person = next(
        p["id"]
        for p in items_of(await admin.ask("GET", "/api/iam/admin/principals?kind=user"))
        if str(p.get("email") or "").startswith("perf-")
    )
    given = {"policy_id": made["id"], "principal_id": person, "scope": place.scope}
    await admin.timed(
        "save.attachment", "POST", "/api/iam/admin/attachments", given, timeout=300
    )
    # A policy that someone holds is not deleted: it is taken from the person first.
    detach = f"/api/iam/admin/attachments?{urlencode(given)}"
    await admin.ask("DELETE", detach, ok=(404,))
    await admin.ask("DELETE", f"/api/iam/admin/policies/{made['id']}")


async def put_back(admin: Api, policy: str, original: dict[str, Any]) -> None:
    """The policy as it was, over the revision that it has now. Written also when it reads as it was: a save with no
    answer may still come, and is refused then, for its older revision."""
    for left in (2, 1, 0):
        found = next(p for p in await policies_of(admin) if p["id"] == policy)
        saved = await admin.ask(
            "PUT",
            f"/api/iam/admin/policies/{policy}",
            {"document": original, "expected_revision": found["revision"]},
            ok=(409,) if left else (),
        )
        if isinstance(saved, dict) and "revision" in saved:
            return


async def save_round(admin: Api, scenario: dict[str, Any], place: Place) -> None:
    """One save of each kind. What is around them (a list, a put back) can fail too under load: an error of the run,
    not its end."""
    for saves in (save_offers, save_policies):
        try:
            await saves(admin, scenario, place)
        except (PerfError, httpx.HTTPError) as exc:
            say(f"a round of saves stopped: {exc!r}")
            admin.record.add("save.stopped", 0, 0, error=type(exc).__name__)


async def run_saves(
    admin: Api, scenario: dict[str, Any], place: Place, rounds: int
) -> None:
    for _ in range(rounds):
        await save_round(admin, scenario, place)


# -- the server ------------------------------------------------------------------------------


class ProcessSampler:
    """Processor and memory of the processes that no container holds (``abi dev up``):
    ``NEXUS_PERF_PIDS=api=123,nats=456``, each one with its children, read from /proc."""

    def __init__(self, pids: dict[str, int], proc: Path = Path("/proc")) -> None:
        self.pids, self.proc = pids, proc
        self.tick = os.sysconf("SC_CLK_TCK")
        self.page = os.sysconf("SC_PAGE_SIZE")
        self.last: dict[str, tuple[float, float]] = {}
        self.rows: list[tuple[int, str, float, float]] = []

    def family(self, pid: int) -> list[int]:
        parents: dict[int, list[int]] = {}
        for entry in self.proc.iterdir():
            if entry.name.isdigit():
                stat = self.stat(int(entry.name))
                if stat:
                    parents.setdefault(int(stat[1]), []).append(int(entry.name))
        found, todo = [], [pid]
        while todo:
            one = todo.pop()
            found.append(one)
            todo += parents.get(one, [])
        return found

    def stat(self, pid: int) -> list[str] | None:
        """The fields after the program's name (which may hold spaces)."""
        try:
            text = (self.proc / str(pid) / "stat").read_text()
        except OSError:
            return None
        return text.rsplit(")", 1)[1].split()

    def sample(self, stage: int) -> None:
        now = time.monotonic()
        for role, pid in self.pids.items():
            stats = [s for s in map(self.stat, self.family(pid)) if s]
            if not stats:
                continue
            used = sum(int(s[11]) + int(s[12]) for s in stats) / self.tick
            memory = sum(int(s[21]) for s in stats) * self.page
            before = self.last.get(role)
            self.last[role] = (now, used)
            if before is not None and now > before[0]:
                cpu = 100 * max(0.0, used - before[1]) / (now - before[0])
                self.rows.append((stage, role, cpu, memory))

    def summary(self, stage: int) -> dict[str, dict[str, float]]:
        out = {}
        for role in self.pids:
            rows = [r for r in self.rows if r[0] == stage and r[1] == role]
            if rows:
                out[role] = {
                    "cpu_avg": sum(r[2] for r in rows) / len(rows),
                    "cpu_max": max(r[2] for r in rows),
                    "mem_max": max(r[3] for r in rows),
                }
        return out


# -- the report ------------------------------------------------------------------------------


def verdicts(
    samples: list[Sample], targets: dict[str, Any], needs: Iterable[str] = ()
) -> list[dict[str, Any]]:
    """Each kind of call of each target: whether 95 % of its calls are within it. Each kind has its own result: the
    quick ones do not hide a slow one. More than 1 % of errors: not met. No call: not met when the part ``needs`` the
    target, else no row."""
    out = []
    for name, call, target in [
        (n, c, t) for n, t in targets.items() for c in t["calls"]
    ]:
        inside = [s for s in samples if s.name == call]
        if not inside and name not in needs:
            continue
        stats = perf.stats_of(inside, 1)
        met = bool(inside) and stats.p95 <= target["p95_ms"] and stats.error_rate <= 1
        out.append(
            {
                "target": name,
                "call": call,
                "limit_ms": target["p95_ms"],
                "calls": stats.count,
                "p50_ms": stats.p50,
                "p95_ms": stats.p95,
                "max_ms": stats.max,
                "errors": stats.errors,
                "met": met,
            }
        )
    return out


def render(result: dict[str, Any]) -> str:
    spec = result["scenario"]
    lines = [
        f"# Load test of Work, {result['when']}",
        "",
        f"- {spec['people']} people with a board open, {spec['tasks']} tasks, "
        + f"{spec['agents']} live agents",
        "- Each person does something every {:g} to {:g} s".format(*spec["think"]),
        f"- Access store: {result['store']['policies']} policies, "
        + f"{result['store']['attachments']} attachments, "
        + f"{result['store']['containers']} containers",
        "",
        "| Part | Target | Limit ms | Calls | p50 ms | p95 ms | Max ms | Errors | Result |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for part in result["parts"]:
        for row in part["verdicts"]:
            times = [f"{row[k]:.0f}" for k in ("p50_ms", "p95_ms", "max_ms")]
            said = "met" if row["met"] else "**not met**"
            if not row["calls"]:
                times, said = ["-"] * 3, "**not measured**"
            lines.append(
                f"| {part['name']} | {row['target']}: `{row['call']}` | {row['limit_ms']} | "
                f"{row['calls']} | {' | '.join(times)} | {row['errors']} | {said} |"
            )
    for part in result["parts"]:
        lines += [
            "",
            f"## {part['name']} ({part['seconds']:.0f} s)",
            "",
            "| Call | Calls | p50 ms | p95 ms | p99 ms | Max ms | Errors | Average kB |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for name, s in sorted(part["calls"].items()):
            lines.append(
                f"| `{name}` | {s['count']} | {s['p50']:.0f} | {s['p95']:.0f} | {s['p99']:.0f} | "
                f"{s['max']:.0f} | {s['errors']} | {s['mean_bytes'] / 1024:.1f} |"
            )
        for role, s in part["server"].items():
            lines.append("") if role == next(iter(part["server"])) else None
            lines.append(
                f"- {role}: processor {s['cpu_avg']:.0f} % on average, {s['cpu_max']:.0f} % at most "
                f"(100 % is one core); memory {s['mem_max'] / 1e6:.0f} MB at most"
            )
        for row in part["errors"]:
            lines.append(
                f"- error: `{row['name']}` {row['status'] or row['error']}, {row['count']} times"
            )
        lines += [f"- stopped before the end: {text}" for text in part["stopped"]]
    return "\n".join(lines) + "\n"


# -- commands --------------------------------------------------------------------------------


def chosen(scenario: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    """The scenario with the numbers of the command line."""
    given = {
        k: getattr(args, k)
        for k in ("people", "agents", "tasks", "seconds", "think", "saves")
        if getattr(args, k, None) is not None
    }
    return {**scenario, **given}


def store_of_sessions() -> perf.SessionStore:
    return perf.SessionStore(
        Path(env("NEXUS_PERF_SESSIONS", str(perf.DEFAULT_SESSIONS)) or "")
    )


async def signed_in(base: str, addresses: list[str]) -> dict[str, perf.Session]:
    return await perf.sign_in_all(
        base,
        addresses,
        perf.code_source(env("NEXUS_PERF_CODE_SOURCE")),
        store_of_sessions(),
        log=lambda text: None if text.endswith("signed in") else say(text),
    )


class Run:
    """The parts that are measured, each one a stage of the record."""

    def __init__(self, scenario: dict[str, Any], samplers: list[Any]) -> None:
        self.scenario, self.samplers = scenario, samplers
        self.record = Record()
        self.parts: list[dict[str, Any]] = []
        self.stopped: list[str] = []  # the people and agents that stopped in this part

    @property
    def met(self) -> bool:
        """Each target of each part, by calls that were made, with everybody there to its end."""
        return bool(self.parts) and all(
            not p["stopped"] and all(v["met"] for v in p["verdicts"])
            for p in self.parts
        )

    async def part(
        self,
        name: str,
        work: Callable[[], Awaitable[None]],
        needs: Iterable[str] = (),
    ) -> None:
        """``needs``: the targets that this part measures: with no call, they are not met."""
        self.stopped = []
        number = self.record.stage = len(self.parts)
        say(f"{name}...")
        done = asyncio.Event()

        async def sample() -> None:
            while not done.is_set():
                for sampler in self.samplers:
                    await asyncio.to_thread(sampler.sample, number)
                try:
                    await asyncio.wait_for(done.wait(), 3)
                except TimeoutError:
                    pass

        sampling = asyncio.create_task(sample())
        start = time.monotonic()
        try:
            await work()
        finally:
            seconds = time.monotonic() - start
            done.set()
            await sampling
        inside = [s for s in self.record.samples if s.stage == number]
        _, calls, errors = perf.summarize(
            inside, [perf.Stage(0, seconds)], [(0, seconds)]
        )
        server: dict[str, Any] = {}
        for sampler in self.samplers:
            server |= sampler.summary(number)
        self.parts.append(
            {
                "name": name,
                "seconds": seconds,
                "verdicts": verdicts(inside, self.scenario["targets"], needs),
                "calls": {k: perf.stats_json(v) for k, v in calls.items()},
                "errors": errors,
                "server": server,
                "stopped": self.stopped,
            }
        )


class ContainerSampler:
    """``docker stats`` of ``NEXUS_PERF_CONTAINERS`` (``role=container``), read only."""

    def __init__(self, containers: dict[str, str]) -> None:
        self.sampler = perf.Sampler(containers)
        self.rows: list[tuple[int, dict[str, dict[str, float]]]] = []

    def sample(self, stage: int) -> None:
        self.rows.append((stage, self.sampler.docker_stats()))

    def summary(self, stage: int) -> dict[str, dict[str, float]]:
        out = {}
        for role in self.sampler.containers:
            rows = [r[role] for n, r in self.rows if n == stage and role in r]
            if rows:
                out[role] = {
                    "cpu_avg": sum(r["cpu"] for r in rows) / len(rows),
                    "cpu_max": max(r["cpu"] for r in rows),
                    "mem_max": max(r["mem"] for r in rows),
                }
        return out


def samplers() -> list[Any]:
    found: list[Any] = []
    pids = perf.read_list(env("NEXUS_PERF_PIDS"))
    if pids:
        pairs = (p.split("=", 1) for p in pids)
        found.append(ProcessSampler({role: int(pid) for role, pid in pairs}))
    if env("NEXUS_PERF_CONTAINERS"):
        found.append(ContainerSampler(perf.default_containers()))
    return found


async def work_load(
    run: Run,
    place: Place,
    people: list[Api],
    admin: Api,
    agents: list[LiveAgent],
    saves_every: float | None = None,
) -> None:
    """The people and the agents (live already) for ``seconds``; an admin's saves with them when asked."""
    scenario, stop, moves = run.scenario, asyncio.Event(), Moves()
    numbers = sorted(place.tasks)
    # Each person moves and notes tasks of their own: no two people move one at once. They
    # are taken from the columns that people move tasks between.
    stages = shares(scenario["stages"], len(numbers))
    movable = [
        place.tasks[n]
        for n, s in zip(numbers, stages, strict=True)
        if s in scenario["move_between"]
    ]
    tasks: list[asyncio.Task[None]] = []
    for n, api in enumerate(people):
        person = PersonAtBoard(
            api,
            place,
            scenario,
            moves,
            movable[n :: len(people)] or movable,
            random.Random(n),
            stop,
        )
        tasks.append(asyncio.create_task(person.run()))
        await asyncio.sleep(scenario["ramp_up"] / max(1, len(people)))
    tasks += [asyncio.create_task(agent.run(stop)) for agent in agents]

    async def saves() -> None:
        while not stop.is_set():
            await save_round(admin, scenario, place)
            await asyncio.sleep(saves_every or 0)

    if saves_every is not None:
        tasks.append(asyncio.create_task(saves()))
    await asyncio.sleep(scenario["seconds"])
    stop.set()
    # What was measured is kept: the report names who stopped, and the run is not met.
    run.stopped += [
        repr(r)
        for r in await asyncio.gather(*tasks, return_exceptions=True)
        if isinstance(r, Exception)
    ]


async def command(args: argparse.Namespace) -> int:
    base = perf.api_url()
    guard_writes(base)
    scenario = chosen(json.loads(Path(args.scenario).read_text()), args)
    if args.command in ("all", "seed"):
        await seed(base, scenario, lambda a: signed_in(base, a))
    if args.command == "seed":
        return 0
    address = env("NEXUS_PERF_ADMIN")
    if not address:
        raise PerfError("Set NEXUS_PERF_ADMIN, the address of a platform admin")
    run = Run(scenario, samplers())
    admin = await Api.of(base, run.record, (await signed_in(base, [address]))[address])
    people: list[Api] = []
    try:
        place = await find_place(admin, scenario)
        if place is None or not place.tasks:
            raise PerfError("Nothing is seeded: run `seed` (or `all`) first")
        if args.command == "clean":
            return await clean(admin, scenario, place)
        if args.command in ("all", "load"):
            addresses = people_addresses(scenario["people"])[: scenario["people"]]
            found = await signed_in(base, addresses)
            people = [await Api.of(base, run.record, found[a]) for a in addresses]
            agents = await make_agents_live(admin, scenario, place)
            seen = ("board", "move") if people else ()
            await run.part(
                "People and agents",
                lambda: work_load(run, place, people, admin, agents),
                seen,
            )
        if args.command in ("all", "saves"):
            await run.part(
                "Saves alone",
                lambda: run_saves(admin, scenario, place, scenario["saves"]),
                ("save",),
            )
        if args.command in ("all", "load") and args.saves_every is not None:
            await run.part(
                "People and agents, with saves",
                lambda: work_load(run, place, people, admin, agents, args.saves_every),
                (*seen, "save"),
            )
        size = await store_size(admin)
        size["containers"] += len(place.projects)
    finally:
        await asyncio.gather(*(a.client.aclose() for a in [admin, *people]))
    result = {
        "when": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "scenario": scenario,
        "store": size,
        "parts": run.parts,
    }
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (out / f"work-{stamp}.json").write_text(json.dumps(result, indent=1))
    report = render(result)
    (out / f"work-{stamp}.md").write_text(report)
    print(report)
    print(f"Wrote {out / f'work-{stamp}.md'} and .json")
    return 0 if run.met else 1


async def make_agents_live(
    admin: Api, scenario: dict[str, Any], place: Place
) -> list[LiveAgent]:
    """Before the measured part: a sandbox takes many seconds to start."""
    agents = [
        LiveAgent(admin, n, task, scenario, random.Random(n))
        for n, task in sorted(place.agent_tasks.items())[: scenario["agents"]]
    ]
    say(f"{len(agents)} agents start...")
    await asyncio.gather(*(a.start() for a in agents))
    return agents


async def clean(admin: Api, scenario: dict[str, Any], place: Place) -> int:
    """The agents' sessions closed, so that their sandboxes go. The workspace stays: remove
    the stack, or archive it, when it is not a stack of its own."""
    for n, task in sorted(place.agent_tasks.items()):
        run = await LiveAgent(admin, n, task, scenario, random.Random(n)).last_run()
        if run is not None and run["session_id"]:
            await admin.ask(
                "POST",
                f"/api/agent-sessions/{run['session_id']}/close",
                ok=(404, 409),
            )
    say("the agents' sessions are closed")
    return 0


def seconds_between(text: str) -> list[float]:
    """``20-60``: from 20 to 60 s. ``30``: 30 s each time."""
    low, _, high = text.partition("-")
    between = [float(low), float(high or low)]
    if not 0 < between[0] <= between[1]:
        raise ValueError(text)
    return between


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    root.add_argument("command", choices=["all", "seed", "load", "saves", "clean"])
    root.add_argument("--scenario", default=str(DEFAULT_SCENARIO))
    root.add_argument("--people", type=int)
    root.add_argument("--agents", type=int, help="live agents (0: none)")
    root.add_argument("--tasks", type=int)
    root.add_argument("--seconds", type=float, help="of each part with the people")
    root.add_argument(
        "--think", type=seconds_between, help="of a person between two acts: 20-60"
    )
    root.add_argument("--saves", type=int, help="rounds of saves, one of each kind")
    root.add_argument(
        "--saves-every",
        type=float,
        help="one more part: an admin saves while the people work, with this pause (seconds)",
    )
    root.add_argument("--out", default=env("NEXUS_PERF_OUT", str(perf.DEFAULT_OUT)))
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    perf.resolve_localhost_names()
    try:
        return asyncio.run(command(args))
    except PerfError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except httpx.TransportError as exc:
        print(f"error: the API does not answer: {type(exc).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
