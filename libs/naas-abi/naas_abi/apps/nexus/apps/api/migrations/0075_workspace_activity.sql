-- Workspace activity (#1727, docs/adr/20261202_workspace_activity.md).
--
-- One row per change a service made in a workspace: a graph, an ontology, a dataset, a
-- deck, a document, a sheet, a task, a file, an app or an orchestration. The workspace's
-- members read it, each only the rows of what they may read. Not the audit log: no
-- address or agent, no failures, and its own retention.
CREATE TABLE IF NOT EXISTS workspace_activity (
    id VARCHAR(48) PRIMARY KEY,
    workspace_id VARCHAR(255) NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    actor_id VARCHAR(255),
    action VARCHAR(32) NOT NULL,
    resource_type VARCHAR(32) NOT NULL,
    resource_id VARCHAR(1024) NOT NULL,
    summary VARCHAR(500) NOT NULL DEFAULT '',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_workspace_activity_ws_at ON workspace_activity (workspace_id, created_at);
CREATE INDEX IF NOT EXISTS idx_workspace_activity_resource ON workspace_activity (workspace_id, resource_type, resource_id, created_at);
