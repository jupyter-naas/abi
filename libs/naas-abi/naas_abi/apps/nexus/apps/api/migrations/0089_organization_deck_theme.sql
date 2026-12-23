-- The deck theme of an organization's branding (#2203, epic #2201): what Slides needs
-- beyond the primary, accent and background colours, the font family and the logos.
-- All nullable: null is derived from those fields (``naas_abi/apps/nexus/slides/theme``).
-- palette_accents is a JSON list of six entries, each a #rrggbb colour or null.
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS palette_ink VARCHAR(16);
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS palette_background VARCHAR(16);
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS palette_accents TEXT;
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS heading_font VARCHAR(64);
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS body_font VARCHAR(64);
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS logo_light_url TEXT;
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS logo_dark_url TEXT;
