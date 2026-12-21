/**
 * The data browsers of the kernel services, one Platform Settings page each, in the
 * group of the question it answers: is it running (System), what happened (Activity),
 * what is connected (Resources), what is stored (Data). No React here:
 * src/middleware.ts imports it through the redirects.
 */
import type { CatalogMessages } from '@/i18n/messages';
import { safeDecode } from './page-helpers';

export type ServicePageSection = 'system' | 'activity' | 'resources' | 'data';

export interface ServicePage {
  /** The service's name in the data API. */
  service: string;
  section: ServicePageSection;
  /** The last segment of the page's path. */
  slug: string;
  /** Its sidebar name, a key of `settings.platform.nav.items`: the service view's name. */
  labelKey: keyof CatalogMessages['settings']['platform']['nav']['items'];
}

export const SECTION_PATHS: Record<ServicePageSection, string> = {
  system: '/settings/system',
  activity: '/settings/activity',
  resources: '/settings/resources',
  data: '/settings/data',
};

export const SERVICE_PAGES: readonly ServicePage[] = [
  { service: 'discovery', section: 'system', slug: 'discovery', labelKey: 'discovery' },
  { service: 'bus', section: 'system', slug: 'bus', labelKey: 'bus' },
  { service: 'model_registry', section: 'resources', slug: 'models', labelKey: 'models' },
  { service: 'secret', section: 'resources', slug: 'secrets', labelKey: 'secrets' },
  { service: 'email', section: 'resources', slug: 'email', labelKey: 'email' },
  { service: 'source_control', section: 'resources', slug: 'source-control', labelKey: 'sourceControl' },
  {
    service: 'coding_environment',
    section: 'resources',
    slug: 'coding-environments',
    labelKey: 'codingEnvironments',
  },
  { service: 'triple_store', section: 'data', slug: 'knowledge-graph', labelKey: 'knowledgeGraph' },
  { service: 'vector_store', section: 'data', slug: 'vector-store', labelKey: 'vectorStore' },
  { service: 'document', section: 'data', slug: 'documents', labelKey: 'documents' },
  { service: 'dataset', section: 'data', slug: 'datasets', labelKey: 'datasets' },
  { service: 'object_storage', section: 'data', slug: 'object-storage', labelKey: 'objectStorage' },
  { service: 'keyvalue', section: 'data', slug: 'key-value', labelKey: 'keyValue' },
  { service: 'cache', section: 'data', slug: 'cache', labelKey: 'cache' },
];

/**
 * Services read by a page of their own rather than the generic browser: the event log is the
 * Activity page's (#1871), its Types listing what the Event store browsed; the activity log is
 * the Requests page's (#1873), what the Activity log page browsed. They never open under Data
 * by name.
 */
export const SERVICE_HOMES: Readonly<Record<string, string>> = {
  event: `${SECTION_PATHS.activity}?view=types`,
  activity_log: `${SECTION_PATHS.activity}/requests`,
};

export function servicePagesIn(section: ServicePageSection): ServicePage[] {
  return SERVICE_PAGES.filter((page) => page.section === section);
}

/**
 * A service's page. A service without a page of its own (one this list does not
 * know yet) opens under Data by its API name, so its data stays reachable.
 */
export function servicePagePath(service: string): string {
  if (Object.hasOwn(SERVICE_HOMES, service)) return SERVICE_HOMES[service];
  const page = SERVICE_PAGES.find((p) => p.service === service);
  return page
    ? `${SECTION_PATHS[page.section]}/${page.slug}`
    : `${SECTION_PATHS.data}/${encodeURIComponent(service)}`;
}

/**
 * The service a section's page browses, or null when there is none. Under Data, a
 * slug that is not a page's is taken as a service's API name (see servicePagePath).
 */
export function serviceForPage(section: ServicePageSection, slug: string): string | null {
  const name = safeDecode(slug);
  const page = SERVICE_PAGES.find((p) => p.section === section && p.slug === name);
  if (page) return page.service;
  const known =
    Object.hasOwn(SERVICE_HOMES, name) || SERVICE_PAGES.some((p) => p.slug === name || p.service === name);
  return section === 'data' && name && !known ? name : null;
}
