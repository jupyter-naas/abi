/**
 * Platform Settings › General › Colors: the platform's primary and accent colors, which a
 * platform admin sets over the configuration's (`PUT /api/tenant/colors`) or resets to them
 * (`DELETE`). Kept apart from `general-model.ts`, which the middleware reads.
 */

import { ACCENT_PRESET_COLORS, PRESET_COLORS } from '@/stores/workspace';
import { readableAccentChoices } from '@/lib/accent-contrast';
import type { ColorChoice } from '@/components/settings/color-choices';
import type { SiteIdentity } from './general-model';

/** Who may change the platform's colors (`PUT|DELETE /api/tenant/colors`). */
export const UPDATE_PLATFORM_COLORS = 'nexus:UpdatePlatformColors';

/** Where the unsaved colors are kept (`usePageDraft`). */
export const PLATFORM_GENERAL_DRAFT = { scope: 'platform', page: 'general' };

/** The platform's colors as the page edits them (a page draft). */
export type PlatformColorsDraft = { primary_color: string; accent_color: string; customized: boolean };

/** What the platform shows now: its colors, and whether they are its own. */
export function platformColors(site: SiteIdentity): PlatformColorsDraft {
  return {
    primary_color: site.primary_color,
    accent_color: site.accent_color,
    customized: site.colors_customized === true,
  };
}

/** The configuration's colors, which a reset brings back (the effective ones stand in). */
export function configuredColors(site: SiteIdentity): PlatformColorsDraft {
  return {
    primary_color: site.configured_primary_color?.trim() || site.primary_color,
    accent_color: site.configured_accent_color?.trim() || site.accent_color,
    customized: false,
  };
}

/** The colors offered: the configuration's first, then the presets they are not among. */
export function platformColorChoices(site: SiteIdentity): ColorChoice[] {
  const configured = configuredColors(site);
  const own = [
    { name: 'Configured primary', value: configured.primary_color },
    { name: 'Configured accent', value: configured.accent_color },
  ].filter((c, i, all) => c.value && all.findIndex((o) => o.value.toLowerCase() === c.value.toLowerCase()) === i);
  return [
    ...own,
    ...PRESET_COLORS.filter((p) => !own.some((o) => o.value.toLowerCase() === p.value.toLowerCase())),
  ];
}

/**
 * The accents offered: the configuration's colors that read on white, then the accent
 * presets (the API refuses a new accent that does not read on white).
 */
export function platformAccentChoices(site: SiteIdentity): ColorChoice[] {
  const configured = configuredColors(site);
  const all = [
    { name: 'Configured accent', value: configured.accent_color },
    { name: 'Configured primary', value: configured.primary_color },
    ...ACCENT_PRESET_COLORS,
  ].filter((c, i, list) => c.value && list.findIndex((o) => o.value.toLowerCase() === c.value.toLowerCase()) === i);
  return readableAccentChoices(all);
}

/** How the page saves: both colors (`PUT`), or back to the configuration's (`DELETE`). */
export function platformColorsRequest(
  values: PlatformColorsDraft
):
  | { method: 'PUT'; body: { primary_color: string; accent_color: string } }
  | { method: 'DELETE' } {
  if (!values.customized) return { method: 'DELETE' };
  return { method: 'PUT', body: { primary_color: values.primary_color, accent_color: values.accent_color } };
}
