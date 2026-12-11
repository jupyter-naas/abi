-- #904 An2: the nonce and the PKCE code verifier of a sign-in in flight are stored
-- encrypted under the secrets key (Fernet), as the provider's tokens of a session are.
-- The ciphertext is longer than the value: the columns grow. A sign-in started before
-- the upgrade (stored as such) answers expired_request and is started again.
-- @dialect: postgresql
-- SQLite has no column lengths to grow: a no-op there.
ALTER TABLE oidc_login_requests ALTER COLUMN nonce TYPE VARCHAR(512);
ALTER TABLE oidc_login_requests ALTER COLUMN code_verifier TYPE VARCHAR(512);
