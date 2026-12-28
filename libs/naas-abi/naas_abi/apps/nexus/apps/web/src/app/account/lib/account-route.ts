import { ACCOUNT_SECTIONS, type AccountSection } from './nav';

export const ACCOUNT_INDEX = '/account';

export interface AccountRoute {
  /** On an account route at all. */
  isAccountRoute: boolean;
  /** A settings section is open (profile, appearance, etc.). */
  isDetail: boolean;
  /** Section slug from the URL, or null for the index. */
  section: string | null;
  /** The active section, if any: its name is `shell.accountNav.<sectionId>`. */
  sectionId: AccountSection | null;
}

const sectionBySlug: Record<string, AccountSection> = Object.fromEntries(
  ACCOUNT_SECTIONS.map((item) => [item.href.replace(`${ACCOUNT_INDEX}/`, ''), item.id]),
);

const ACCOUNT_SEGMENT = /^\/account(?:\/([^/?#]+))?(?:[/?#]|$)/;

export function parseAccountRoute(pathname: string | null | undefined): AccountRoute {
  if (!pathname) {
    return { isAccountRoute: false, isDetail: false, section: null, sectionId: null };
  }

  const match = ACCOUNT_SEGMENT.exec(pathname);
  if (!match) {
    return { isAccountRoute: false, isDetail: false, section: null, sectionId: null };
  }

  const section = match[1] ?? null;
  return {
    isAccountRoute: true,
    isDetail: section !== null,
    section,
    sectionId: section ? sectionBySlug[section] ?? null : null,
  };
}
