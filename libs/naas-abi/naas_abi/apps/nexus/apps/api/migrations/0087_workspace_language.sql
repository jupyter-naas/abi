-- The language of a workspace (#2186, changes D4 of #2138): Not set (null), English or
-- French. It applies to the people of the workspace who chose none; when it is not set, the
-- organization's language applies (organizations.default_language, read as ``en`` when null:
-- an organization always has one). Codes are the web app's languages
-- (``app/core/languages.py``). Nullable: null is Not set.
ALTER TABLE workspaces ADD COLUMN IF NOT EXISTS language VARCHAR(16);
