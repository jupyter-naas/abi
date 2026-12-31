"""Unit tests of the Work load tool: no stack, every HTTP exchange is mocked."""

import asyncio
import json
import random
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent))  # as `uv run work_perf.py` has it

import nexus_perf as perf
import work_perf as work

SCENARIO = json.loads(Path(work.DEFAULT_SCENARIO).read_text())
BASE = "http://localhost:9879"
STORE = {"policies": 76, "attachments": 150, "containers": 24}


def api(handle, record: work.Record | None = None) -> work.Api:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    return work.Api(BASE, record or work.Record(), client, "perf-001@example.org")


def sample(name: str, ms: float, status: int = 200) -> perf.Sample:
    return perf.Sample(0, 0, name, status, ms, 10)


# -- where it may run ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "here"),
    [
        ("http://localhost:9879", True),
        ("https://api.localhost", True),
        ("http://127.0.0.1:9879", True),
        ("https://api.example.org", False),
        ("https://localhost.example.org", False),
        ("http://10.0.0.4", False),
    ],
)
def test_only_this_machine_is_written_to_without_a_word(monkeypatch, url, here):
    monkeypatch.setenv(perf.ALLOW_ENV, "1")
    monkeypatch.delenv(work.ALLOW_WRITES, raising=False)
    assert work.is_this_machine(url) is here
    if here:
        work.guard_writes(url)
    else:
        with pytest.raises(perf.PerfError, match=work.ALLOW_WRITES):
            work.guard_writes(url)
        monkeypatch.setenv(work.ALLOW_WRITES, "1")
        work.guard_writes(url)


def test_the_load_is_asked_for_on_this_machine_too(monkeypatch):
    monkeypatch.delenv(perf.ALLOW_ENV, raising=False)
    with pytest.raises(perf.PerfError, match=perf.ALLOW_ENV):
        work.guard_writes(BASE)


# -- the scenario and the seed ---------------------------------------------------------


def test_the_scenario_names_what_the_targets_measure():
    names = {c for t in SCENARIO["targets"].values() for c in t["calls"]}
    source = Path(work.__file__).read_text()
    for name in names:
        prefix = "save.offer_" if name.startswith("save.offer_") else name
        assert f'"{prefix}' in source, name
    assert set(SCENARIO["move_between"]) <= set(SCENARIO["stages"])


def test_the_tasks_have_the_stages_at_their_shares():
    stages = work.shares(SCENARIO["stages"], 1000)
    total = sum(SCENARIO["stages"].values())
    for stage, share in SCENARIO["stages"].items():
        assert abs(stages.count(stage) - 1000 * share / total) <= 1
    assert stages == work.shares(SCENARIO["stages"], 1000)  # the same at each run


def test_a_text_has_its_size():
    for seed in range(20):
        assert 200 <= len(work.text_of(random.Random(seed), 200, 400)) <= 400


def test_the_policies_come_in_pages():
    async def run() -> list[dict]:
        def handle(request: httpx.Request) -> httpx.Response:
            if request.url.params.get("after") == "b":
                return httpx.Response(
                    200, json={"items": [{"id": "c"}], "next_after": None}
                )
            return httpx.Response(
                200, json={"items": [{"id": "a"}, {"id": "b"}], "next_after": "b"}
            )

        return await work.policies_of(api(handle))

    assert [p["id"] for p in asyncio.run(run())] == ["a", "b", "c"]


def test_a_read_waits_for_a_service_that_starts(monkeypatch):
    monkeypatch.setattr(work, "READY_PAUSE", 0)
    answers = [httpx.Response(503), httpx.Response(200, json={"items": []})]
    asked = asyncio.run(api(lambda _: answers.pop(0)).ask("GET", "/projects"))
    assert asked == {"items": []} and not answers
    # A write is not sent twice, and a wait ends.
    with pytest.raises(perf.PerfError, match="503"):
        asyncio.run(api(lambda _: httpx.Response(503)).ask("POST", "/projects", {}))
    monkeypatch.setattr(work, "READY_WITHIN", 0)
    with pytest.raises(perf.PerfError, match="503"):
        asyncio.run(api(lambda _: httpx.Response(503)).ask("GET", "/projects"))


