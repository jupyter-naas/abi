import { authFetch } from '@/stores/auth';

/**
 * A deck's theme (`theme.json` v1, #2203), derived by the API from the organization's branding
 * (`naas_abi/apps/nexus/slides/theme`): what Branding settings show for the fields left unset.
 */
export interface SlidesTheme {
  version: 1;
  id: string;
  name: string;
  palette: {
    ink: string;
    background: string;
    accents: string[];
    hyperlink: string;
    followed_hyperlink: string;
  };
  fonts: { heading: string; body: string };
  logos: { light: string | null; dark: string | null };
}

/** The office fonts a deck may use (`slides/theme/fonts.py`, OFFICE_FONTS): PowerPoint has them. */
export const OFFICE_FONTS = [
  'Arial',
  'Aptos',
  'Calibri',
  'Segoe UI',
  'Tahoma',
  'Trebuchet MS',
  'Verdana',
  'Cambria',
  'Georgia',
  'Garamond',
  'Times New Roman',
  'Courier New',
] as const;

export const ACCENT_COUNT = 6;

/** The six accents as the form edits them: '' for derived. */
export function accentsDraft(accents: (string | null)[] | null | undefined): string[] {
  return Array.from({ length: ACCENT_COUNT }, (_, i) => accents?.[i] ?? '');
}

/** The accents as the API stores them: null for derived, null for the list when all are. */
export function accentsPayload(draft: string[]): (string | null)[] | null {
  const accents = draft.map((value) => value.trim() || null);
  return accents.some(Boolean) ? accents : null;
}

/** The organization's derived theme; null when it cannot be read. */
export async function fetchOrganizationSlidesTheme(orgId: string): Promise<SlidesTheme | null> {
  try {
    const response = await authFetch(`/api/organizations/${orgId}/slides-theme`);
    if (!response.ok) return null;
    const theme = (await response.json()) as Partial<SlidesTheme>;
    return theme.version === 1 && theme.palette && theme.fonts && theme.logos ? (theme as SlidesTheme) : null;
  } catch {
    return null;
  }
}
