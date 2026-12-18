"""Unit tests of the load-test tool: no stack, every HTTP exchange is mocked."""

import asyncio
import importlib.util
import json
import sys
import time
from pathlib import Path

import httpx
import pytest
import yaml

_spec = importlib.util.spec_from_file_location(
    "nexus_perf", Path(__file__).with_name("nexus_perf.py")
)
perf = importlib.util.module_from_spec(_spec)
sys.modules["nexus_perf"] = perf
_spec.loader.exec_module(perf)

API = "https://api.example.org"
WEB = "https://nexus.example.org"
CODE_PAGE = """<!doctype html><form method="post" action="https://api.example.org/idp/login/code" autocomplete="off">
<input type="hidden" name="csrf" value="tok&amp;1">
<input type="hidden" name="email" value="perf-001@example.org">
<input id="code" class="code" name="code" type="text" inputmode="numeric"></form>"""


class FixedCodes(perf.CodeSource):
    def __init__(self, code: str = "12345678") -> None:
        self.asked: list[str] = []
        self.value = code

    async def code(self, address: str, since: float) -> str | None:
        self.asked.append(address)
        return self.value


def identity_provider(
    posted: list[dict[str, str]],
    *,
    limit: bool = False,
    refuse: bool = False,
    nexus: str = API,
):
    """The login, the provider's code page and the callback, as the stack answers them.
    ``nexus``: where Nexus is served (its login and callback); the provider is on API."""

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/auth/oidc/login":
            assert request.url.params["email"] == "perf-001@example.org"
            return httpx.Response(
                302, headers={"location": f"{API}/idp/authorize?login_hint=x"}
            )
        if path == "/idp/authorize":
            if limit:
                return httpx.Response(
                    429, headers={"Retry-After": "7"}, text="Too many attempts"
                )
            return httpx.Response(
                303,
                headers={
                    "location": f"{API}/idp/login/code",
                    "set-cookie": "abi_idp_login=r1; Path=/idp",
                },
            )
        if path == "/idp/login/code" and request.method == "GET":
            assert "abi_idp_login=r1" in request.headers.get("cookie", "")
            return httpx.Response(
                200, text=CODE_PAGE, headers={"content-type": "text/html"}
            )
        if path == "/idp/login/code" and request.method == "POST":
            posted.append(dict(httpx.QueryParams(request.content.decode())))
            return httpx.Response(
                302,
                headers={"location": f"{nexus}/api/auth/oidc/callback?code=c&state=s"},
            )
        if path == "/api/auth/oidc/callback":
            if refuse:
                return httpx.Response(
                    302,
                    headers={"location": f"{WEB}/auth/login?sso_error=email_in_use"},
                )
            return httpx.Response(
                302,
                headers={
                    "location": f"{WEB}/auth/callback?next=/",
                    "set-cookie": "nexus_session=secret-1; Path=/; HttpOnly; Secure; SameSite=lax",
                },
            )
        if path == "/api/auth/oidc/session":
            if "nexus_session=secret-1" not in request.headers.get("cookie", ""):
                return httpx.Response(401, json={"detail": "Not signed in"})
            return httpx.Response(
                200, json={"user": {"id": "usr_1"}, "csrf_token": "c"}
            )
        return httpx.Response(404)

    return httpx.MockTransport(handle)


def test_sign_in_follows_the_provider_and_keeps_the_session_cookie():
    posted: list[dict[str, str]] = []
    codes = FixedCodes()

    async def go():
        async with httpx.AsyncClient(transport=identity_provider(posted)) as client:
            return await perf.sign_in(client, API, "perf-001@example.org", codes)

    session = asyncio.run(go())
    assert posted == [
        {"csrf": "tok&1", "email": "perf-001@example.org", "code": "12345678"}
    ]
    assert codes.asked == ["perf-001@example.org"]
    assert session.user_id == "usr_1"
    assert [(c["name"], c["value"], c["domain"]) for c in session.cookies] == [
        ("nexus_session", "secret-1", "api.example.org")
    ]


