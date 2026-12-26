-- The features a new workspace of the organization starts with (#1936), chosen in Organization
-- Settings › Workspaces: a JSON list of feature keys. Null: nobody chose, so the
-- configuration decides (organizations[].new_workspace_features, else
-- feature_flags.new_workspace_features), and without it every feature.
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS new_workspace_features TEXT;
