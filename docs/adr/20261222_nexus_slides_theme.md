# Nexus Slides: the deck theme from the organization's branding

- **Status:** Accepted
- **Date:** 2026-12-22
- **Issue:** #2203 (epic #2201)

## Context

Slides did not read the branding. The branding held a primary, an accent and a background
colour, one CSS font family and two logos: not enough to theme a deck, and a web font does
not exist in PowerPoint. The deck contract (#2202) names a theme per deck and keeps measured
capacities per theme; the layouts (#2204), the render check (#2205), the agent's write path
(#2206) and the exports (#2208) all need the same theme.

## Decision

- **`theme.json` (version 1) is the single source** of the HTML render's CSS variables and of
  the PPTX's `theme1.xml`: palette (ink, background, accents 1-6, hyperlink, followed
  hyperlink), heading and body fonts, logos for light and dark backgrounds, type scale (title
  28 pt in two lines at most, lead 18, body 16 with a 14 minimum, caption 11, footer 9, floor
  10, line heights in %), adjustable per theme. The model and its outputs are in the shared
  package `naas_abi/apps/nexus/slides/theme/`.
- **Derived on every read, never stored.** The organization's branding gains seven nullable
  columns (migration 0089): `palette_ink`, `palette_background`, `palette_accents` (JSON,
  six colours or null), `heading_font`, `body_font`, `logo_light_url`, `logo_dark_url`. Null
  is derived from the fields of before: background from the background colour, else white;
  accents from the primary and accent colours, then the primary's hue turned; fonts from the
  first office font of the font family, else Arial; the light logo from the wide logo, else
  the square one. An organization with only the old fields gets a valid, readable theme.
- **Workspace override.** A workspace's own primary and accent colours, font family and logo
  replace the organization's as inputs; the organization's deck fields win over what they
  would derive. A workspace primary equal to the platform's default green counts as none
  (every row has one). The workspace's background colour is the shell's, not read. A theme's
  id is the organization's id, or `<organization>.<workspace>` when the overrides change it.
- **Contrast rules, applied to the outputs, not to the palette.** The palette keeps the
  brand's colours; `resolve_roles` decides their use: text 4.5:1, large text and graphics
  3:1, else the ink or the background (text on an accent is whichever of the two contrasts
  more; accent text and links fall back to the ink; an unreadable ink becomes the house dark
  or light ink, else black or white).
- **Office fonts only**, with a metric-compatible stack in HTML (Arial, Liberation Sans,
  Arimo). `theme1.xml` holds them as major and minor fonts; PPTX runs inherit `+mj-lt` /
  `+mn-lt`.
- **Re-measurement is a pull.** `measurement_fingerprint` hashes what capacities depend on
  (fonts, type scale); a measurement records it and `capacities_stale` compares. Colours and
  logos never make capacities stale. No event is emitted.

## Consequences

- One read path for every consumer: `resolve_workspace_theme` server side, `GET
  /api/slides/theme?workspace_id=` for the editor (ETag: `theme_fingerprint`), `GET
  /api/organizations/{id}/slides-theme` for Branding settings, which shows derived values as
  Auto.
- Branding settings gain one section (Presentations): eight swatches, two font menus, two
  logos. The logo upload route takes the kind (`/upload-logo-{square,rectangle,light,dark}`).
- The workspace has no deck fields of its own; adding them is a new migration on `workspaces`.
- Per-organization capacities are keyed by the theme id; where they are stored is #2204 and
  #2205's.
