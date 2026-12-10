/**
 * What Access › Features, Services and Modules edit: a workspace (its id: "<W> access"), an
 * organization (`org:<id>`: "<O> access", the ceiling of every workspace in it), or the platform
 * (`platform`: "Platform access", what it offers every organization; Features only), or the offer a
 * new organization copies (`new-organizations`: "Default organization access"; Features, Modules,
 * Datasets and Vectors).
 * The same pages and API clients serve them all; the API answers at `/api/workspaces/<id>`,
 * `/api/organizations/<id>`, `/api/platform` or `/api/platform/default-organization`.
 */
const ORG = 'org:';

export const orgTarget = (orgId: string) => `${ORG}${orgId}`;

export const isOrgTarget = (target: string) => target.startsWith(ORG);

/** The platform (`platform`: "Platform access", what it offers every organization). */
export const PLATFORM_TARGET = 'platform';

export const isPlatformTarget = (target: string) => target === PLATFORM_TARGET;

/** The offer a new organization copies, once, when it is made ("Default organization access"). */
export const NEW_ORGANIZATIONS_TARGET = 'new-organizations';

export const isNewOrganizationsTarget = (target: string) => target === NEW_ORGANIZATIONS_TARGET;

/** An organization's offer, or the one new organizations copy: what workspaces may offer, every
 *  module and feature listed (a workspace's pages show its organization's alone). */
export const isOrgOfferTarget = (target: string) => isOrgTarget(target) || isNewOrganizationsTarget(target);

export function targetApiPath(target: string): string {
  if (isPlatformTarget(target)) return '/api/platform';
  if (isNewOrganizationsTarget(target)) return '/api/platform/default-organization';
  return isOrgTarget(target)
    ? `/api/organizations/${encodeURIComponent(target.slice(ORG.length))}`
    : `/api/workspaces/${encodeURIComponent(target)}`;
}
