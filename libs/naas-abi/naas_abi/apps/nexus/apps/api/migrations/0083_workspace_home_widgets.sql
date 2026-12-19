-- Home widgets (#2079): one layout per workspace, shared by its members.
--
-- `layout` is the JSON list of the desk's widgets, in order: {id, type, size, config}.
-- Owners and admins of the workspace write it (`UpdateWorkspaceTheme`, as the
-- wallpaper); its members read the widgets of the features they may use.
CREATE TABLE IF NOT EXISTS workspace_home_widgets (
    workspace_id VARCHAR(255) PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    layout TEXT NOT NULL DEFAULT '[]',
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by VARCHAR(255)
);
