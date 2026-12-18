# The platform's colors, set in Platform Settings over the configuration

- **Status:** Accepted
- **Date:** 2026-12-10
- **Relates to:** #1972 (Platform Settings › General: edit the platform's primary and accent colors).

## Context

The platform's identity (`tenant:` in the configuration, `GET /api/tenant`, `services/tenant`) was
read-only: changing its colors took a configuration change and a restart. Organizations and
workspaces already keep their own colors in their rows (`organizations`, `workspaces`), edited by
their admins. Nexus had no place for a setting of the platform itself: the engine's key-value
store is a cache (in memory on a local run), and its document store holds modules' documents
behind the platform's admin root, not Nexus's own settings.

## Decision

1. **A table of platform settings.** Migration `0082_platform_settings.sql` adds
   `platform_settings` (key, JSON value, `updated_by`, `updated_at`), one document per key, as
   `maps_settings` holds a workspace's. The colors are its `colors` row. It is the place for the
   next platform setting a platform admin edits; the configuration stays the default.
2. **Stored over configured, per color.** `TenantService` (port `PlatformColorsStorePort`,
   adapter `PostgresPlatformColorsStore`) answers the effective colors: the stored one, else
   `tenant.primary_color` / `tenant.accent_color`. `GET /api/tenant` stays public and adds
   `configured_primary_color`, `configured_accent_color` and `colors_customized`. A reset deletes
   the row. Colors are `#rrggbb` only (what the web app's brand variables read); anything else is
   a 422.
3. **An action of its own.** `PUT` and `DELETE /api/tenant/colors` declare
   `nexus:UpdatePlatformColors` on the platform-level singleton `platform_branding` (catalog 25).
   No role holds it: the platform admin does, or whoever a policy grants it. An organization's
   admin changes the organization's colors (`UpdateOrganization`), never the platform's.
4. **The platform's screens only.** Platform Settings takes the platform's colors (its shell's
   brand); the sign-in page and the page with no workspace already read the tenant's. Inside an
   organization (Organization Settings, its sign-in page `/org/<slug>`) its branding wins; inside a
   workspace (the shell, Workspace Settings, the feature-not-available page) the workspace's.

## Consequences

- A deployment's configured colors still apply until a platform admin saves others, and again
  after a reset. A configuration change no longer shows while stored colors take over: Platform
  Settings › General says which apply.
- Platform Settings no longer uses the stylesheet's default green but the platform's colors (the
  configuration's `#34D399` by default) once `GET /api/tenant` answered. Account settings keep the
  stylesheet's defaults.
- Each `GET /api/tenant` reads one row by key: every API worker answers the same colors at once.
