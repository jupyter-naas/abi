# Load test of Work, 2026-12-31

How fast Work is for its first people, and how many live agents one server holds. One
command runs it again: `uv run work_perf.py all`
([`libs/naas-abi/naas_abi/apps/nexus/perf/README.md`](../../libs/naas-abi/naas_abi/apps/nexus/perf/README.md),
"Work").

## Result

95 % of the calls, with the number of calls. "Quiet" is a run of 2 minutes on a quiet machine;
"long" is a run of 5 minutes while the machine had other work ("What ran"). A few calls give a
rough number only: with less than 20 calls, "95 %" is the slowest one.

| Target | One person | 20 people and 4 live agents, quiet | The same, long | Result |
|---|---:|---:|---:|---|
| Read of a board ≤ 500 ms: the cards after a change | 0.21 s (30) | 8.0 s (379) | 10.1 s (1,182) | met alone, **not met** under load |
| Read of a board ≤ 500 ms: the whole board, 1,000 tasks | 0.89 s (30) | 6.2 s (24) | 8.3 s (32) | **not met** |
| Move of a task ≤ 300 ms | 1.2 s (30) | 5.5 s (16) | 6.9 s (43) | **not met** |
| Save of a feature offer or an access policy ≤ 10 s | 0.12 to 1.5 s (8 to 16 of each kind) | 0.8 to 11.7 s (2 to 4 of each kind) | 11.4 to 15.1 s (4 to 8 of each kind) | met alone, **not met** under load |

With 20 people, the middle of the calls is lower: 1.4 to 1.8 s for a move, 1.9 to 3.0 s for the
cards. The numbers of one person are of a quiet machine; one minute later, with more other work
on it, they were 0.34 s, 1.7 s and 1.7 s.

Before the corrections below, no board opened with 20 people: each call ended at the 30 s limit
of the client. They make each call of one person 4 to 16 times faster, and Work now serves the
20 people, slowly. It does not reach the targets under that load, for one reason: **the API is
one process, so one processor core**, and each read of the whole board takes about 0.9 s of it.
"What is left" says what the cure needs.

## What ran

- A local stack: every kernel service on NATS, PostgreSQL 16 for the document, IAM and Nexus
  stores, one API process (the engine with it), the log at `INFO`, and the sandbox gateway.
  No proxy in front. The machine has 8 processors and 30 GB, and other work runs on it. The quiet run
  had a load average of 4.5 in the middle and 6.2 at most, the long one 7.7 and 12. In the
  quietest runs the numbers vary by a third or more from run to run, and on a busy machine by
  much more: "The same load again" has them all.
- 1,000 tasks in 5 projects, with descriptions of 200 to 4,000 characters: a whole board is
  2.5 MB. The access store has 78 policies, 151 attachments and 24 containers.
- 20 people with the rights of a member. Each has the board open and does something every
  20 to 60 s: opens a task (40 %), moves one (30 %), writes a note (20 %), opens the board
  again (10 %).
- 4 live agents in sandboxes of their own, one turn a minute, each turn three tool calls over
  MCP. It is the test agent: no model is called.
- A second part adds the saves: an administrator makes a round of 10 saves, waits 10 s, and
  starts again. That is much more than an administrator does.

## Numbers

One caller, nobody else (median):

| Call | Before | After | Processor time of the API, before → after |
|---|---:|---:|---:|
| The whole board, 1,000 tasks | 11.6 s | 0.73 s | 8.1 s → 0.9 s |
| The card of one task, after a change | 0.78 s | 0.16 s | 0.69 s → 0.08 s |
| The page of a task | 1.16 s | 0.23 s | 0.89 s → 0.13 s |
| A move | 2.5 s | 0.52 s | 1.8 s → 0.40 s |

20 people at the pace above, no agents (median / 95 %; after: 22, 240, 9 and 7 calls):

| Call | Before | After |
|---|---:|---:|
| The whole board | none in 30 s: every call timed out | 1.1 / 2.6 s |
| The cards after a change | no change was heard | 2.2 / 3.6 s |
| A move | the people had no board to move on | 1.4 / 3.7 s |
| The page of a task | none in 30 s | 0.68 / 2.3 s |

One move with 20 boards open: the mover has the answer in 0.27 to 0.42 s, and every board
shows the change 1.5 to 1.7 s after the move.

20 people and 4 live agents (median / 95 %, calls):

| Call | Quiet, 2 minutes | Long, 5 minutes |
|---|---:|---:|
| The whole board | 3.2 / 6.2 s (24) | 4.2 / 8.3 s (32) |
| The cards after a change | 1.9 / 8.0 s (379) | 3.0 / 10.1 s (1,182, 6 failed) |
| A move | 1.4 / 5.5 s (16) | 1.8 / 6.9 s (43) |
| The page of a task | 0.95 / 8.7 s (15) | 0.71 / 7.5 s (45) |
| A tool call of an agent: the task | 2.3 / 12.8 s (8) | 1.6 / 13.0 s (18) |
| A tool call of an agent: a note | 3.7 / 7.3 s (8) | 1.6 / 12.9 s (18) |

The same with an administrator who saves offers and policies at the same time:

