/**
 * What Access › Features, Services and Modules edit: a workspace (its id: "<W> access"), an
 * organization's own offer (`org:<id>`: "<O> offer", the ceiling of every workspace in it, which
 * Organization settings edit), the platform's limit on an organization (`org-limit:<id>`: "<O>
 * access", above "<O> offer", which Platform settings edit), the platform (`platform`: "Platform
 * access", what it offers every organization; Features only), or the offer a new organization
 * copies (`new-organizations`: "Default organization access"; Features, Modules, Datasets and
 * Vectors). ADR 20261208_organization_offer_layer.
 * The same pages and API clients serve them all; the API answers at `/api/workspaces/<id>`,
 * `/api/organizations/<id>`, `/api/platform/organizations/<id>`, `/api/platform` or
 * `/api/platform/default-organization`.
 */
const ORG = 'org:';
const ORG_LIMIT = 'org-limit:';

export const orgTarget = (orgId: string) => `${ORG}${orgId}`;

/** The platform's limit on an organization ("<O> access"), as Platform settings edit it. */
export const orgLimitTarget = (orgId: string) => `${ORG_LIMIT}${orgId}`;

export const isOrgLimitTarget = (target: string) => target.startsWith(ORG_LIMIT);

/** An organization's page, its own offer or the platform's limit on it. */
export const isOrgTarget = (target: string) => target.startsWith(ORG) || isOrgLimitTarget(target);

/** The organization an organization's target names; null for another target. */
export function orgIdOf(target: string): string | null {
  if (isOrgLimitTarget(target)) return target.slice(ORG_LIMIT.length);
  return target.startsWith(ORG) ? target.slice(ORG.length) : null;
}

/** The platform (`platform`: "Platform access", what it offers every organization). */
export const PLATFORM_TARGET = 'platform';

export const isPlatformTarget = (target: string) => target === PLATFORM_TARGET;

/** The offer a new organization copies, once, when it is made ("Default organization access"). */
export const NEW_ORGANIZATIONS_TARGET = 'new-organizations';

export const isNewOrganizationsTarget = (target: string) => target === NEW_ORGANIZATIONS_TARGET;

/** An organization's offer (its own, or the platform's limit on it), or the one new organizations
 *  copy: what workspaces may offer. */
export const isOrgOfferTarget = (target: string) => isOrgTarget(target) || isNewOrganizationsTarget(target);

/** Where a page has no ceiling above it and lists every module and feature: the platform's own
 *  offers (Platform access, an organization's limit, the one new organizations copy). A
 *  workspace's pages, and an organization's own offer, show what the level above allows. */
export const listsEveryItem = (target: string) =>
  isPlatformTarget(target) || isOrgLimitTarget(target) || isNewOrganizationsTarget(target);

export function targetApiPath(target: string): string {
  if (isPlatformTarget(target)) return '/api/platform';
  if (isNewOrganizationsTarget(target)) return '/api/platform/default-organization';
  const orgId = orgIdOf(target);
  if (orgId === null) return `/api/workspaces/${encodeURIComponent(target)}`;
  return isOrgLimitTarget(target)
    ? `/api/platform/organizations/${encodeURIComponent(orgId)}`
    : `/api/organizations/${encodeURIComponent(orgId)}`;
}