def test_sign_in_follows_a_provider_on_another_origin():
    posted: list[dict[str, str]] = []

    async def go():
        transport = identity_provider(posted, nexus=WEB)
        async with httpx.AsyncClient(transport=transport) as client:
            return await perf.sign_in(client, WEB, "perf-001@example.org", FixedCodes())

    session = asyncio.run(go())
    assert len(posted) == 1
    assert session.user_id == "usr_1"
    assert [
        (c["name"], c["domain"])
        for c in session.cookies
        if c["name"] == "nexus_session"
    ] == [("nexus_session", "nexus.example.org")]


def test_sign_in_reports_the_provider_rate_limit():
    async def go():
        async with httpx.AsyncClient(
            transport=identity_provider([], limit=True)
        ) as client:
            await perf.sign_in(client, API, "perf-001@example.org", FixedCodes())

    with pytest.raises(perf.RateLimitedError) as raised:
        asyncio.run(go())
    assert raised.value.retry_after == 7


def test_sign_in_reports_a_refusal_of_nexus():
    async def go():
        async with httpx.AsyncClient(
            transport=identity_provider([], refuse=True)
        ) as client:
            await perf.sign_in(client, API, "perf-001@example.org", FixedCodes())

    with pytest.raises(perf.SignInError, match="email_in_use"):
        asyncio.run(go())


def test_session_store_round_trips_and_is_private(tmp_path):
    store = perf.SessionStore(tmp_path / "s.json")
    session = perf.Session(
        "a@example.org",
        [{"name": "nexus_session", "value": "v", "domain": "d", "path": "/"}],
        "usr_1",
        1.0,
    )
    store.save(API, {"a@example.org": session})
    assert store.load(API)["a@example.org"] == session
    assert store.load("https://other.example.org") == {}
    assert (tmp_path / "s.json").stat().st_mode & 0o777 == 0o600


def test_directory_codes_read_the_newest_mail_to_the_address(tmp_path):
    now_ms = int(time.time() * 1000)
    (tmp_path / f"{now_ms - 600_000}-old.eml").write_text(
        "To: perf-001@example.org\nSubject: code\n\nYour Nexus sign-in code is: 11111111\n"
    )
    (tmp_path / f"{now_ms}-new.eml").write_text(
        "To: perf-001@example.org\nSubject: code\nContent-Transfer-Encoding: quoted-printable\n\n"
        "Your Nexus sign-in code is: 22222222\n"
    )
    source = perf.DirectoryCodes(str(tmp_path))
    assert (
        asyncio.run(source.code("perf-001@example.org", time.time() - 5)) == "22222222"
    )
    assert asyncio.run(source.code("perf-002@example.org", time.time() - 5)) is None


def test_mailpit_codes_read_the_message_text():
    created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/search":
            assert request.url.params["query"] == 'to:"perf-001@example.org"'
            return httpx.Response(
                200, json={"messages": [{"ID": "m1", "Created": created}]}
            )
        return httpx.Response(
            200, json={"Text": "Your Nexus sign-in code is: 33333333"}
        )

    source = perf.MailpitCodes(
        "http://mail.example.org",
        httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )
    assert (
        asyncio.run(source.code("perf-001@example.org", time.time() - 5)) == "33333333"
    )


def test_code_source_names_the_three_kinds():
    assert isinstance(
        perf.code_source("mailpit:http://localhost:8025"), perf.MailpitCodes
    )
    assert isinstance(perf.code_source("dir:/tmp/x"), perf.DirectoryCodes)
    assert isinstance(
        perf.code_source("cmd:abi dev code --email {email}"), perf.CommandCodes
    )
    with pytest.raises(perf.PerfError):
        perf.code_source(None)


def test_percentiles_are_nearest_rank():
    values = [float(v) for v in range(1, 101)]
    assert perf.percentile(values, 50) == 50
    assert perf.percentile(values, 95) == 95
    assert perf.percentile(values, 99) == 99
    assert perf.percentile([], 95) == 0


