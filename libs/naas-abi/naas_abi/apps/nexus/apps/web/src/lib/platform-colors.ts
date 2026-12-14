/**
 * The platform's colors (`GET /api/tenant`: a platform admin's, set in Platform Settings ›
 * General, else the configuration's `tenant:`), and where they give way. They color the
 * platform's own screens; an organization's branding takes over inside it, a workspace's
 * inside the workspace.
 */

import type { SettingsBrand } from '@/components/settings/settings-shell';

/** The built-in colors, for a platform that answers none. */
export const BUILT_IN_PRIMARY = '#34D399';
export const BUILT_IN_ACCENT = '#1FA574';

type TenantColors = { primary_color?: string | null; accent_color?: string | null };

/**
 * Platform Settings' brand: the platform's colors once the tenant is read (`loaded`). Null
 * before, so the shell keeps the stylesheet's colors rather than flash the built-in ones.
 */
export function platformBrand(tenant: TenantColors, loaded: boolean): SettingsBrand | null {
  const primary = tenant.primary_color?.trim();
  if (!loaded || !primary) return null;
  return { primary, accent: tenant.accent_color?.trim() || null };
}

/**
 * A screen inside a workspace that draws its own button (Feature not available): the
 * workspace's colors, else the platform's, else the built-in ones.
 */
export function workspaceOrPlatformColors(
  theme: { primaryColor?: string | null; accentColor?: string | null } | undefined,
  tenant: TenantColors
): { primary: string; accent: string } {
  const workspacePrimary = theme?.primaryColor?.trim();
  if (workspacePrimary) {
    return { primary: workspacePrimary, accent: theme?.accentColor?.trim() || workspacePrimary };
  }
  return {
    primary: tenant.primary_color?.trim() || BUILT_IN_PRIMARY,
    accent: tenant.accent_color?.trim() || BUILT_IN_ACCENT,
  };
}
