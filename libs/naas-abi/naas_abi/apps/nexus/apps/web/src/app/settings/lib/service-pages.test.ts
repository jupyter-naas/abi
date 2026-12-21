import { describe, expect, it } from 'vitest';
import { loadServiceView, loadedServiceView, SERVICE_VIEW_NAMES } from '../system/data/services/registry';
import { testTranslator } from '@/i18n/testing';
import { SERVICE_ICONS } from './nav';

const t = testTranslator('en');
import { SERVICE_HOMES, SERVICE_PAGES, serviceForPage, servicePagePath, servicePagesIn } from './service-pages';

// What GET /api/sysadmin/resources lists (services/sysadmin/factory.py build_resource_admin).
const API_SERVICES = [
  'activity_log',
  'bus',
  'cache',
  'coding_environment',
  'dataset',
  'discovery',
  'document',
  'email',
  'event',
  'keyvalue',
  'model_registry',
  'object_storage',
  'secret',
  'source_control',
  'triple_store',
  'vector_store',
];

describe('service pages', () => {
  it('give every service of the API one page: a browser of its own, or its home page', () => {
    expect([...SERVICE_PAGES.map((page) => page.service), ...Object.keys(SERVICE_HOMES)].sort()).toEqual(API_SERVICES);
    expect(new Set(SERVICE_PAGES.map((page) => servicePagePath(page.service))).size).toBe(SERVICE_PAGES.length);
  });

  // Imports all sixteen views: slower than the rest when the whole suite runs.
  it('name and draw each page as its service view does', { timeout: 30_000 }, async () => {
    expect([...SERVICE_VIEW_NAMES].sort()).toEqual(API_SERVICES);
    // Not loaded until asked for (#1609); then its own view, under its own name.
    const views = await Promise.all(SERVICE_PAGES.map((page) => loadServiceView(page.service)));
    for (const [index, page] of SERVICE_PAGES.entries()) {
      const view = views[index];
      expect(view.name).toBe(page.service);
      expect(loadedServiceView(page.service)).toBe(view);
      const label = typeof view.label === 'string' ? view.label : t(view.label.key as never);
      expect([page.service, t(`settings.platform.nav.items.${page.labelKey}`)]).toEqual([page.service, label]);
      expect(SERVICE_ICONS[page.service]).toBe(view.icon);
    }
  });

  it('put each service under the question it answers', () => {
    expect(servicePagesIn('system').map((page) => page.service)).toEqual(['discovery', 'bus']);
    // The Activity group's pages are its own: the event log's and the activity log's (#1871, #1873).
    expect(servicePagesIn('activity')).toEqual([]);
    expect(servicePagePath('event')).toBe('/settings/activity?view=types');
    expect(servicePagePath('activity_log')).toBe('/settings/activity/requests');
    expect(servicePagesIn('resources').map((page) => page.service)).toEqual([
      'model_registry',
      'secret',
      'email',
      'source_control',
      'coding_environment',
    ]);
    expect(servicePagesIn('data').map((page) => page.service)).toEqual([
      'triple_store',
      'vector_store',
      'document',
      'dataset',
      'object_storage',
      'keyvalue',
      'cache',
    ]);
  });

  it('find the service of a page, and only in its own section', () => {
    expect(servicePagePath('triple_store')).toBe('/settings/data/knowledge-graph');
    expect(serviceForPage('data', 'knowledge-graph')).toBe('triple_store');
    expect(serviceForPage('resources', 'models')).toBe('model_registry');
    expect(serviceForPage('resources', 'knowledge-graph')).toBeNull();
    expect(serviceForPage('resources', 'nope')).toBeNull();
  });

  it('open a service without a page of its own under Data, by its API name', () => {
    expect(servicePagePath('new_store')).toBe('/settings/data/new_store');
    expect(serviceForPage('data', 'new_store')).toBe('new_store');
    expect(serviceForPage('data', 'a%2Fb')).toBe('a/b');
    // A known service has its page: its API name is no alias of it.
    expect(serviceForPage('data', 'model_registry')).toBeNull();
    expect(serviceForPage('data', 'models')).toBeNull();
    expect(serviceForPage('data', '')).toBeNull();
  });

  it("open the event log on the Activity page's Types, never in the generic browser (#1871)", () => {
    expect(servicePagePath('event')).toBe('/settings/activity?view=types');
    expect(serviceForPage('data', 'event')).toBeNull();
    expect(serviceForPage('activity', 'event-store')).toBeNull();
  });
});
