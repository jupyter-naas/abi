-- An existing account invited to an organization it does not belong to yet (#905):
-- nothing is given until the person accepts in Nexus (services/people). The grant (the
-- level, org admin, workspaces, capability groups) is kept here, then applied as the
-- inviting person at acceptance; until then IAM holds nothing for it and nothing is
-- written in the person's drive. ``top`` is the IAM container whose people they would
-- join: the organization, or a workspace in no organization. ``workspace_id`` is set only
-- for the latter (its row goes with it); an organization's goes with the organization.
CREATE TABLE IF NOT EXISTS membership_invitations (
    id VARCHAR(255) PRIMARY KEY,
    user_id VARCHAR(255) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    top VARCHAR(512) NOT NULL,
    organization_id VARCHAR(255) REFERENCES organizations(id) ON DELETE CASCADE,
    workspace_id VARCHAR(255) REFERENCES workspaces(id) ON DELETE CASCADE,
    grant_json TEXT NOT NULL,
    profile TEXT,
    invited_by VARCHAR(255),
    status VARCHAR(16) NOT NULL DEFAULT 'pending',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    decided_at TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_membership_invitations_user ON membership_invitations(user_id, status);
CREATE INDEX IF NOT EXISTS idx_membership_invitations_top ON membership_invitations(top, status);