def test_the_place_is_read_from_the_stack():
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/workspaces":
            return httpx.Response(
                200, json=[{"id": "ws-1", "slug": "perf-work", "organization_id": "o"}]
            )
        if path.endswith("/projects"):
            return httpx.Response(200, json={"items": [{"id": 4}, {"id": 2}]})
        titles = ["Perf task 0007", "Perf agent 1", "A person's own task"]
        return httpx.Response(
            200, json={"tasks": [{"id": n, "title": t} for n, t in enumerate(titles)]}
        )

    place = asyncio.run(work.find_place(api(handle), SCENARIO))
    assert place == work.Place("ws-1", "o", [2, 4], {7: 0}, {1: 1})


# -- the people ------------------------------------------------------------------------


def test_a_change_names_its_tasks():
    change = {
        "project": 3,
        "documents": [
            {"collection": "task_cards", "id": "7"},
            {"collection": "task_events", "id": "8:12"},
            {"collection": "schedules", "id": "3:1"},
        ],
    }
    assert work.tasks_of_change(change) == ({7, 8}, None)
    assert work.tasks_of_change({"project": 3, "all": True}) == (set(), 3)
    assert work.tasks_of_change({"project": None, "all": True}) == (set(), None)


def test_a_board_hears_each_move_once():
    moves, seen = work.Moves(), {}
    assert moves.heard(7, seen) is None
    moves.sent[7] = time.monotonic() - 0.2
    first = moves.heard(7, seen)
    assert first is not None and first >= 200
    assert moves.heard(7, seen) is None  # a second document of the same move
    moves.sent[7] = time.monotonic()
    assert moves.heard(7, seen) is not None


def test_a_person_reads_the_board_then_what_changed():
    """At the stream's start the whole board; the changes of 250 ms share one read."""
    asked: list[str] = []
    change = {
        "workspace": "ws",
        "project": 1,
        "documents": [{"collection": "task_cards", "id": "7", "version": 2}],
    }
    other = {**change, "documents": [{"collection": "runs", "id": "9:r1"}]}
    text = "".join(
        f"event: work.changed\ndata: {json.dumps(c)}\n\n" for c in (change, other)
    )

    def handle(request: httpx.Request) -> httpx.Response:
        asked.append(
            f"{request.method} {request.url.path}?{request.url.query.decode()}"
        )
        if request.url.path.endswith("/changes"):
            return httpx.Response(200, text=text)
        if request.url.path.startswith("/api/agent-sessions"):
            return httpx.Response(404, json={"detail": "Not found"})
        return httpx.Response(200, json={"tasks": [{"id": 7, "stage": "ready"}]})

    async def run() -> work.Record:
        record, stop = work.Record(), asyncio.Event()
        place = work.Place("ws", "o", [1], {1: 7}, {})
        person = work.PersonAtBoard(
            api(handle, record),
            place,
            {**SCENARIO, "think": [0.01, 9]},
            work.Moves(),
            [7],
            random.Random(1),
            stop,
        )
        running = asyncio.create_task(person.run())
        await asyncio.sleep(0.6)
        stop.set()
        await running
        return record

    record = asyncio.run(run())
    named = [a for a in asked if "task_id=" in a]
    assert named == ["GET /api/work/workspaces/ws/board?task_id=7&task_id=9"]
    names = [s.name for s in record.samples]
    assert names.count("board.read") == 1 and names.count("board.tasks") == 1
    assert not [
        s for s in record.samples if s.failed
    ]  # a 404 of the sessions is not one


def test_a_move_goes_to_the_next_stage():
    sent: list[dict] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"id": 7})

    async def run() -> None:
        person = work.PersonAtBoard(
            api(handle),
            work.Place("ws", "o", [1], {1: 7}, {}),
            SCENARIO,
            work.Moves(),
            [7],
            random.Random(1),
            asyncio.Event(),
        )
        person.stages.update({7: "in_progress", 8: "done"})
        for _ in range(3):
            await person.move(7)
        await person.move(8)  # not one that people move

    asyncio.run(run())
    assert [s["stage"] for s in sent] == ["review", "in_progress", "review"]


