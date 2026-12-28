-- A workspace linked to a GitHub repository (#2210, epic #2201): the repository
-- (owner/name) and the folder of it where the workspace's module is published by pull
-- request (``services/github_link``). Both null: not linked. The token is a workspace
-- secret (``secrets``, key GITHUB_PUBLISH_TOKEN), never a column.
ALTER TABLE workspaces ADD COLUMN IF NOT EXISTS github_repo VARCHAR(200);
ALTER TABLE workspaces ADD COLUMN IF NOT EXISTS github_folder TEXT;
