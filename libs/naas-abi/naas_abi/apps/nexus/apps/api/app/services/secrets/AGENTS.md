# Workspace secrets - AGENTS.md

## Purpose

A workspace's secrets (API keys, tokens, credentials) that its providers, agents and servers use at run time.
People list them masked and change them; nobody reads a value back over HTTP. Nexus's runtime reads them with
`SecretsService.resolve_runtime_secret`.

## Files

| File | Role |
|---|---|
| `service.py` | `SecretsService`: list (masked), create, update, delete, `.env` import, runtime resolution, re-encryption at start; `mask_secret_value`, `secret_problems` |
| `secrets__schema.py` | Inputs and outputs, the key and value rules (`SECRET_KEY_PATTERN`, `SECRET_KEY_MAX_LENGTH`, `SECRET_VALUE_MAX_LENGTH`), `SecretValidationError` |
| `migration.py` | `move_to_secrets_key`: at start, what an old key encrypted moves under the secrets key, and each secret is bound to its row |
| `adapters/primary/secrets__primary_adapter__FastAPI.py` | `/api/secrets`: IAM's `ListSecrets`, `CreateSecret`, `UpdateSecret`, `DeleteSecret`, `ImportSecrets`, all admin level (the `settings` feature) |
| `adapters/secondary/postgres.py` | SQLAlchemy adapter |
| `../secrets_crypto.py` | Encryption (bound and unbound formats) |
| `../../core/secret_key.py` | The secrets key: configured, stored or generated; refused when weak |

## Rules

- **Admins list, nobody reads.** `ListSecrets` is admin level (catalog 19). A mask shows nothing of a value under
  20 characters and the last 4 of a longer one, never the first ones (`mask_secret_value`).
- **One rule for a key and a value**, however they are written: a key matches `SECRET_KEY_PATTERN` within
  `SECRET_KEY_MAX_LENGTH`, a value is non-empty within `SECRET_VALUE_MAX_LENGTH`. An import is checked whole
  before anything is written: an invalid key or an oversized value refuses it (400, naming each problem); a
  line with an empty value (`OPTIONAL=`, `X=""`) is skipped and named in the answer's `skipped`.
- **A secret is read with its row.** Every reader opens a value with `secret_binding(workspace_id, id)`:
  `SecretsService` (`to_output`, `resolve_runtime_secret`) and chat's provider keys (`ChatSecretRecord` carries
  the row's workspace and id). A reader without the binding fails once the start has bound the value.

## Decision: secrets bound to their row, a strong key or no start (#904, B8, Bn3, Bn7)

Masks showed 8 characters of every secret to every viewer; `/import` skipped the checks of create; every value
was Fernet under SHA-256 of the configured key, so a weak key was guessable offline from any ciphertext, and a
value copied into another row (or another workspace's) decrypted there.

Decision:

- Listing is the admins', masks as above (B8); `/import` checks like create (Bn3).
- A workspace secret is sealed with AES-256-GCM, its key derived from the secrets key (HKDF-SHA256), its
  workspace and id as associated data (`secret_binding`, the `v2:` format). Unbound values of before still open;
  every start binds them (`move_to_secrets_key`), and so does any change to a secret.
- A configured or stored secrets key shorter than 32 characters, or with fewer than 12 distinct characters, stops
  the start (`weak_secrets_key_reason`); the message says how to move: a new key as `NEXUS_SECRETS_KEY`, the
  current one as `SECRET_KEY` for one start (it is then a legacy key, and what it encrypted moves).
  Generated keys are 86 characters.

Consequences:

- Members and viewers no longer see the Secrets page's list (403, shown on the page) nor the Settings agent's
  `list_secrets` tool.
- The provider tokens of sessions stay unbound Fernet (short-lived, keyed by session in their own table).
- A deployment whose operator chose a weak key does not start until it moves to a strong one.

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/secrets \
  libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/secrets_crypto_test.py \
  libs/naas-abi/naas_abi/apps/nexus/apps/api/app/core/secret_key_test.py
```
