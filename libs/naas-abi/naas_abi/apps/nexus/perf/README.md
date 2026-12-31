# Nexus performance: page loads and concurrent users

Three measurements of a running Nexus stack, repeatable and committed with the code:

| Tool | What it measures | Runs with |
|---|---|---|
| `page-loads.spec.ts` | Each feature's default page and one detail page: time to first content and to data shown, cold and warm, number and bytes of API requests | Playwright (Chromium), from `apps/nexus` |
| `nexus_perf.py load` | N virtual users signed in, navigating features (list and detail calls, some searches): RPS, p50/p95/p99, error rate, and the stack's load (API, Postgres, NATS, Qdrant, triple store) | `uv run` (Python 3.11+, `httpx` only) |
| `work_perf.py` | Work: 20 people with a board open, 1,000 tasks, 4 live agents, and the saves of access. **It writes** ("The Work scenario", below) | `uv run` |

The first two read the same `scenario.json`: per feature, its web page, the API calls that page
makes, where the list's ids are, its detail page and calls, and its search.

**The load of `nexus_perf.py` is read-only.** A scenario may only `GET`, or `POST` a call marked
`"read_only": true` (the graph explorer's SPARQL queries, a vector keyword search): the
loader refuses anything else. Signing in is the one write: it creates a session per
user, once (the sessions are cached). **Page loads are not**: the browser opens the pages
as a user would, with the writes the app makes on its own (analytics events, the web
pass, `POST /api/agents/sync` on Chat, the week's task iteration, and on a Slides,
Documents or Sheets project page the `POST .../runtime` that starts its sidecar). Narrow
them with `NEXUS_PERF_PAGES` if that matters.

**A load test saturates the stack.** Run it only when nobody else uses the stack. Above
2 virtual users the tool refuses unless `NEXUS_PERF_ALLOW_LOAD=1` is set.

## Why these tools

- **The load runner is a small asyncio + `httpx` script**, not Locust or k6: one process
  holds 150+ virtual users with no install beyond `uv`, it signs users in through the
  real identity provider flow, it samples the server side (`docker stats`, Postgres,
  NATS) in the same run, and it writes the markdown report the issue asks for. Its logic
  is unit-tested with mocked HTTP (`nexus_perf_test.py`).
- **Page loads use Playwright**, already a dev dependency of `apps/nexus` (the e2e
  specs): `npx playwright install chromium` puts the browser in the user's cache
  (`~/.cache/ms-playwright`), no sudo.

## Users and sign-in

Nexus has no password. A browser signs in at the identity provider (the built-in one
by default: `identity.providers` with `provisioning: builtin`, served by the API at
`/idp`), which mails an 8-digit code. The tool does what a browser does:

1. `GET /api/auth/oidc/login?email=<address>&next=/` redirects to the provider's
   `/idp/authorize` with the address as `login_hint`; the provider mails the code and
   answers with its code page.
2. The tool reads the code (`NEXUS_PERF_CODE_SOURCE`) and posts the code form.
3. The provider redirects to `/api/auth/oidc/callback`, which sets the `nexus_session`
   cookie (httpOnly, on the API's host). The tool checks `GET /api/auth/oidc/session`.

Requests carry the cookie; a `POST` also carries `X-CSRF-Token`, which the tool reads
from `GET /api/auth/oidc/session` when a virtual user starts (the API asks it of every
cookie request that is not a `GET`). The sessions are cached in
`~/.cache/nexus-perf/sessions.json` (mode 600, outside the repo) and reused while
`/api/auth/oidc/session` accepts them (a session lasts up to 7 days).

**Codes** (`NEXUS_PERF_CODE_SOURCE`):

| Value | When |
|---|---|
| `mailpit:http://localhost:8025` | The stack sends mail to a Mailpit catcher (SMTP adapter) |
| `dir:/path/to/project/storage/email` | The `filesystem` email adapter (`abi dev up`): `<epoch ms>-<id>.eml` files |
| `cmd:abi dev code --email {email}` | Any command that prints the code; `{email}` is replaced |

**Load-test users.** Use addresses nobody owns (`perf-001@example.org` ...). They must
exist at the provider and open the workspace to measure:

```bash
# A people snapshot of 150 users, members of workspace "demo" in organization "acme"
uv run nexus_perf.py users-yaml --count 150 --organization acme --workspace demo > /tmp/perf-users.yaml
# Import it (create-only, safe on a live platform; --dry-run first), where the API runs:
python -m naas_abi.apps.nexus.apps.api.app.core.users_import /tmp/perf-users.yaml
```

The import creates each person as invited and makes them exist at the provider; the
first sign-in opens the account. (On a stack where the provider allows sign-up,
`ABI_IDP_SIGNUP=1`, any address can sign in, but it opens no workspace until access is
given.)

**Provider limits.** The built-in provider mails at most 100 codes per client IP per
5 minutes (`rate_limit_ip_sends`) and 5 per address per 5 minutes. Signing 150 users in
from one machine therefore takes more than 5 minutes: `signin` waits on a 429 and
retries, two sign-ins at a time (`--concurrency`). It is done once; later runs reuse the
cached sessions.

**API keys instead.** `NEXUS_PERF_API_KEYS=@keys.txt` (one personal key `abi_pk_...`
per line) skips the sign-in: every request is then a bearer key. A key is exchanged
for a token on every request (`services/auth/credentials.py`), which costs more than a
session cookie: use it to compare, not for the baseline.

**On a local stack** (`abi dev up`, or a Compose stack with the built-in provider):
there is no single-user or development bypass of the sign-in for the API. The
`single_user_development` flag of the configuration belongs to the Git agents and the
local coding environment (they act on the machine's own checkout), not to Nexus's
authentication. So a load-test user signs in like anyone: seed the `perf-NNN` users
(above) with the platform's own import, then `signin` with the code source of that stack
(Mailpit when the `email` service uses the `smtp` adapter towards a `mailpit` container,
the mail directory with the `filesystem` adapter). Names under `.localhost`
(`api.localhost`) resolve to the loopback in the tool, as in browsers, and a Caddy local
certificate needs `NEXUS_PERF_INSECURE=1` (or `NEXUS_PERF_CA_BUNDLE` with Caddy's root).

## Environment

| Variable | Meaning | Example |
|---|---|---|
| `NEXUS_API_URL` | The API's base URL (required) | `https://api.example.org` |
| `NEXUS_WEB_URL` | The web app's base URL (page loads) | `https://nexus.example.org` |
| `NEXUS_PERF_USERS` | Addresses, comma-separated or `@file` (one per line) | `@~/perf-users.txt` |
| `NEXUS_PERF_CODE_SOURCE` | Where sign-in codes are read (above) | `mailpit:http://localhost:8025` |
| `NEXUS_PERF_WORKSPACE` | The workspace id to navigate (default: the user's first) | `ws-...` |
| `NEXUS_PERF_API_KEYS` | Bearer keys instead of sessions, `@file` | |
| `NEXUS_PERF_SESSIONS` | The session cache | `~/.cache/nexus-perf/sessions.json` |
| `NEXUS_PERF_INSECURE=1` / `NEXUS_PERF_CA_BUNDLE` | A local CA (e.g. Caddy's) | |
| `NEXUS_PERF_COMPOSE_PROJECT` | Compose project of the containers to sample (default `abi`: `abi-abi-1`, `abi-postgres-1`, ...) | `abi` |
| `NEXUS_PERF_CONTAINERS` | Or the containers by role | `api=abi-abi-1,postgres=abi-postgres-1,nats=abi-nats-1,qdrant=abi-qdrant-1,triplestore=abi-fuseki-1,web=abi-nexus-web-1` |
| `NEXUS_PERF_NATS_MONITOR` | NATS monitoring URL (`-m 8222`), if published | `http://localhost:8222` |
| `NEXUS_PERF_ALLOW_LOAD=1` | Allow more than 2 virtual users | |
| `NEXUS_PERF_OUT` | Where reports go (default `perf/results/`, git-ignored) | |

## Running

From this folder (`libs/naas-abi/naas_abi/apps/nexus/perf`):

```bash
export NEXUS_API_URL=https://api.example.org NEXUS_WEB_URL=https://nexus.example.org
export NEXUS_PERF_USERS=@$HOME/perf-users.txt NEXUS_PERF_CODE_SOURCE=mailpit:http://localhost:8025

# 0. The tool itself, anonymous, 2 users, public routes only (safe on a busy stack)
uv run nexus_perf.py load --scenario scenario.smoke.json --users 2 --duration 30

# 1. Sign the users in (once)
uv run nexus_perf.py signin

# 2. Page loads (one user, one page at a time), from apps/nexus
(cd .. && npx playwright install chromium && npx playwright test -c perf/playwright.config.ts)

# 3. 150 users for 5 minutes
NEXUS_PERF_ALLOW_LOAD=1 uv run nexus_perf.py load --users 150 --duration 300 --ramp-up 60

# 4. Where it saturates: one stage per user count
NEXUS_PERF_ALLOW_LOAD=1 uv run nexus_perf.py load --ramp 10,25,50,100,150,200,300 --stage-seconds 90

# 5. Before / after (S3)
uv run nexus_perf.py compare results/load-<before>.json results/load-<after>.json
```

Options of `load`: `--think 1-3` (seconds between pages), `--connections 6` (per
virtual user, as a browser), `--sample-every 5`, `--p95-limit 2000` and
`--error-limit 1` (what counts as saturated), `--no-server-stats`, `--seed`.
Page loads: `NEXUS_PERF_PAGES=datasets,vectors` (only these), `NEXUS_PERF_WARMUP=0`
(skip the unmeasured first pass), `NEXUS_PERF_QUIET_MS`, `NEXUS_PERF_SETTLE_TIMEOUT_MS`.

Measure a production build of the web app (`next build && next start`, or the release
image). A dev server compiles each route on its first request: the page-load run opens
every page once, unmeasured, before measuring, but its numbers stay a dev server's.

## The scenario

`scenario.json`, per feature:

| Key | Meaning |
|---|---|
| `weight` | How often a virtual user opens the feature (0: never) |
| `page`, `detail_page` | Web routes for the page-load run (`{ws}`, `{id}`) |
| `list` | The calls the feature's page makes, in parallel; `ids` says where the items' ids are (`items.*.id`, `*.slug`, or `datasets.*.{namespace}/{name}` for an id of two fields) |
| `then` | Calls made after the list with one of its ids (`{id}`, `{id.0}` is its first `/` part) |
| `detail` | The calls of a detail page, with one of the list's ids |
| `search` | Search calls, with a term (`{q}`) from `search_terms` |
| `method`, `json`, `read_only` | A `POST` that only reads, and its body |
| `note` | Why the call matters (cost, writes left out) |
| `feature` | A call made only when the user has this feature too (the Search page's scopes) |

Top level: `boot` (the app's start, once per user), `every_page` (calls the shell makes
on every page; empty: a client-side navigation refetches nothing of the shell),
`detail_ratio`, `search_ratio`. A call whose placeholder has no value (an empty list,
no id) is not made. A feature the stack does not have (Vectors before #1720) answers
404: set its `weight` to 0.

## What a virtual user does

Signed in (one account per virtual user, accounts reused round-robin when there are
fewer), it makes the app's start calls (`boot`), then, until the run ends: picks a
feature by `weight` among those its sidebar shows (the workspace's `feature_flags` in
`/api/workspaces`: the offer and the user's level; a feature without a flag, Home, is
always there), opens its page (the shell's `every_page` calls and the feature's
`list` calls, in parallel as the browser does), opens a detail (`detail_ratio`, an id
from the list) and runs a search (`search_ratio`, a term from `search_terms`), with a
think time between pages. Edit `scenario.json` to change the mix; the page-load
report's JSON lists the API calls each page really made, to keep it true.

## The Work scenario

`work_perf.py` measures Work: people with a board open, a large board, live agents, and the
saves of a feature offer and of an access policy. It is a tool of its own because **it
writes**: it makes a workspace (`perf-work`), its people, projects and tasks, then it moves
and notes tasks there. It refuses a host that is not this machine, unless
`NEXUS_PERF_ALLOW_WRITES=1`. Never run it on a stack that people use.

```bash
export NEXUS_API_URL=http://localhost:9879 NEXUS_PERF_ADMIN=admin@example.com
export NEXUS_PERF_CODE_SOURCE=dir:/path/to/project/storage/email NEXUS_PERF_ALLOW_LOAD=1

uv run work_perf.py all                    # sign in, seed, load, saves, report
uv run work_perf.py all --saves-every 10   # and one more part: an admin saves during the load
uv run work_perf.py load --seconds 60      # a short look: the people and the agents again (or: seed, saves)
uv run work_perf.py load --agents 0        # with no agent
uv run work_perf.py load --think 5-15      # the same people, in a great hurry
uv run work_perf.py clean                  # close the agents' sessions
```

A second run finds what the first one made. Each kind of call of a target has its own result, with
its number of calls: a quick kind does not hide a slow one. The exit status is 0 when each one is
met by everybody to the end, 1 when one is not or **has no call** (nothing was measured), 2 when
the run could not be made. Use enough time: under about 20 calls of a kind, its 95 % is its
slowest call. The parts with the people take 5 minutes each (`seconds`).

**What it does** (`scenario.work.json` has the numbers):

- **Each person** comes at a moment of their own and opens the board as the page does: the
  stream of its changes, the projects and the workflows, then the whole board. After each
  change that the stream tells, it reads the tasks named within 250 ms again (`GET
  /board?task_id=`). Every 20 to 60 s (`think`) the person opens a task, moves one, writes
  a note or opens the board again. Each move and note makes every open board read again,
  so the pace of the people counts more than their number.
- **Each live agent** calls the tools of its task over MCP (`task_show`, `task_note`,
  `task_files`), one turn a minute (`agent_pause`): a note changes the board for
  everybody, as a move does. It is the test agent of `agent_session`, so no model is
  called. It says the time of each call (`FAKE_ACP_TIMES=1`).
- **Each round of saves** takes a feature back and offers it again at the workspace, the
  organization and the platform, changes the policy "Member access" and puts it back, then
  makes a small policy and gives it to a person. What it changed is put back, also when a save
  has no answer.

**What the stack needs:**

- The `work` and `agent_session` services on NATS, PostgreSQL for the document, IAM and Nexus
  stores, and a platform admin (`NEXUS_PERF_ADMIN`).
- `services.work.profiles` with a profile whose program is the test agent
  (`naas_abi_core/services/agent_session/testing/fake_acp_agent.py`), with
  `FAKE_ACP_WORDS=call` and `FAKE_ACP_TIMES=1` in its `env`, and `mcp_url` and `mcp_keys: iam`
  in `services.agent_session`. With `--agents 0`, none of this.
- `rate_limit_enabled: false` in the `nexus_config` of the module `naas_abi`: one person may
  send 5 invitations in 5 minutes, and the seed makes 20 people. With the limit on, the seed
  waits.
- `LOG_LEVEL=INFO`, as a server has it. At `DEBUG` (the default of `abi dev up`) each
  internal call writes a line, and the API is slower.
- A fresh store gives Members the feature `work` only when the level policies name it
  (`feature_flags.level_features`), and after a second start of the API.

| Variable | Meaning |
|---|---|
| `NEXUS_PERF_ADMIN` | The address of a platform admin of the test stack |
| `NEXUS_PERF_USERS` | The people (default: `perf-001@example.org`...) |
| `NEXUS_PERF_PIDS` | Processes to sample with their children, by role: `api=123,nats=456` (a stack of `abi dev up`) |
| `NEXUS_PERF_CONTAINERS` | Containers to sample, by role; none is read when it is unset |

The report (`results/work-<stamp>.md` and `.json`) says each target, then each call of each
part. Results of 2026-12-31: [`docs/perf/work-load.md`](../../../../../../docs/perf/work-load.md).

## Server-side load

Sampled every 5 s during the run, all read-only:

- **Containers**: `docker stats` CPU % (100 % is one core) and memory of the API (the
  engine container that serves Nexus), web, Postgres, NATS, Qdrant, the triple store
  and the identity provider.
- **Postgres**: `pg_stat_activity` (connections: total, active, idle in transaction,
  waiting on a lock; the longest running query, against `max_connections`) through
  `docker exec ... psql`; and, when the `pg_stat_statements` extension is installed, the
  statements that took the most time during the run (difference of two snapshots;
  nothing is reset). It is not installed by default: on a stack set aside for the
  measurement, start Postgres with `shared_preload_libraries=pg_stat_statements` and run
  `CREATE EXTENSION pg_stat_statements;` in the Nexus database.
- **NATS**: `/varz` (connections, messages per second, slow consumers) when
  `NEXUS_PERF_NATS_MONITOR` is set.

## Report format

`results/load-<stamp>.md` (and `.json`, the input of `compare`):

| Section | Content |
|---|---|
| Results by stage | Users, requests, RPS, p50 / p95 / p99 / max ms, errors % |
| Endpoints | Per scenario call: calls, p50 / p95 / p99 / max, errors, average KB, slowest first |
| Errors | Endpoint, HTTP status (or the exception), count |
| Server load by stage | Per container CPU % avg/max and memory MB; Postgres connections and longest query; NATS |
| Postgres statements | The top statements by time spent during the run |
| Saturation | The first stage where errors > 1 %, p95 > 2 s, or throughput stopped growing with users |
| Bottlenecks | What the numbers flag (slow endpoints, CPU at 100 %, connection pool, locks), then your reading and what to change |

`results/pages-<stamp>.md` (and `.json`, with every API call of every visit):

| Page | Route | Cold first content ms | Cold data shown ms | Cold API req | Cold API KB | Warm via | Warm first content ms | Warm data shown ms | Warm API req | Warm API KB | Slowest API call (cold) |
|---|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---|

"First content" is the First Contentful Paint on a cold visit, and the new route
painted on a warm one. "Data shown" is when no API request was in flight for 500 ms
and no loading indicator (`aria-busy`, skeleton, progress bar) was left; a `+` means
the page was still loading after 30 s. Warm is reached through the dock (`rail`) or
the browser's Back (`back`, for detail pages).

## Tests

```bash
uv run pytest -q libs/naas-abi/naas_abi/apps/nexus/perf   # from the repo root
```
