# Jobs: a schedule that keeps failing pauses itself, and a probe resumes it

- **Status:** Proposed
- **Date:** 2026-12-19
- **Issues:** jupyter-naas/zen#304 (the incident below)

## Context

On zen, the OpenRouter credits ran out on 2026-12-11. Four one-minute summary jobs and
an hourly Intelwatch job then failed about 1,540 times in a week. Each run was a paid
call refused with HTTP 402. The noise buried the other failures in Platform Settings ›
Orchestrations, and nobody paused the jobs, because nothing said they should be.

ABI already has what a pause needs:

- **One pause per job.** A document in the job module's own namespace,
  `job_pauses_collection(project)`, id the job's name: `{"paused": true, "by", "at"}`.
  Nexus writes it when a platform admin pauses a schedule in Orchestrations, and
  deletes it on Resume (`document_job_pauses.py`).
- **The host reads it.** `JobHost._paused` reads it (cached `PAUSE_TTL_SECONDS`); a
  tick of a paused schedule is recorded SKIPPED with `PAUSED_REASON`, and a manual
  trigger still runs.
- **The run store.** Every run is a record in `runs_collection(project)`, with its
  status, trigger kind, error, `started_at` and `finished_at`, indexed on `job`,
  `status` and `finished_at`.

Other orchestrators stop a failing schedule too. We checked each of these against its
own documentation:

