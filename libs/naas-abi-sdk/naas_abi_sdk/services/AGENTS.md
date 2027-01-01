# SDK service proxies

Expose async methods with core service argument names and defaults, while keeping
all runtime imports independent of ABI core. Protobuf conversion belongs here;
module business code receives Python values and SDK DTOs. User-requested service
facades supersede the original protobuf-only module API. Low-level clients remain
available through the explicitly named engine.rpc boundary.

DTOs in models.py are generated from protobuf descriptors. Regenerate with
`uv run python tools/generate_services.py` from the SDK project. Generated service
methods use core source signatures at generation time only. Cover behavior with
conversion tests and the isolated ergonomic module demo. Unsupported framework
operations must fail explicitly. Do not replay failed mutations.

`TripleStoreService.query_stream` and `export` are async context managers over
the engine's `transfer/v1` streams:
`rows` and `triples` are async iterators read once inside the block, frames are
fetched as they are iterated, and an engine without the stream endpoint falls
back to the unary `query`/`get`.

`AgentSessionService` (`agent_session.py`, hand-written; DTOs `AgentSession`,
`AgentSessionEvent`, `AgentSessionPage` generated) drives agent sessions on the
serving engine: `start` (in the workspace's container: `call_context.inside`),
`prompt`, `answer`, `cancel`, `resume`, `close`, `list`, `list_all`, `get`,
`events`, and `follow(session_id, after_seq=)`, an async iterator of the events
after a `seq`, stored then live, until the session is closed or failed. A
follow ends when its engine drains; the iterator opens it again from the last
`seq` it gave, with no gap and no duplicate. Failures (an open or a follow
that fails, a follow that ends short with no event) back off (0.05 s, doubled,
at most 2 s) and raise `ProviderUnavailable` after `reconnect_seconds` of one
outage; a follow that gives an event or stays up 5 s ends the outage. A
refusal at the open, an unreadable frame or event, and a gap
(`FollowUnreadable`) are raised at once, after the readable events before
them. A module must know the event kinds of its engine: update modules first. Close it with `aclosing` when you stop early. Core's `services/agent_session/AGENTS.md`, "NATS", has the contract.

For an administrator: `list_live(workspace_id=)` and `stop(session_id)` (a
workspace's: the live sessions of its people, without their titles, and the end of
one), and `stop_all_agents(reason)`, `allow_agents_again(reason)` and
`agents_stop()` (the platform's; an `AgentsStop`). Core's
`services/agent_session/AGENTS.md`, "The stop of all agents", has the contract.

A terminal takeover (the owner only): `take_over(session_id, cancel_turn=)`,
`give_back(session_id)`, and `attach_terminal(session_id, cols=, rows=)`, a
`TerminalTab` (use it in `async with`). `receive()` gives the TUI's output
(`bytes`), a `TerminalStatus` (`writer`: this tab has the keyboard) and last a
`TerminalEnded`; `send` is input (False when the tab does not have the
keyboard), with `resize`, `take_keyboard` and `give_back`. Its frames are
app.v1 frames on stream inboxes (`app_frames`). `take_over` and `give_back`
wait `TERMINAL_CALL_SECONDS` (120), more than the client's deadline: the
engine answers `TERMINAL_TIMEOUT` after 90 s while the work goes on, and a
`give_back` returns the session `starting` when its agent is not up by then.
`Transport.call(..., timeout=)` sets one call's deadline. Core's
`services/agent_session/AGENTS.md`, "Terminal takeover", has the contract.

`WorkService` (`work.py`, hand-written; DTOs `Project`, `Task`, `TaskNote`,
`TaskFile`, `TaskLink`, `TaskEvent`, `TaskRun`, `TaskDetail`, `BoardWorkflow`,
`Schedule`, `ScheduleChoice`, `ScheduleFile`, `ScheduleRun` generated,
`TaskFileContent` and `ScheduleFileContent` written in the generator) calls the
serving engine's work service: projects, the board and its tasks, notes, links,
stage approvals, runs, workflows and schedules, with the core names and
defaults (a model's fields are keyword arguments). `update_task(links=[])`
clears the links; None keeps a field. `add_file(task_id, name, content_type,
data)` and `read_file` send a file's bytes (at most 25 MB) on the
`abi.svc.work.v1.transfer` stream. Schedules: `list_schedules`, `get_schedule`,
`create_schedule` (the caller is its owner), `update_schedule` (None keeps a
field, `links=[]` clears the links, `clear` names the fields to empty,
`project_id` moves it, `version` is the one read), `pause_schedule`,
`resume_schedule`, `delete_schedule`, `run_schedule` (run now:
`WorkBusy`, with the open `task_id`, while the task of its last run is open),
`hand_over_schedule`, `preview_schedule`, `remove_schedule_file`, and
`add_schedule_file` and `read_schedule_file` on the same transfer stream
(operations `add_schedule_file`, `read_schedule_file`; 25 MB a file).
A transfer is sent again while no engine opens it. After an upload's start, only the
work service's own refusals that prove it did nothing keep their class
(`PERMISSION_DENIED`, `INVALID_ARGUMENT`, `PAYLOAD_TOO_LARGE`,
`VERSION_CONFLICT`, and `UNAVAILABLE`, sent again); a lost engine, a timeout,
a broken frame sequence and any other refusal (`NOT_FOUND` too) are
`WorkResultUnknown`, as in the engine's client. A read's refusals keep their
class. Errors: `NotFound`,
`PermissionDenied`, `WorkInvalid`, `WorkConflict` (`version`: the stored
version), `WorkBusy` (`BUSY`; `task_id`: the open task), `WorkResultUnknown`
(it may have been done: never sent again) and
`WorkUnavailable`, sent again (0.05 s, doubled, at most 1 s) for
`unavailable_seconds` (10 s) first: no engine held the work, nothing was done.
Core's `services/work/AGENTS.md`, "NATS", has the contract.
