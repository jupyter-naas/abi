# Load test of Work, 2026-12-31

How fast Work is for its first people, and how many live agents one server holds. One
command runs it again: `uv run work_perf.py all`
([`libs/naas-abi/naas_abi/apps/nexus/perf/README.md`](../../libs/naas-abi/naas_abi/apps/nexus/perf/README.md),
"Work").

## Result

| Target (95 % of the calls) | One person | 20 people and 4 live agents | Result |
|---|---:|---:|---|
| Read of a board ≤ 500 ms: the cards after a change | 0.19 s | 4.4 s | met alone, **not met** under load |
| Read of a board ≤ 500 ms: the whole board, 1,000 tasks | 1.1 s | 3.8 s | **not met** |
| Move of a task ≤ 300 ms | 1.0 s | 2.5 s | **not met** |
| Save of a feature offer or an access policy ≤ 10 s | 1.2 to 1.9 s | 5.9 s | met |

Before the corrections below, no board opened with 20 people: each call ended at the 30 s limit
of the client. They make each call 4 to 16 times faster, and Work now serves the 20 people. They
do not reach the targets of the board and the move under that load, for one reason: **the API is one process, so one processor
core**, and each read of the whole board takes about 0.9 s of it. "What is left" says what
the cure needs.

## What ran

- A local stack: every kernel service on NATS, PostgreSQL 16 for the document, IAM and Nexus
  stores, one API process (the engine with it), the log at `INFO`, and the sandbox gateway.
  No proxy in front. The machine has 8 processors and 30 GB. Other work runs on it: each
  number below is of a quiet moment (load average 2 to 4), and varies by about a third
  from run to run.
- 1,000 tasks in 5 projects, with descriptions of 200 to 4,000 characters: a whole board is
  2.5 MB. The access store has 78 policies, 151 attachments and 24 containers.
- 20 people with the rights of a member. Each has the board open and does something every
  20 to 60 s: opens a task (40 %), moves one (30 %), writes a note (20 %), opens the board
  again (10 %).
- 4 live agents in sandboxes of their own, one turn a minute, each turn three tool calls over
  MCP. It is the test agent: no model is called.

## Numbers

One caller, nobody else (median):

| Call | Before | After | Processor time of the API, before → after |
|---|---:|---:|---:|
| The whole board, 1,000 tasks | 11.6 s | 0.73 s | 8.1 s → 0.9 s |
| The card of one task, after a change | 0.78 s | 0.16 s | 0.69 s → 0.08 s |
| The page of a task | 1.16 s | @OPEN@ s | 0.89 s → @OPENCPU@ s |
| A move | 2.5 s | 0.52 s | 1.8 s → 0.40 s |

20 people at the pace above, no agents (median / 95 %):

| Call | Before | After |
|---|---:|---:|
| The whole board | none in 30 s: every call timed out | 1.1 / 2.6 s |
| The cards after a change | no change was heard | 2.2 / 3.6 s |
| A move | the people had no board to move on | 1.4 / 3.7 s |
| The page of a task | none in 30 s | 0.68 / 2.3 s |

One move with 20 boards open: the mover has the answer in 0.27 to 0.42 s, and every board
shows the change 1.5 to 1.7 s after the move.

20 people and 4 live agents, after (median / 95 %): whole board 2.2 / 3.8 s, cards 1.9 / 4.4 s,
move 0.86 / 2.5 s, page of a task 0.41 / 2.9 s, a tool call of an agent 1.2 / 8.3 s. The API uses
65 % of a core on average, all of it at each change; PostgreSQL 56 %.

**The pace counts more than the number of people.** Each change makes every open board read
again: with 20 boards, one move costs about 2 to 2.5 s of processor time. So one API process takes
about one change every 2.5 s. With people who act every 5 to 15 s (0.6 changes a second) the
queue grows: 10 s for a card, 9 s for a move.

Saves of access (median / 95 %):

