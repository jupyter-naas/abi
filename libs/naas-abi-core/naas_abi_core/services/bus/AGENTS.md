# Bus Service — AGENTS.md

> Scope: `libs/naas-abi-core/naas_abi_core/services/bus/`. Canonical reference for agents.

## Purpose

Message broker exposing **two independent delivery models**:

- **Pub/sub** — fanout, ephemeral, routing-key matched. Every subscriber receives every matching message. No persistence.
- **Work queue** — durable, exactly-one-consumer per message. Survives restart.

Both models emit `BusMessagePublished` / `BusMessageEnqueued` / `BusError` events through the event service.

## Files

| File | Role |
|---|---|
| `BusPorts.py` | `IBusAdapter` interface |
| `BusService.py` | Public service (event-emitting delegator over adapter) |
| `adapters/secondary/PythonQueueAdapter.py` | SQLite-backed, process-local |
| `adapters/secondary/RabbitMQAdapter.py` | RabbitMQ broker |
| `tests/` | Service + generic adapter contract tests |
| `ontologies/` | Event classes (`BusMessagePublished`, `BusMessageEnqueued`, `BusError`) |

## Port (`BusPorts.py`)

```python
class IBusAdapter:
    # pub/sub
    def publish(topic: str, routing_key: str, payload: bytes) -> None
    def subscribe(topic: str, routing_key: str, callback: Callable[[bytes], None]) -> Thread

    # work queue
    def enqueue(topic: str, routing_key: str, payload: bytes) -> None
    def dequeue(topic: str, routing_key: str, callback: Callable[[bytes], None]) -> Thread
```

Callback contract:

- Receives `bytes` payload.
- Raise `StopIteration` to end the consumer loop.
- Raise any other exception in `dequeue` to trigger redelivery (work queue only).

## Service API (`BusService.py`)

```python
BusService(adapter: IBusAdapter)

publish(topic, routing_key, payload)             # → BusMessagePublished | BusError
subscribe(topic, routing_key, callback) -> Thread
enqueue(topic, routing_key, payload)             # → BusMessageEnqueued | BusError
dequeue(topic, routing_key, callback) -> Thread
```

## Available Adapters

| Adapter | Backend / Notes |
|---|---|
| `PythonQueueAdapter` | SQLite (WAL), 60s broadcast retention, at-least-once delivery, in-memory or file persistence |
| `RabbitMQAdapter` | RabbitMQ topic exchanges, durable queues for work, exclusive ephemeral queues for pub/sub, auto-reconnect on stale publishes |

## Instantiation

No factory file:

```python
from naas_abi_core.services.bus.BusService import BusService
from naas_abi_core.services.bus.adapters.secondary.PythonQueueAdapter import (
    PythonQueueAdapter,
)
from naas_abi_core.services.bus.adapters.secondary.RabbitMQAdapter import (
    RabbitMQAdapter,
)

bus = BusService(PythonQueueAdapter(persistence_path="bus.sqlite", journal_mode="WAL"))
bus = BusService(RabbitMQAdapter(rabbitmq_url="amqp://guest:guest@localhost/"))
```

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/bus/
uv run pytest libs/naas-abi-core/naas_abi_core/services/bus/tests/BusService_events_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/bus/tests/bus__secondary_adapter__generic_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/bus/adapters/secondary/PythonQueueAdapter_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/bus/adapters/secondary/RabbitMQAdapter_test.py
```

## Document change events

The document service's outbox relay publishes the change events of document
batches on `abi.document.outbox.<namespace>` and enqueues them on
`abi.document.outbox_queue.<namespace>`, routing key `<partition>`; compute both
with `outbox_topic` / `outbox_route` in `services/document/DocumentPort.py`
(see "Partitions, batches and change events" in `../document/AGENTS.md`).

## Caller identity

The bus has no IAM catalog: it carries messages, and what a consumer does with
one is checked by the service it then calls. A consumer runs as whoever started
it: every adapter starts its consume loop on a thread that runs in a copy of the
subscribing call's `CallContext` (`contextvars.copy_context().run`). A consumer
started with no context (a thread that did not copy it) is anonymous, and every
kernel service denies it. Subscribe from code that runs as the identity the
handler needs (`as_service_account(...)` for work of the platform's own); a new
adapter must keep this when it starts threads.

## Adding a new adapter

1. Implement `IBusAdapter` in `adapters/secondary/<Name>Adapter.py`. All four methods.
2. Respect the delivery contracts: pub/sub fanout vs. work-queue exactly-one-consumer.
3. Run the generic contract tests (`tests/bus__secondary_adapter__generic_test.py`) against the new adapter.
4. Document any backend-specific topic/routing-key syntax in a module docstring.

## NATS / JetStream adapter

`adapters/secondary/NATSJetStreamAdapter.py` uses Core NATS for pub/sub and
JetStream for durable work queues. Publish/enqueue each attempt a send once;
a lost flush or publication acknowledgement does not prove the message was not
accepted. Exceptions retain their original type. The adapter does not replay the
send or replace a connection merely because it is reconnecting. Reconnect-time
outgoing buffering is disabled so expired sends are not queued for later delivery.
Consumer acknowledgements/redelivery remain separate: callbacks must tolerate
at-least-once delivery. The port has no stable idempotency-key contract yet.

Payloads above the broker's `max_payload` (header block counted, JetStream's own
header reserved) travel as claim checks (`naas_abi_sdk.claim_check`): stored in the `ABI_CLAIM_CHECKS` stream
under the topic's scope and replaced by a reference that subscriber and worker callbacks resolve
before they run, wire-compatible with the SDK `BusClient`. Up to 256 MiB; stored
values expire after 7 days, so a queued item must be consumed within that time.
