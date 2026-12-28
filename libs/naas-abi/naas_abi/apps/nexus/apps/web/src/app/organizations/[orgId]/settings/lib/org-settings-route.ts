import { orgSettingsNav, type OrgSettingsSlug } from './nav';

export interface OrgSettingsRoute {
  /** On an organization settings route at all. */
  isOrgSettingsRoute: boolean;
  /** Organization id from the URL, if any. */
  orgId: string | null;
  /** A settings section is open (general, branding, etc.). */
  isDetail: boolean;
  /** Section slug from the URL, or null for the settings index. */
  section: string | null;
  /** The open section, when it is one of Organization settings' (`OrgSettingsSlug`). */
  knownSection: OrgSettingsSlug | null;
}

const SLUGS: ReadonlySet<string> = new Set(orgSettingsNav.map((item) => item.slug));

const ORG_SETTINGS_SEGMENT =
  /^\/organizations\/([^/?#]+)\/settings(?:\/([^/?#]+))?(?:[/?#]|$)/;

export function parseOrgSettingsRoute(
  pathname: string | null | undefined
): OrgSettingsRoute {
  if (!pathname) {
    return {
      isOrgSettingsRoute: false,
      orgId: null,
      isDetail: false,
      section: null,
      knownSection: null,
    };
  }

  const match = ORG_SETTINGS_SEGMENT.exec(pathname);
  if (!match) {
    return {
      isOrgSettingsRoute: false,
      orgId: null,
      isDetail: false,
      section: null,
      knownSection: null,
    };
  }

  const orgId = match[1] ?? null;
  const section = match[2] ?? null;
  return {
    isOrgSettingsRoute: true,
    orgId,
    isDetail: section !== null,
    section,
    knownSection: section && SLUGS.has(section) ? (section as OrgSettingsSlug) : null,
  };
}