# -- the agents ------------------------------------------------------------------------


def test_the_agents_answers_give_the_time_of_each_call():
    text = '{"is_error": false, "text": "ok", "data": null, "ms": 41.5}'
    events = [
        {"kind": "text", "data": {"text": f"task_show: {text}"}},
        {"kind": "text", "data": {"text": 'task_note: {"is_error": true, "ms": 9}'}},
        {"kind": "text", "data": {"text": 'task_note: {"error": "HTTPStatusError"}'}},
        {"kind": "turn_end", "data": {}},
    ]
    assert work.tool_answers(events) == [
        ("task_show", False, 41.5),
        ("task_note", True, 9.0),
    ]
    assert work.calls_text([["task_show", {}]]) == "call task_show {}"


def test_a_failed_poll_of_an_agent_is_an_error_and_not_the_end():
    """The API is full: a read of the events may time out. The next one starts where it did."""
    asked: list[str] = []
    answer = 'task_show: {"is_error": false, "ms": 5}'

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(202, json={})
        asked.append(str(request.url.params["after_seq"]))
        if len(asked) == 1:
            raise httpx.ReadTimeout("full")
        if len(asked) == 2:
            return httpx.Response(500)
        return httpx.Response(
            200, json={"items": [{"seq": 9, "kind": "text", "data": {"text": answer}}]}
        )

    async def run() -> work.Record:
        record, stop = work.Record(), asyncio.Event()
        scenario = {
            **SCENARIO,
            "agent_calls": [["task_show", {}]],
            "agent_pause": [9, 9],
        }
        agent = work.LiveAgent(api(handle, record), 1, 7, scenario, random.Random(1))
        agent.seq = 4
        running = asyncio.create_task(agent.run(stop))
        while not [s for s in record.samples if s.name == "mcp.task_show"]:
            await asyncio.sleep(0.05)
        stop.set()
        await running
        return record

    record = asyncio.run(asyncio.wait_for(run(), 10))
    assert asked == ["4", "4", "4"]
    polls = [s.failed for s in record.samples if s.name == "agent.events"]
    assert polls == [True, True, False]


# -- the saves -------------------------------------------------------------------------


class Access:
    """The access store of a stack: a policy, and the offers. ``lost``: the writes (counted from 1) with no answer;
    they are done, as when the answer is late."""

    def __init__(self, lost: tuple[int, ...]) -> None:
        kept = {
            "sid": "Features",
            "effect": "Allow",
            "actions": ["a"],
            "resources": ["*"],
        }
        self.original = {"version": "1", "statements": [kept]}
        self.policies = {
            "pol_1": {
                "id": "pol_1",
                "name": "Member access",
                "revision": 3,
                "document": self.original,
            }
        }
        self.offers: dict[str, str] = {}
        self.lost, self.writes = lost, 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET":
            if path.endswith("/principals"):
                people = [{"id": "u", "email": "perf-001@example.org"}]
                return httpx.Response(200, json={"items": people})
            return httpx.Response(200, json={"items": list(self.policies.values())})
        self.writes += 1
        answer = self.write(request, path)
        if self.writes in self.lost:
            raise httpx.ReadTimeout("late")
        return answer

    def write(self, request: httpx.Request, path: str) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        if path.endswith("/feature-access"):
            self.offers[path] = body["changes"][0]["choice"]
            return httpx.Response(200, json={})
        if request.method == "DELETE":
            self.policies.pop(path.rsplit("/", 1)[1], None)
            return httpx.Response(204)
        if request.method == "PUT":
            policy = self.policies[path.rsplit("/", 1)[1]]
            if body["expected_revision"] != policy["revision"]:
                return httpx.Response(409, json={"detail": "conflict"})
            policy |= {
                "document": body["document"],
                "revision": policy["revision"] + 1,
            }
            return httpx.Response(200, json={"revision": policy["revision"]})
        if path.endswith("/policies"):
            self.policies["pol_2"] = {"id": "pol_2", "revision": 1, **body}
            return httpx.Response(201, json={"id": "pol_2"})
        return httpx.Response(201, json={})