| Save | Alone | With 20 people and 4 agents |
|---|---:|---:|
| Offer of a feature, workspace | 0.94 / 1.2 s | 1.5 / 3.9 s |
| Offer of a feature, organization | 1.0 / 2.0 s | 2.5 / 11 s |
| Offer of a feature, platform | 0.54 / 0.80 s | 1.4 / 3.0 s |
| A policy that all members hold | 0.13 / 0.68 s | 0.29 / 1.1 s |
| A new policy | 0.35 / 0.41 s | 0.55 / 1.0 s |
| All of them | 0.56 / 1.2 s | 1.1 / 5.9 s |

The first save after a start of the API takes up to 6 s: its caches are empty. A save that
does not end was reported once, after an edit of both level policies and a restart. The same
steps on this store took 0.2 to 5.8 s each, each time. The calculation that ran then
(`grants.within_chain`) multiplied equal parts at each level of a chain: it keeps each once now.

## What was corrected

| Cause | Correction |
|---|---|
| A whole board read each project's tasks again for the states of its cards, and the runs by the ids of all tasks | The projects are read side by side, each thing once |
| One operation read the same document many times | An operation that only reads asks the store for each document once (`one_view`) |
| Each open board made its own read of the same change | Those who ask at the same moment share one read, which began after each of them asked (`SharedReads`). What each may see is decided after it |
| A read of PostgreSQL took a row lock, so a transaction id, so a flush of the log at its end | A read sees one snapshot, and locks nothing |
| A move read the whole project for its new place, and the whole page of the task for the check | It reads the cards of the column, and the card alone |
| The waits read all boards at the moment of the change | They are read 3 s after, and a part of the time only while changes go on |
| The pool of Nexus closed 20 of its 30 connections after each use: a password handshake each time | It keeps 25 open |
| A filter read all the seals for each task | The seals that count are chosen once |
| A save of an offer writes many policies, and computed what the caller holds before each | The result is kept, and a compute reads each group once |

## What is left

One API process does all: the HTTP calls, the Work service, the document service and the
access checks. In a minute of the load above the board is read whole about 20 times, by the
people who open it and by the waits: 0.9 s of processor time each. All other calls wait.

- **The board in the memory of the Work host.** The host is the one writer of the board, under
  its lease, so it can keep the cards, links and runs, and change them at each write. Then a
  whole read costs its answer (about 0.1 s), and the waits read nothing. This is the largest part.
- **The answer of a whole board is 2.5 MB**, more than 80 % of it the descriptions, which a card does not
  show.
- **Each change makes each board ask two things**: the cards, and the agents that wait for an
  answer. The second takes as long as the first.
- **Several API workers** (`ABI_API_WORKERS`) share the cost of the HTTP calls, about 9 ms each.
  They need the engine in its own process, and the API refuses that today when `agent_session`
  is on: only the process of Nexus can read what each workspace offers.

## Live agents

Memory of one live agent, from its container (working set, MiB; one real session each, against a
stand-in for the model, small turns):

| | At rest | In a turn | At most | Processor at rest | Start |
|---|---:|---:|---:|---:|---:|
| Claude Code | 187 | 190 to 215 | 339 | under 1 % of a core | 2.6 s of processor |
| OpenCode | 431 | 470 | 556 | 4.4 % of a core | 7.3 s of processor |
| Test agent | 100 | 101 | 122 | 0.4 % of a core | |
| Its supervisor, for each sandbox | 21 | 23 | 28 | 0.2 % of a core | |
| A sandbox whose agent is stopped, with its supervisor | 30 to 38 | | | 0.4 % of a core | |

The gateway takes 100 to 160 MiB. The API does not grow with 4 live agents.

So an agent itself needs 0.25 GB (Claude Code) to 0.6 GB (OpenCode). **What it starts is more**: a
test suite or a build can take 1 to 3 GB and one core or more while it runs. This was not
measured here: measure it for your own repositories. To choose `max_live_agents`:

```
memory:     (memory free with no agents - a reserve for the platform) / (agent + what it starts)
processors: (processors - 3 for the platform) / (the part of a core an agent uses on average)
```

Take the lower one. `idle_stop_seconds` frees 0.2 to 0.4 GB for each agent at rest; more important,
it frees the place. 900 s is a good value.