| Call | Quiet, 2 minutes | Long, 5 minutes |
|---|---:|---:|
| The whole board | 3.4 / 7.6 s (24) | 3.9 / 9.0 s (28) |
| The cards after a change | 6.2 / 9.6 s (546) | 7.7 / 35.8 s (1,454, 1 failed) |
| A move | 4.7 / 7.5 s (16) | 6.2 / 35.4 s (39) |
| The page of a task | 3.8 / 14.6 s (15) | 8.3 / 32.6 s (41) |
| A tool call of an agent: the task | 12.8 / 22.1 s (8) | 12.7 / 19.6 s (12) |
| A tool call of an agent: a note | 5.7 / 10.6 s (8) | 11.6 / 13.6 s (11) |
| A turn of an agent with no answer in 60 s | 0 | 4 |

The API uses 70 % of a core on average, all of it at each change, and all of
it on average in the part with the saves.

**6 people, no agents**, 5 minutes (median / 95 %, calls): whole board 1.2 / 1.6 s (9), cards after
a change 0.91 / 2.9 s (48), move 0.51 / 1.7 s (7), page of a task 0.32 / 2.2 s (15). The machine was
busy (load average 11 to 14).

**The same load again.** All runs of 2 minutes with the present code, from the quietest machine
to the busiest (95 %, without → with the saves):

| Load average, middle / most | The cards after a change | A move | Offer at the organization |
|---:|---:|---:|---:|
| 4.5 / 6.2 | 8.0 → 9.6 s | 5.5 → 7.5 s | 11.7 s (4) |
| 6.4 / 13.6 | 5.3 → 20.4 s | 3.9 → 22.4 s | 13.1 s (4) |
| 7.6 / 28.5 | 4.2 → 52 s | 4.2 → 55 s | 37.9 s (2) |
| 27.6 / 35.5 | 22.3 → 41 s | 19.3 → 32 s | 35.7 s (2) |

No run meets a target of the board or of the move, and in no run are all the saves below 10 s.

**The pace counts more than the number of people.** Each change makes every open board read
again: with 20 boards, one move costs about 2 to 2.5 s of processor time. So one API process takes
about one change every 2.5 s. With people who act every 5 to 15 s (0.6 changes a second) the
queue grows: 10 s for a card, 9 s for a move.

Saves of access (median / 95 %, calls):

| Save | Alone | With 20 people and 4 agents, quiet | The same, long | Result |
|---|---:|---:|---:|---|
| Offer of a feature, workspace | 0.88 / 1.3 s (16) | 8.3 / 11.5 s (4) | 5.8 / 14.6 s (8) | met alone, **not met** under load |
| Offer of a feature, organization | 1.1 / 1.5 s (16) | 2.6 / 11.7 s (4) | 7.2 / 14.6 s (8) | met alone, **not met** under load |
| Offer of a feature, platform | 0.48 / 0.56 s (16) | 0.88 / 5.0 s (4) | 2.3 / 14.8 s (8) | met alone; under load only on a quiet machine |
| A policy that all members hold | 0.13 / 0.51 s (16) | 0.27 / 2.0 s (4) | 1.7 / 12.6 s (8) | met alone; under load only on a quiet machine |
| A new policy | 0.33 / 0.41 s (8) | 0.46 / 0.79 s (2) | 1.3 / 15.1 s (4) | met alone; under load only on a quiet machine |
| A policy given to a person | 0.11 / 0.12 s (8) | 0.58 / 4.8 s (2) | 0.25 / 11.4 s (4) | met alone; under load only on a quiet machine |

The first save after a start of the API takes up to 6 s: its caches are empty. A save that
does not end was reported once, after an edit of both level policies and a restart. The same
steps on this store took 0.2 to 5.8 s each, each time. The calculation that ran then
(`grants.within_chain`) multiplied equal parts at each level of a chain: it keeps each once now.

**Worker threads.** The API runs its blocking calls in 40 threads. In the long run, without
the saves, all 40 were in use for 8 % of the time, and at most 91 calls waited for one. So they are a part of the slow moves, but not the cause: the threads are in use because
their calls wait for the one core. More threads give no more speed. A read of the board now takes one
thread, not two.

**"Needs you" comes a little later.** The items of a person come from a read of all boards, which
starts 3 s after a change. While changes go on, the reads rest: at most 10 s between two. So an item
of an agent that waits for a person comes about 3 s after the agent says so, and one of another
change up to 10 s after it, plus the time of the read (2 to 4 s under this load, less than 1 s
without). An item that opens and closes between two reads is not in the history. The work of
an agent is not lost: its session tells it at once.

## What was corrected

| Cause | Correction |
|---|---|
| A whole board read each project's tasks again for the states of its cards, and the runs by the ids of all tasks | The projects are read side by side, each thing once |
| One operation read the same document many times | An operation that only reads asks the store for each document once (`one_view`) |
| Each open board made its own read of the same change | Those who ask at the same moment share one read, which began after each of them asked (`SharedReads`). What each may see is decided after it |
| A read of PostgreSQL took a row lock, so a transaction id, so a flush of the log at its end | A read sees one snapshot, and locks nothing |
| A move read the whole project for its new place, and the whole page of the task for the check | It reads the cards of the column, and the card alone |
| The waits read all boards at the moment of the change | They are read 3 s after. While changes go on they rest, 10 s at most. The session of an agent tells its work and its questions itself |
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
