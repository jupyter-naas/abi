-- Announcements (#2366): a message an administrator shows in a banner at the top of Nexus, to
-- the platform (no organization and no workspace), an organization or a workspace.
--
-- `kind`: info, warning or critical. `state`: draft, published or withdrawn; "scheduled" and
-- "ended" follow from the dates. `revision` rises when what people read changes after its
-- publication. `announcement_closings`: the last revision each person closed, so a banner
-- stays closed on their every device until it reads differently.
--
-- Datetimes are naive UTC. Runs at every start: IF NOT EXISTS, on PostgreSQL and on SQLite.
CREATE TABLE IF NOT EXISTS announcements (
    id VARCHAR(64) PRIMARY KEY,
    organization_id VARCHAR(255) REFERENCES organizations(id) ON DELETE CASCADE,
    workspace_id VARCHAR(255) REFERENCES workspaces(id) ON DELETE CASCADE,
    kind VARCHAR(16) NOT NULL,
    title VARCHAR(255) NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    starts_at TIMESTAMP,
    ends_at TIMESTAMP NOT NULL,
    state VARCHAR(16) NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    published_at TIMESTAMP,
    created_by VARCHAR(255),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_announcements_state_ends ON announcements (state, ends_at);

CREATE TABLE IF NOT EXISTS announcement_closings (
    announcement_id VARCHAR(64) NOT NULL REFERENCES announcements(id) ON DELETE CASCADE,
    user_id VARCHAR(255) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    PRIMARY KEY (announcement_id, user_id)
);
