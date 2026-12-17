# Email Service — AGENTS.md

> Scope: `libs/naas-abi-core/naas_abi_core/services/email/`. Canonical reference for agents.

## Purpose

Send transactional email through pluggable backends. Publishes `EmailSent` / `EmailError` events through the event service when available.

## Files

```
email/
├── EmailPorts.py              # IEmailAdapter
├── EmailService.py            # public service
├── EmailFactory.py            # pre-wired builders
├── iam_catalog.py             # the email:* actions and resource types
├── adapters/secondary/
│   ├── SMTPAdapter.py
│   ├── SESAdapter.py
│   ├── SendGridAdapter.py
│   └── FilesystemAdapter.py
├── ontologies/                # EmailSent, EmailError
└── tests/                     # incl. email_authorization_test.py (IAM, in process and over NATS)
```

## Port (`EmailPorts.py`)

```python
class IEmailAdapter:
    def send(
        to_email: str,
        subject: str,
        text_body: str,
        html_body: str | None = None,
        *,
        from_email: str,
        from_name: str | None = None,
        reply_to: str | None = None,
        attachments: list[EmailAttachment] | None = None,
    ) -> str | None          # id of the kept copy, or None

    # Kept sent mail (optional; defaults raise SentEmailsNotKept):
    def list_sent(*, limit=100, before=None) -> list[SentEmailSummary]   # newest first
    def get_sent(message_id) -> SentEmail                                # SentEmailNotFound
    def delete_sent(message_id) -> None                                  # the copy only
```

Only `FilesystemAdapter` keeps sent mail (`<directory>/<epoch ms>-<uuid>.eml`,
ids increasing per adapter). Provider adapters (SMTP, SES, SendGrid, Outlook)
inherit the defaults: they keep nothing, and say so with `SentEmailsNotKept`
(a `NotImplementedError`). Over NATS: `list_sent`/`get_sent`/`delete_sent`
endpoints, error codes `SENT_EMAILS_NOT_KEPT` and `SENT_EMAIL_NOT_FOUND`;
`SendResponse.message_id` carries the kept id. Deleting a kept copy never
recalls the message.

Recipients (`to_email`, `to_emails`, `cc_emails`) go through
`resolve_recipients`, which the service calls before sending and every adapter
calls again: a string or a list, split on commas, trimmed, de-duplicated. Each
part must be one bare address (`a@example.com`: dot-atom local part, DNS host
name), else `InvalidRecipient` (a `ValueError`; `INVALID_RECIPIENT` over NATS,
never retried). Spaces and line breaks at the edges of a part are trimmed; a
display name, a quoted local part, an address literal, a line break inside a
part or a second `@` is refused there, so no caller has to check addresses
itself (#921). Addresses are ASCII, by decision: a Unicode address
(`user@bücher.de`) is refused, since no adapter negotiates SMTPUTF8; its
punycode form (`user@xn--bcher-kva.de`) is a plain address.

### Sender and delivery errors

A send with `from_email=""` leaves from the adapter's default sender
(`resolve_sender`): Outlook's `user`, the optional `from_email` of the SMTP,
SES and SendGrid configs, `no-reply@localhost` for `FilesystemAdapter` (kept,
not sent). The built-in identity provider sends its sign-in codes this way
unless `ABI_IDP_FROM_EMAIL` names a sender, so a deployment's one mailbox is
configured once, here (#1643).

The mail did not leave → `EmailDeliveryError` (a `RuntimeError`): no sender at
all (raised before the provider is called), or the provider's refusal (Graph,
SendGrid, an SMTP relay), with the provider's answer and never a credential.
Over NATS it is `EMAIL_DELIVERY_FAILED` with that message, so the calling
module logs the cause (the SDK raises `EmailDeliveryFailed`); every other
failure stays `INTERNAL` with no detail.

## Service API (`EmailService.py`)

```python
EmailService(adapter: IEmailAdapter)

send(to_email, subject, text_body, html_body=None, *,
     from_email, from_name=None, reply_to=None, attachments=None) -> str | None
# → publishes EmailSent on success, EmailError on failure; returns the kept id
list_sent(limit=100, before=None) / get_sent(id) / delete_sent(id)   # delegate
```

## Authorization

`EmailService` checks every operation with IAM when it is wired with it (an
owner); a facade over NATS is not, and the owner it calls checks, as the
request's verified caller (see [`services/iam/AGENTS.md`](../iam/AGENTS.md),
"Enforcing in a domain service"). The catalog is `iam_catalog.py`, registered at
boot. Resource types: `sender/<from address>` (opaque id, platform-level;
`sender/default` when `from_email` is empty) and `message/<id>` (opaque id,
placed: the id of a kept copy).

| Operation | Action (level) | Resource |
|---|---|---|
| `send` | `email:Send` (write) | `sender/<from_email>`; creates `message/<id>` |
| `list_sent` | `email:ListSent` (list) | each `message/<id>` listed |
| `get_sent` | `email:GetSent` (read) | `message/<id>` |
| `delete_sent` | `email:DeleteSent` (write) | `message/<id>` |