@pytest.mark.parametrize("lost", range(1, 13))
def test_a_save_with_no_answer_leaves_the_access_as_it_was(lost):
    access, record = Access((lost,)), work.Record()
    place = work.Place("ws", "o", [], {}, {})

    asyncio.run(work.save_round(api(access, record), SCENARIO, place))

    assert set(access.offers.values()) == {"everyone"} and len(access.offers) == 3
    assert access.policies["pol_1"]["document"] == access.original
    if lost <= 10:  # the last two are the removal itself
        assert list(access.policies) == ["pol_1"]


def test_a_policy_left_changed_by_a_run_that_stopped_is_put_right():
    access = Access(())
    access.policies["pol_1"]["document"] = work.with_more(access.original)
    place = work.Place("ws", "o", [], {}, {})

    asyncio.run(work.save_policies(api(access), SCENARIO, place))

    assert access.policies["pol_1"]["document"] == access.original


def test_a_policy_edited_is_put_back():
    kept = {"sid": "Features", "effect": "Allow", "actions": ["a"], "resources": ["*"]}
    policy = {
        "id": "pol_1",
        "name": "Member access",
        "revision": 3,
        "document": {"version": "1", "statements": [kept]},
    }
    deleted: list[str] = []
    puts: list[dict] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            puts.append(json.loads(request.content))
            return httpx.Response(200, json={"revision": 3 + len(puts)})
        if request.method == "DELETE":
            deleted.append(str(request.url).split("/admin/")[1])
            return httpx.Response(204)
        if request.method == "POST" and request.url.path.endswith("/policies"):
            return httpx.Response(201, json={"id": "pol_2"})
        if request.url.path.endswith("/principals"):
            return httpx.Response(
                200, json={"items": [{"id": "u", "email": "perf-001@example.org"}]}
            )
        return httpx.Response(200, json={"items": [policy], "next_after": None})

    record = work.Record()
    place = work.Place("ws", "o", [], {}, {})
    asyncio.run(work.save_policies(api(handle, record), SCENARIO, place))
    # Nothing is left: the policy is taken from the person, then deleted.
    given = {"policy_id": "pol_2", "principal_id": "u", "scope": place.scope}
    assert deleted == [f"attachments?{urlencode(given)}", "policies/pol_2"]
    assert [p["expected_revision"] for p in puts] == [3, 4]
    assert len(puts[0]["document"]["statements"]) == 2
    assert puts[1]["document"] == policy["document"]
    assert [s.name for s in record.samples] == [
        "save.policy",
        "save.policy",
        "save.new_policy",
        "save.attachment",
    ]


# -- the server and the report ---------------------------------------------------------


def test_the_processes_are_read_with_their_children(tmp_path):
    def stat(pid: int, parent: int, ticks: int, pages: int) -> None:
        folder = tmp_path / str(pid)
        folder.mkdir(exist_ok=True)
        fields = ["S", str(parent), *["0"] * 9, str(ticks), "0", *["0"] * 8, str(pages)]
        (folder / "stat").write_text(f"{pid} (a (b) c) {' '.join(fields)}")

    stat(10, 1, 100, 5)
    stat(11, 10, 50, 7)
    stat(12, 1, 999, 99)
    sampler = work.ProcessSampler({"api": 10}, proc=tmp_path)
    sampler.sample(0)
    assert sampler.summary(0) == {}  # one reading gives no rate
    time.sleep(0.05)
    stat(11, 10, 50 + sampler.tick, 7)
    sampler.sample(0)
    found = sampler.summary(0)["api"]
    assert found["cpu_avg"] > 100  # one second of processor in 0.05 s
    assert found["mem_max"] == 12 * sampler.page


@pytest.mark.parametrize(
    ("samples", "met"),
    [
        ([sample("board.read", 400)] * 20, True),
        ([sample("board.read", 400)] * 18 + [sample("board.read", 900)] * 2, False),
        ([sample("board.read", 100)] * 90 + [sample("board.read", 1, 500)] * 2, False),
    ],
)
def test_a_target_is_met_by_95_percent_of_its_calls_and_few_errors(samples, met):
    (found,) = work.verdicts(samples, {"board": SCENARIO["targets"]["board"]})
    assert found["call"] == "board.read" and found["met"] is met