- **Apache Airflow 2.9+.** The DAG parameter `max_consecutive_failed_dag_runs`
  (default from `[core] max_consecutive_failed_dag_runs_per_dag`, `0`: never) has the
  scheduler pause a DAG after that many consecutive failed runs. It is marked
  experimental. The DAG stays paused until a user unpauses it.
  ([configuration reference](https://airflow.apache.org/docs/apache-airflow/stable/configurations-ref.html))
- **Temporal Schedules.** The policy `pause_on_failure` (default false) pauses a
  schedule when a workflow it started fails or times out, after its retry policy;
  cancellation and termination do not count. A person unpauses it.
  ([Schedules](https://docs.temporal.io/schedules))
- **Prefect Automations.** An automation can run the action `pause-deployment`
  (which pauses the deployment's schedule) on a reactive trigger: `threshold` failed
  flow runs `within` a period. Resuming is another action, or a person.
  ([Automations](https://www.prefect.io/docs/v3/concepts/automations))
- **Make.** A scenario that ends with an error a number of times in a row (3 by
  default, "Errors before deactivation") is deactivated, and Make sends a
  notification. ([Error handling](https://help.make.com/Overview-of-error-handling.md))
- **Zapier.** A Zap is turned off when it errors 95% of the time and has run more than
  20 times in the past 7 days; the account owner gets an email before.
  ([Zap is not running](https://help.zapier.com/hc/en-us/articles/8496216132621-Zap-is-not-running))
- **Circuit breaker.** The pattern Michael Nygard popularized in *Release It!*:
  after a wait the breaker goes half-open and lets a trial call through; success
  closes it, failure opens it again
  ([Fowler](https://martinfowler.com/bliki/CircuitBreaker.html); Hystrix's
  `circuitBreakerSleepWindowInMilliseconds`, resilience4j's
  `waitDurationInOpenState`).

The schedulers pause and wait for a person; the circuit breaker probes and closes
itself. Here a paid dependency comes back on its own (credits are topped up), so we
take both: pause like Airflow or Temporal, resume like a breaker.

## Decision

1. **Trigger.** When a **scheduled** run ends FAILED or TIMED_OUT (after its last
   attempt), its host reads the job's finished runs, newest first, back to the last
   SUCCEEDED run of any trigger. It counts the scheduled runs that failed; SKIPPED and
   CANCELLED runs, and failed manual or event runs, neither count nor end the streak.
   When at least `failures` (N) of them span at least `min_span` (T), from the start
   of the oldest to the end of the newest, the host writes the job's pause document:

   ```json
   {"paused": true, "by": "auto", "at": "<now>", "reason": "<last error, first line>",
    "failures": N, "since": "<start of the oldest failure counted>", "run_id": "<run>"}
   ```

   - It writes only where no pause is (`if_version=0`): a person's pause is never
     overwritten, and of several replicas one writes it.
   - The reason is the error's first line, through `scrub_secrets`, at most 300
     characters.
   - Runs are read 100 at a time and no further than the answer needs, at most 1,000
     (what retention keeps by default). A streak that fills all 1,000 pauses whatever
     its span: a job failing that often never keeps an hour of runs.
   - Manual and event runs never pause a job.
2. **Defaults.** `N = 5`, `T = 1 h`, probe every `P = 6 h`. A one-minute job pauses
   after about an hour of failures (about 60 runs), an hourly one after five hours, a
   daily one after five days. Engine setting `nats.jobs.auto_pause`
   (`enabled`, `failures`, `min_span_minutes`, `probe_every_hours`) sets them for the
   jobs the engine hosts. SDK modules that host their own jobs use the defaults, as
   they do for retention.
3. **Probe.** A tick of a schedule paused `by: "auto"` runs instead of being skipped
   once `P` has passed since the pause or the last probe. The host claims the probe on
   the pause document (`probe_at`, `probe_run`, compare-and-set), so one replica runs
   it, and its retries run as it too. The run's trigger carries `"probe": "true"`.
   - Success: the host deletes the pause (only if it is still the automatic one it
     probed) and the schedule runs again.
   - Failure: the job stays paused; `reason` and `failures` are updated.
   - SKIPPED or CANCELLED: nothing changes until the next probe.
   - A pause a person set (`by` is a user) is never probed.
   - An automatic pause is probed even if the job opted out or the setting was turned
     off since: it always has its way out.
4. **Opt-out.** `auto_pause=False` on `JobDescriptor`, `@job`, `@workflow`,
   `declare_workflow` and `JobSettings`; host-side, like `skip_if_running`, so
   discovery does not publish it. The triple store snapshot job (a backup) opts out.
5. **One pause path.** The host writes the same document Nexus writes. Resume in
   Orchestrations deletes it, as for any pause. A person who pauses an auto-paused job
   replaces the document: the pause becomes theirs and is no longer probed. A person
   who resumes it while its streak is still there sees it paused again at the next
   scheduled failure: their resume acts as a probe.
6. **Telling it.** The host calls `on_pause_change(PauseChange)` once per transition,
   from the replica whose write made it: the module, the job, paused or resumed, the
   reason, the failure count, `since`, the run, and the Orchestrations path. By default
   it logs a warning with all of these. See *Open questions* for the inbox and email.
7. **UI.** Orchestrations shows the schedule's state next to its switch: "Paused
   automatically" as one warning badge, with the reason, the count and `since` on
   hover; the job's page says the same in one line. The switch resumes it as today.
   In a workspace, the reason is shown only to people who may read the job's runs,
   since it is the last run's error.

### The open point: can the host write its own module's pause document?

Yes, under the grants modules already hold; no kernel change.

- **SDK modules** (their own process) write with their service account. The default
  manifest grants `document:*` on their own namespace
  (`abi:document:collection/${module.id}/*`, `abi:document:document/${module.id}/*`,
  `naas_abi_sdk/permissions.py`). It is the grant the host already uses to write its
  run records and input claims in that namespace.
- **Engine-hosted jobs** run as `job/<module_id>`, whose policy (`job_policy`) allows
  `document:*` on `abi:document:*`.

The pause documents already lived in the module's namespace, so a module could always
write or delete them; this decision adds no reach. The kernel therefore does neither
the write nor the probe bookkeeping.

## Consequences

- A job failing on a dead dependency stops costing money after about `T`, and its noise
  stops burying other failures. The failures that paused it stay in the run history and
  in the Jobs failure badge.
- A job resumes on its own within `P` of its dependency coming back, at the cost of one
  run every `P` while it is down.
- A job that must keep retrying says so with `auto_pause=False`.
- The pause document gains fields (`reason`, `failures`, `since`, `run_id`,
  `probe_at`, `probe_run`); readers that only look at `paused` are unchanged.
- Each scheduled failure reads up to 100 run records, more only when the streak is
  long enough to pause; a job that fails every few seconds reads more until it pauses.

## Open questions

- **Inbox and email to platform admins.** The notification service (inbox, web push,
  delayed email) exists on `feat/work-platform` (#1692) but not on `main`, which this
  change targets. Also, a module's job host cannot list the platform admins; the engine
  or Nexus can. Until then, the transition is a warning log line, the state in
  Orchestrations, and the failure badge. Proposed follow-up once the service is on
  `main`: an `on_pause_change` that calls `notify` for the platform admins (category
  `security`, key `jobs/auto-pause/<module>/<job>/<at>`, link the Orchestrations path),
  wired in the engine for engine-hosted jobs and through an engine request for SDK
  modules.
- **SDK modules' settings.** They use the defaults. If a module needs other values, the
  module runner would read them from its configuration, as it could for retention.
