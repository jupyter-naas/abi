-- The language of the web app (#2138). An account's own choice (Account > Appearance),
-- and an organization's default for the people of its workspaces who chose none
-- (Organization Settings > General). Both nullable: null is no choice, the next
-- default applies (the platform's ``tenant.default_language``, then the browser's
-- language). Codes are the web app's languages (``app/core/languages.py``).
ALTER TABLE users ADD COLUMN IF NOT EXISTS language VARCHAR(16);
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS default_language VARCHAR(16);
