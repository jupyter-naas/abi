/**
 * What Access › Features, Services and Modules edit: a workspace (its id: "<W> access"), an
 * organization (`org:<id>`: "<O> access", the ceiling of every workspace in it, which
 * Organization settings and Platform settings both edit: its owners and admins narrow it, the
 * platform admin also widens it), the platform (`platform`: "Platform access", what it offers
 * every organization; Features only), or the offer a new organization copies
 * (`new-organizations`: "Default organization access"; Features, Modules, Datasets and Vectors).
 * ADR 20261211_single_organization_access.
 * The same pages and API clients serve them all; the API answers at `/api/workspaces/<id>`,
 * `/api/organizations/<id>`, `/api/platform` or `/api/platform/default-organization`.
 */
const ORG = 'org:';

export const orgTarget = (orgId: string) => `${ORG}${orgId}`;

/** An organization's page: "<O> access". */
export const isOrgTarget = (target: string) => target.startsWith(ORG);

/** The organization an organization's target names; null for another target. */
export function orgIdOf(target: string): string | null {
  return isOrgTarget(target) ? target.slice(ORG.length) : null;
}

/** The platform (`platform`: "Platform access", what it offers every organization). */
export const PLATFORM_TARGET = 'platform';

export const isPlatformTarget = (target: string) => target === PLATFORM_TARGET;

/** The offer a new organization copies, once, when it is made ("Default organization access"). */
export const NEW_ORGANIZATIONS_TARGET = 'new-organizations';

export const isNewOrganizationsTarget = (target: string) => target === NEW_ORGANIZATIONS_TARGET;

/** An organization's access, or the one new organizations copy: what workspaces may offer. */
export const isOrgOfferTarget = (target: string) => isOrgTarget(target) || isNewOrganizationsTarget(target);

/** Where a page has no ceiling and lists every module and feature: the platform's own offers
 *  (Platform access, the one new organizations copy). Everywhere else the API's `ceiling` says
 *  what is listed: for a workspace, what its organization's access allows; for an
 *  organization's access, nothing for the platform admin (who widens it: every item listed), the
 *  policy itself for its owners and admins (who only narrow it: no module of the platform beyond
 *  it shows, its names may be the deployment's own). */
export const listsEveryItem = (target: string) => isPlatformTarget(target) || isNewOrganizationsTarget(target);

export function targetApiPath(target: string): string {
  if (isPlatformTarget(target)) return '/api/platform';
  if (isNewOrganizationsTarget(target)) return '/api/platform/default-organization';
  const orgId = orgIdOf(target);
  if (orgId === null) return `/api/workspaces/${encodeURIComponent(target)}`;
  return `/api/organizations/${encodeURIComponent(orgId)}`;
}
