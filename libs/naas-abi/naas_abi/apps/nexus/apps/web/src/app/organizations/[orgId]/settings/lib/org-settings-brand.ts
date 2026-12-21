import { brandFromKept } from '@/lib/brand-color-cache';
import { peekOrganization } from '@/lib/organization-resource';

export type OrgSettingsBrand = { primary: string | null; accent: string | null };

type ColorFields = {
  primary_color?: string | null;
  primaryColor?: string | null;
  accent_color?: string | null;
  accentColor?: string | null;
};

/** Colours of an organization payload, or of a listed one. */
export function colorsOfOrganization(data: ColorFields | null | undefined): OrgSettingsBrand | null {
  if (!data) return null;
  return {
    primary: data.primary_color ?? data.primaryColor ?? null,
    accent: data.accent_color ?? data.accentColor ?? null,
  };
}

/**
 * The colours Organization settings can paint before its own read answers: the
 * organization already held, the list, then the colours this page last kept.
 * `undefined`: none of those know yet, so the shell must not fall back to Nexus green.
 */
export function knownOrganizationBrand(
  orgId: string,
  listed?: { id: string; primaryColor?: string | null; accentColor?: string | null } | null
): OrgSettingsBrand | undefined {
  const peeked = peekOrganization(orgId);
  if (peeked) return colorsOfOrganization(peeked) ?? undefined;
  // A missing colour on the list is not "this organization has none": the read may still bring one.
  if (listed && listed.id === orgId && listed.primaryColor) {
    return { primary: listed.primaryColor, accent: listed.accentColor ?? listed.primaryColor };
  }
  return brandFromKept(`/organizations/${orgId}/settings`) ?? undefined;
}