def test_a_slow_kind_of_save_is_not_hidden_by_the_quick_ones():
    samples = [sample("save.policy", 200)] * 95 + [
        sample("save.offer_organization", ms) for ms in (900, 900, 11_000)
    ]
    found = work.verdicts(samples, SCENARIO["targets"])
    assert {v["call"]: v["met"] for v in found} == {
        "save.policy": True,
        "save.offer_organization": False,
    }


@pytest.mark.parametrize(
    ("needs", "called", "met"),
    [
        (("board", "move"), (), False),  # nobody read or moved: nothing was measured
        (("move",), ("board.read",), False),
        (("move",), ("board.read", "task.move"), True),
        ((), ("board.read",), True),  # this part does not measure the moves
    ],
)
def test_a_part_with_no_call_for_a_target_is_not_met(needs, called, met):
    async def run() -> work.Run:
        run = work.Run(SCENARIO, [])

        async def part() -> None:
            for name in called:
                run.record.add(name, 200, 10)

        await run.part("People", part, needs)
        return run

    run = asyncio.run(run())
    text = work.render(
        {"when": "now", "scenario": SCENARIO, "store": STORE, "parts": run.parts}
    )
    assert run.met is met
    assert ("**not measured**" in text) is not met


def test_who_stopped_is_in_the_report_and_the_run_goes_on():
    async def run() -> work.Run:
        run = work.Run({**SCENARIO, "seconds": 0.05, "ramp_up": 0}, [])
        place = work.Place("ws", "o", [1], {1: 7}, {})

        class Broken(work.LiveAgent):
            async def run(self, stop):
                raise ValueError("no session")

        admin = api(lambda _: httpx.Response(200, json={}), run.record)
        agent = Broken(admin, 1, 7, SCENARIO, random.Random(1))

        async def part() -> None:
            run.record.add("board.read", 200, 10)
            await work.work_load(run, place, [], admin, [agent])

        await run.part("People", part)
        return run

    run = asyncio.run(run())
    text = work.render(
        {"when": "now", "scenario": SCENARIO, "store": STORE, "parts": run.parts}
    )
    assert "| People | board: `board.read` | 500 | 1 | 10 | 10 | 10 | 0 | met |" in text
    assert "- stopped before the end: ValueError('no session')" in text
    assert not run.met


def test_the_report_says_each_target_and_each_error():
    async def run() -> work.Run:
        run = work.Run(SCENARIO, [])

        async def part() -> None:
            run.record.add("board.read", 200, 120, 2048)
            run.record.add("task.move", 500, 700)

        await run.part("People and agents", part)
        return run

    run = asyncio.run(run())
    text = work.render(
        {
            "when": "now",
            "scenario": SCENARIO,
            "store": STORE,
            "parts": run.parts,
        }
    )
    assert (
        "| People and agents | board: `board.read` | 500 | 1 | 120 | 120 | 120 | 0 | met |"
        in text
    )
    assert "| move: `task.move` | 300 | 1 | 700 | 700 | 700 | 1 | **not met** |" in text
    assert "- error: `task.move` 500, 1 times" in text


def test_the_pace_of_the_people_is_an_option():
    chosen = work.chosen(
        SCENARIO, work.parser().parse_args(["load", "--think", "5-15"])
    )
    assert chosen["think"] == [5, 15]
    assert SCENARIO["think"] == [20, 60]
    assert work.seconds_between("30") == [30, 30]
    with pytest.raises(SystemExit):
        work.parser().parse_args(["load", "--think", "9-3"])


def test_an_api_that_does_not_answer_is_one_line_not_a_trace(monkeypatch, capsys):
    async def away(args):
        raise httpx.ConnectError("All connection attempts failed")

    monkeypatch.setattr(work, "command", away)

    assert work.main(["load"]) == 2
    assert capsys.readouterr().err == "error: the API does not answer: ConnectError\n"
