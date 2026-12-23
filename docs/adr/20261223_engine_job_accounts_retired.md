# The serving engine retires the jobs accounts of modules it no longer loads

- **Status:** Proposed
- **Date:** 2026-12-23
- **Issues:** #1676

## Context

The engine runs the jobs of each engine module as a service account of its own,
`job/<module_id>`, holding `builtin.job` (`EngineJobLoader.job_identity`). A module id
names one module of the platform, so IAM refuses it to a remote module while an engine
module has it (`IAMService._module_id_refused`). Until now, "has it" meant that a
`job/<module_id>` account existed and was not deleted.

Nothing retired that account when the module left the engine's configuration. A module
moved out of the engine to a remote SDK module was refused forever (`Module id ... is an
engine module's`), and its container stayed unhealthy until someone ran
`abi iam service-account delete job/<module_id>`.

Deleting is also a one-way door. A deleted account keeps its name (`service_account_name`
is unique), so `job_identity` finds it again if the module comes back to the engine, and
nothing can be attached to a deleted principal: its jobs then run as an account that holds
nothing.

## Decision

- An engine module has its id while its `job/<module_id>` account, not deleted, **holds
  `builtin.job`**. The account alone no longer reserves the id.
- At each start, the **serving engine** retires the jobs account of every module it no
  longer loads (`EngineJobLoader.retire_job_accounts`, from `EngineJobLoader.start`): it
  detaches `builtin.job` from each `job/<module_id>` whose module is not one of this
  start's job owners (the engine modules and the kernel's job owners). It does this in NATS
  mode whether jobs are enabled or not, since a module that is still configured keeps its
  id even with jobs off. A failure is logged and does not stop the engine's start.
- A module that comes back gets `builtin.job` again from `job_identity`, on the same
  account, and its id is the engine's again.

Retiring detaches one policy. The other options were rejected:

- **Deleting the account** would lose the attachments an administrator added to it, and
  could not be undone (see Context).
- **Suspending it** would mix two meanings: a suspension an administrator made to stop a
  module's jobs would look like the engine's own, so the engine could not resume its own
  suspensions without overriding the administrator's.
- **Having `_module_id_refused` ignore a job account whose module this start does not
  load** would make the answer depend on the process that asks. The `api` processes, a
  standby engine and `abi iam` each hold an `IAMService` on the same store, and none of
  them knows the serving engine's modules. The store has to say it.

## Consequences

- A module moved from `- module:` to a remote SDK module is accepted at the next start of
  the serving engine, with no manual step.
- **Only the serving engine retires.** It owns the job accounts and hosts the jobs, and
  `start` runs only there (or in an engine without NATS, which skips retiring). Client,
  `api`-mode and standby engines never retire. A standby that takes the lease retires
  when it starts the jobs. One serving engine per NATS account (the ownership ADR), with
  one IAM store per platform, means no other engine's modules are retired. Two serving
  engines of different projects on one IAM store would retire each other's jobs accounts.
  That layout is not supported, and job account names carry no project for that reason.
- **What retiring loses.** Only the `builtin.job` attachment, which `job_identity` makes
  again. The account keeps its id, so audit records, the activity log and run history that
  name it stay readable. It keeps its status (an administrator's suspension stays) and
  every other policy attached to it, and its keys if it has any (the engine signs a job
  account's tokens in process). A module missing from one start (disabled, or its entry removed by
  mistake) gets everything back at the next start that loads it.
- **A module that moves back** takes the id back from the remote module account. That
  account then holds nothing again, as before this change. Remove the remote module before
  moving it back.
- An account deleted by the old workaround stays deleted. Moving that module back into
  the engine still needs a new module id. This change does not undo deletions made
  before it.
- Tests: `EngineJobLoader_test.py` (`test_a_module_that_leaves_the_engine_frees_its_id_for_a_remote_module`),
  `IAMService_module_ids_test.py` (`test_module_id_is_freed_when_its_engine_module_leaves`).
