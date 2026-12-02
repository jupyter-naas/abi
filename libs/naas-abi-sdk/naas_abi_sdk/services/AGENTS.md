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
`seq` it gave, with no gap and no duplicate. A follow that fails backs off
(0.05 s, doubled, at most 2 s) and raises `ProviderUnavailable` after
`reconnect_seconds` of failures (an event resets the timer); a refusal at the
open, an unreadable frame or event, and a gap (`FollowUnreadable`) are raised
at once. Close it with `aclosing` when you stop early. Core's `services/agent_session/AGENTS.md`, "NATS", has the contract.
