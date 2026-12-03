-- Workspace activity: what each change's resource is called (#1727).
--
-- A task is recorded by its uuid, a deck by its slug: the Activity panel shows the
-- title its writer gave instead. Rows recorded before this column read as '' and the
-- panel falls back to a name made from the id.
ALTER TABLE workspace_activity ADD COLUMN IF NOT EXISTS resource_label VARCHAR(255) NOT NULL DEFAULT '';
