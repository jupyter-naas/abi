-- An organization's own offer, under the platform's limit (#1912, ADR
-- 20261208_organization_offer_layer).
--
-- "<O> access" is the platform's limit on organization O; "<O> offer", O's own policy under
-- it, says what O offers its workspaces. Its id is recorded with the organization's row;
-- null for a workspace, and for an organization until organization_offer_v1 makes it.
ALTER TABLE container_defaults ADD COLUMN IF NOT EXISTS offer_policy_id VARCHAR(64);