def test_pick_ids_and_fill():
    assert perf.pick_ids({"items": [{"id": "a"}, {"id": 2}, {}]}, "items.*.id") == [
        "a",
        "2",
    ]
    assert perf.pick_ids([{"id": "x"}], "*.id") == ["x"]
    assert (
        perf.fill("/api/x/{ws}?q={q}&k={keep}", {"ws": "w 1", "q": "a&b"})
        == "/api/x/w%201?q=a%26b&k={keep}"
    )


def test_a_scenario_only_reads(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(
        json.dumps(
            {
                "features": {
                    "x": {"list": [{"name": "x", "path": "/a", "method": "POST"}]}
                }
            }
        )
    )
    with pytest.raises(perf.PerfError, match="only reads"):
        perf.load_scenario(path)


@pytest.mark.parametrize("name", ["scenario.json", "scenario.smoke.json"])
def test_the_committed_scenarios_load(name):
    scenario = perf.load_scenario(Path(__file__).with_name(name))
    assert scenario.features
    names = [c.name for f in scenario.features for c in f.list + f.detail + f.search]
    assert all(names)
    for feature in scenario.features:
        assert feature.list, feature.name
        if feature.detail:
            assert any(c.ids for c in feature.list), (
                f"{feature.name}: a detail needs ids from its list"
            )


def test_parse_stages():
    assert perf.parse_stages("10,50", 2, 60, 30) == [
        perf.Stage(10, 30),
        perf.Stage(50, 30),
    ]
    assert perf.parse_stages(None, 3, 45, 30) == [perf.Stage(3, 45)]
    with pytest.raises(perf.PerfError):
        perf.parse_stages("50,10", 2, 60, 30)


def test_guard_needs_the_operator_for_a_real_load(monkeypatch):
    monkeypatch.delenv(perf.ALLOW_ENV, raising=False)
    perf.guard(2)
    with pytest.raises(perf.PerfError):
        perf.guard(150)
    monkeypatch.setenv(perf.ALLOW_ENV, "1")
    perf.guard(150)


def test_run_load_visits_lists_details_and_searches():
    scenario = perf.Scenario(
        auth=True,
        boot=[perf.Call("session", "/api/auth/oidc/session")],
        every_page=[perf.Call("me", "/api/auth/me")],
        features=[
            perf.Feature(
                "datasets",
                1,
                list=[
                    perf.Call(
                        "datasets.list",
                        "/api/datasets?workspace_id={ws}",
                        ids="items.*.id",
                    )
                ],
                detail=[perf.Call("datasets.detail", "/api/datasets/{id}")],
                search=[
                    perf.Call(
                        "datasets.search", "/api/datasets?workspace_id={ws}&q={q}"
                    )
                ],
            )
        ],
        search_terms=["plan"],
        detail_ratio=1.0,
        search_ratio=1.0,
    )
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        assert request.method == "GET"
        if request.url.path == "/api/workspaces":
            return httpx.Response(200, json=[{"id": "ws-1"}])
        if request.url.path == "/api/datasets/d-9":
            return httpx.Response(500)
        return httpx.Response(200, json={"items": [{"id": "d-9"}]})

    ctx = perf.RunContext(
        base=API, scenario=scenario, workspace=None, think=(0.0, 0.01)
    )
    transport = httpx.MockTransport(handle)
    windows = asyncio.run(
        perf.run_load(
            ctx,
            [perf.Stage(1, 0.2), perf.Stage(2, 0.2)],
            lambda i: httpx.AsyncClient(transport=transport),
        )
    )
    assert len(windows) == 2
    names = {s.name for s in ctx.samples}
    assert {
        "workspaces.list",
        "session",
        "me",
        "datasets.list",
        "datasets.detail",
        "datasets.search",
    } <= names
    assert f"{API}/api/datasets?workspace_id=ws-1&q=plan" in seen
    assert {s.stage for s in ctx.samples} == {0, 1}
    per_stage, endpoints, errors = perf.summarize(
        ctx.samples, [perf.Stage(1, 0.2), perf.Stage(2, 0.2)], windows
    )
    assert endpoints["datasets.detail"].errors == endpoints["datasets.detail"].count > 0
    assert errors[0]["name"] == "datasets.detail" and errors[0]["status"] == 500
    assert all(s.count for s in per_stage)


def _features(*names: str) -> list:
    return [
        perf.Feature(
            n, 1, list=[perf.Call(f"{n}.list", f"/api/{n}?workspace_id={{ws}}")]
        )
        for n in names
    ]


def test_offered_keeps_the_features_the_flags_do_not_turn_off():
    features = _features("home", "skills", "documents", "files")
    flags = {"skills": False, "documents": False, "files": True}
    assert [f.name for f in perf.offered(features, flags)] == ["home", "files"]
    assert [f.name for f in perf.offered(features, {})] == [f.name for f in features]
    # None left: every feature (the run still loads, the refusals show).
    assert perf.offered(features[1:3], flags) == features[1:3]


def test_offered_leaves_out_the_calls_of_a_feature_turned_off():
    search = perf.Feature(
        "search",
        1,
        list=[perf.Call("search.topics", "/api/search/topics")],
        search=[
            perf.Call("search.files", "/api/files/?search={q}", feature="files"),
            perf.Call("search.slides", "/api/slides/projects", feature="slides"),
        ],
    )
    (kept,) = perf.offered([search], {"slides": False, "files": True})
    assert [c.name for c in kept.search] == ["search.files"]
    assert [c.name for c in kept.list] == ["search.topics"]
    assert [c.name for c in search.search] == ["search.files", "search.slides"]


def test_feature_flags_are_the_named_workspaces():
    payload = [
        {"id": "ws-1", "feature_flags": {"skills": False}},
        {"id": "ws-2", "feature_flags": {"skills": True, "documents": 0}},
    ]
    assert perf.feature_flags(payload, "ws-2") == {"skills": True, "documents": False}
    assert perf.feature_flags({"items": payload}, "ws-1") == {"skills": False}
    assert perf.feature_flags(payload, "ws-9") == {}
    assert perf.feature_flags(None, "ws-1") == {}


@pytest.mark.parametrize("pinned", [None, "ws-1"])
def test_a_virtual_user_only_visits_the_features_it_is_offered(pinned):
    scenario = perf.Scenario(
        auth=True,
        boot=[perf.Call("workspaces.list", "/api/workspaces")],
        every_page=[],
        features=_features("home", "skills", "files"),
        search_terms=["plan"],
    )
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/api/workspaces":
            return httpx.Response(
                200,
                json=[
                    {"id": "ws-1", "feature_flags": {"skills": False, "files": True}}
                ],
            )
        return httpx.Response(200, json={"items": []})

    ctx = perf.RunContext(
        base=API, scenario=scenario, workspace=pinned, think=(0.0, 0.01)
    )
    transport = httpx.MockTransport(handle)
    asyncio.run(
        perf.run_load(
            ctx, [perf.Stage(2, 0.3)], lambda i: httpx.AsyncClient(transport=transport)
        )
    )
    assert "/api/skills" not in seen
    assert {"/api/home", "/api/files"} <= set(seen)


def test_saturation_names_the_first_stage_that_did_not_keep_up():
    def st(rps, p95, errors=0):
        return perf.Stats(
            count=100,
            errors=errors,
            rps=rps,
            p50=1,
            p95=p95,
            p99=p95,
            max=p95,
            mean_bytes=0,
        )

    stages = [perf.Stage(10, 60), perf.Stage(50, 60), perf.Stage(100, 60)]
    assert perf.saturation(
        list(zip(stages, [st(10, 100), st(50, 200), st(52, 300)])), 2000, 1
    ) == ("stage 3 (100 users): throughput flat (50.0 -> 52.0 rps for x2.0 users)")
    assert "p95 2500 ms" in perf.saturation(
        list(zip(stages, [st(10, 100), st(50, 2500), st(90, 300)])), 2000, 1
    )
    assert perf.saturation(
        list(zip(stages[:1], [st(10, 100, errors=5)])), 2000, 1
    ).startswith("stage 1")
    assert (
        perf.saturation(list(zip(stages[:2], [st(10, 100), st(50, 200)])), 2000, 1)
        is None
    )


def test_sampler_reads_docker_stats_postgres_and_nats():
    def runner(argv: list[str]) -> str | None:
        if argv[:2] == ["docker", "stats"]:
            return (
                json.dumps(
                    {
                        "Name": "abi-abi-1",
                        "CPUPerc": "95.5%",
                        "MemUsage": "1.5GiB / 8GiB",
                    }
                )
                + "\n"
                + json.dumps(
                    {
                        "Name": "abi-postgres-1",
                        "CPUPerc": "12%",
                        "MemUsage": "200MiB / 8GiB",
                    }
                )
            )
        if "pg_stat_activity" in argv[-1]:
            return "90|40|45|3|1|2.5|100\n"
        if "pg_stat_statements" in argv[-1]:
            return "42|10|50.0|select 1\n"
        return None

    sampler = perf.Sampler(
        {"api": "abi-abi-1", "postgres": "abi-postgres-1"}, runner=runner
    )
    sampler.statements_before = {"42": (4, 20.0, "select 1")}
    row = sampler.sample()
    assert row["containers"]["api"]["cpu"] == 95.5
    assert row["containers"]["postgres"]["mem"] == 200 * 1024**2
    assert row["postgres"]["idle_in_tx"] == 3
    sampler.statements_after = sampler.pg_statements()
    assert sampler.top_statements() == [
        {"calls": 6, "total_ms": 30.0, "mean_ms": 5.0, "query": "select 1"}
    ]
    server = perf.server_by_stage(sampler.rows, [(-1.0, 1e9)])
    assert server[0]["roles"]["api"]["cpu_max"] == 95.5
    assert server[0]["postgres"]["total"] == 90


def test_report_and_compare_render_markdown_tables():
    stats = {
        "count": 10,
        "errors": 1,
        "rps": 5.0,
        "p50": 10,
        "p95": 2500,
        "p99": 3000,
        "max": 3100,
        "mean_bytes": 2048,
        "error_rate": 10.0,
    }
    result = {
        "when": "2026-12-03 10:00 UTC",
        "api_url": API,
        "scenario": "scenario.json",
        "think": [1, 3],
        "accounts": 150,
        "stages": [{"users": 150, "seconds": 300}],
        "stage_stats": [stats],
        "endpoints": {"datasets.list": stats},
        "errors": [{"name": "datasets.list", "status": 502, "error": None, "count": 1}],
        "server": [
            {
                "roles": {"api": {"cpu_avg": 80, "cpu_max": 99, "mem_max": 2e9}},
                "postgres": {
                    "total": 95,
                    "active": 50,
                    "idle": 40,
                    "idle_in_tx": 5,
                    "lock_waits": 0,
                    "longest_active_s": 1.2,
                    "max_connections": 100,
                },
                "nats": {"connections": 30, "msgs_per_s": 400, "slow_consumers": 0},
            }
        ],
        "statements": [
            {"calls": 6, "total_ms": 30.0, "mean_ms": 5.0, "query": "select a | b"}
        ],
        "missing": [],
        "saturation": None,
    }
    result["hints"] = perf.hints(result, 2000)
    report = perf.render_report(result)
    assert "| 1 | 150 | 10 | 5.0 | 10 | 2500 | 3000 | 3100 | 10.00 |" in report
    assert "| `datasets.list` | 10 | 10 | 2500 |" in report
    assert "99, 2000" in report and "95 (50 / 5 / 0 / 100)" in report
    assert "select a \\| b" in report
    assert any("API container CPU at 99%" in h for h in result["hints"])
    assert any("Postgres at 95 of 100" in h for h in result["hints"])
    table = perf.compare(result, result)
    assert "| 1 | 150 | 5.0 -> 5.0 | 2500 -> 2500 |" in table


def test_users_yaml_names_only_example_addresses(capsys):
    perf.main(
        ["users-yaml", "--count", "2", "--workspace", "demo", "--organization", "acme"]
    )
    out = capsys.readouterr().out
    entries = yaml.safe_load(out)[
        "users"
    ]  # the shape core/users_import.load_entries reads
    assert [e["email"] for e in entries] == [
        "perf-001@example.org",
        "perf-002@example.org",
    ]
    assert entries[0]["workspaces"] == [{"slug": "demo"}]
    assert entries[0]["organizations"] == [{"slug": "acme"}]
    assert entries[0]["level"] == "member"


def test_composite_ids_and_their_parts():
    payload = {
        "datasets": [{"namespace": "sales", "name": "orders"}, {"namespace": "hr"}]
    }
    assert perf.pick_ids(payload, "datasets.*.{namespace}/{name}") == ["sales/orders"]
    values = {"ws": "ws-1", "id": "sales/orders"}
    assert (
        perf.fill("/api/datasets/{id}?ns={id.0}&ws={ws}", values)
        == "/api/datasets/sales/orders?ns=sales&ws=ws-1"
    )
    assert perf.fill_body({"class_uris": ["{id}"], "n": 1}, {"id": "http://x/a b"}) == {
        "class_uris": ["http://x/a b"],
        "n": 1,
    }


def test_a_read_only_post_is_allowed_and_carries_the_csrf_token(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(
        json.dumps(
            {
                "boot": [{"name": "auth.session", "path": "/api/auth/oidc/session"}],
                "features": {
                    "graph": {
                        "list": [
                            {
                                "name": "graph.catalog",
                                "method": "POST",
                                "read_only": True,
                                "path": "/api/graph/explorer/catalog",
                                "json": {"workspace_id": "{ws}"},
                                "ids": "classes.*.uri",
                            }
                        ],
                        "then": [
                            {
                                "name": "graph.then",
                                "path": "/api/graph/search?workspace_id={ws}&q={id}",
                            }
                        ],
                        "detail": [{"name": "never", "path": "/api/x/{missing}"}],
                    }
                },
            }
        )
    )
    scenario = perf.load_scenario(path)
    scenario.detail_ratio = 1.0
    posted: list[tuple[dict, str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/auth/oidc/session":
            return httpx.Response(
                200, json={"csrf_token": "csrf-1", "user": {"id": "u"}}
            )
        if request.method == "POST":
            posted.append(
                (json.loads(request.content), request.headers.get("x-csrf-token"))
            )
            return httpx.Response(200, json={"classes": [{"uri": "http://x/C"}]})
        return httpx.Response(200, json=[])

    ctx = perf.RunContext(
        base=API, scenario=scenario, workspace="ws-1", think=(0.0, 0.01)
    )
    transport = httpx.MockTransport(handle)
    asyncio.run(
        perf.run_load(
            ctx, [perf.Stage(1, 0.1)], lambda i: httpx.AsyncClient(transport=transport)
        )
    )
    assert posted and posted[0] == ({"workspace_id": "ws-1"}, "csrf-1")
    names = {s.name for s in ctx.samples}
    assert "graph.then" in names
    assert "never" not in names  # a placeholder with no value: the call is not made


def test_localhost_subdomains_resolve_to_the_loopback(monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(
        perf, "_getaddrinfo", lambda host, *a, **k: asked.append(host) or []
    )
    perf._loopback_getaddrinfo("api.localhost", 443)
    perf._loopback_getaddrinfo(b"nexus.localhost", 443)
    perf._loopback_getaddrinfo("api.example.org", 443)
    assert asked == ["127.0.0.1", "127.0.0.1", "api.example.org"]