- A kept copy is placed, as the engine, in the container of the call when it
  is sent (`CallContext.container`), so the workspace's roles reach the
  mail their members sent; deleting it forgets the placement. A send in a
  container needs `email:Send` on a message there too (`<container>/email:message/...`),
  checked before anything is sent (`guard.require_new`) and again on the kept id
  (`guard.place_new`): a sender cannot put mail in a workspace it may not send in.
  A send in no container needs the sender only; its copy is placed nowhere.
- `list_sent` filters per message: `limit` applies after filtering, so a page of
  the adapter may yield fewer rows and the service pages on until it has
  `limit` or the adapter runs out.
- A caller who cannot see a kept message gets `SentEmailNotFound`
  (`SENT_EMAIL_NOT_FOUND`), as for a missing id; one who can see it but not
  perform the action gets `PermissionDeniedError` (`PERMISSION_DENIED`).
- `EmailSent` / `EmailError` are recorded through `EventService.emit`: appended
  as the engine, never raising, so the sender needs no right on the event log.

## Available Adapters

| Adapter | Backend / Notes |
|---|---|
| `SMTPAdapter` | SMTP — TLS/SSL, auth, custom timeout, default `from_email` |
| `SESAdapter` | AWS SES — lazy-loads boto3, default `from_email` |
| `SendGridAdapter` | SendGrid Mail Send API — lazy-loads requests, default `from_email` |
| `MicrosoftOutlookAdapter` | Microsoft Graph (app-only) — `user` is the default sender mailbox |
| `FilesystemAdapter` | Writes `.eml` files to disk (dev / test), default `from_email` `no-reply@localhost` |

## Factory (`EmailFactory.py`)

```python
EmailFactory.EmailServiceSMTP(host, port, username=None, password=None,
                              use_tls=False, use_ssl=False, timeout=10,
                              from_email=None)
EmailFactory.EmailServiceFilesystem(directory, from_email="no-reply@localhost")
EmailFactory.EmailServiceSES(region_name=None, aws_access_key_id=None,
                             aws_secret_access_key=None, aws_session_token=None,
                             from_email=None)
EmailFactory.EmailServiceSendGrid(api_key, base_url="https://api.sendgrid.com/v3",
                                  from_email=None)
EmailFactory.EmailServiceMicrosoftOutlook(tenant_id, client_id, client_secret, user)
```

## Tests

```bash
uv run pytest libs/naas-abi-core/naas_abi_core/services/email/tests/
uv run pytest libs/naas-abi-core/naas_abi_core/services/email/tests/EmailService_events_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/email/tests/email__secondary_adapter__generic_test.py
uv run pytest libs/naas-abi-core/naas_abi_core/services/email/tests/email_default_sender_test.py
```

## Adding a new adapter

1. Implement `IEmailAdapter.send` in `adapters/secondary/<Name>Adapter.py`. Match the exact keyword-only signature for `from_email`, `from_name`, `reply_to`. Take an optional default sender and pass `resolve_sender(from_email, default)` to the provider; raise `EmailDeliveryError` for a provider's refusal.
2. Run the generic contract tests against it.
3. Add a `EmailFactory.<Name>(...)` builder for zero-config setup.

## NATS RPC adapters

`adapters/primary/email__primary_adapter__NATS.py` exposes the service's
protobuf endpoints. `adapters/secondary/EmailSecondaryAdapterNATSClient.py` implements the outbound
port. Wire contracts live under `naas_abi_core/proto/email/v1/`.

Every primary runs its domain call as the verified caller: it authenticates the
request with `nats_rpc.authenticate_request` (built on `engine/nats_identity.py`,
it answers a refusal itself) and hands that `CallContext`
(`engine/call_context.py`) to its dispatcher. The actor is the
token's identity; the user it acts for is named by the token itself: a
delegated token (`abi:delegated:agent`, `act` the acting service, `sub` the user)
made by IAM's token exchange, never a header (the old `Abi-On-Behalf-Of` header is
refused); trace and container come from the request's `context`. Never read identity from request fields
(`principal_id` and `tenant_id` are reserved). Clients of `api` and `engine` send a
delegation for the current call's user, and the call's trace and container. The domain service then authorizes the call (see "Authorization").

Clients inherit connection, JWT renewal, deadlines, and error handling from
`naas_abi_core.engine.nats_rpc.NatsRPCClient`; keep domain conversion and exception
mapping in the adapter. Primaries use `respond_protobuf` for bounded replies.
Requests and replies above the broker limit (8 MiB, or lower) overflow as
transfer frames up to 256 MiB; above
that, at the overflow host's capacity, or with an older peer, the call fails
with non-retryable `PAYLOAD_TOO_LARGE`. Micro-service error headers raise
instead of becoming an empty success. Overflowed values are held whole in
memory; results that should not be require streaming or a storage reference. No RPC is automatically replayed after transport failure:
a timeout can hide a completed operation. Reconcile its outcome before retrying.
`close()` releases only the client's transport, including for vector storage.

Run the colocated NATS tests with `--import-mode=importlib`; shared regressions
are in `engine/nats_rpc_test.py` and `engine/nats_rpc_integration_test.py`.
The latter uses a local `nats-server` executable without Docker.
