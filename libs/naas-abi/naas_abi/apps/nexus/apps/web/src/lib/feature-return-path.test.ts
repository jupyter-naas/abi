import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import {
  featureEntryPath,
  featureReturnPath,
  forgetFeaturePaths,
  rememberFeaturePath,
  rememberFeatureRoute,
} from './feature-return-path';

const WS_A = 'ws-a';
const WS_B = 'ws-b';

function memoryStorage(): Storage {
  const values = new Map<string, string>();
  return {
    get length() {
      return values.size;
    },
    key: (index: number) => [...values.keys()][index] ?? null,
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => void values.set(key, String(value)),
    removeItem: (key: string) => void values.delete(key),
    clear: () => values.clear(),
  };
}

let storage: Storage;

beforeEach(() => {
  storage = memoryStorage();
  Object.defineProperty(globalThis, 'window', { configurable: true, value: { sessionStorage: storage } });
});

afterEach(() => {
  Reflect.deleteProperty(globalThis, 'window');
});

describe('rememberFeaturePath / featureReturnPath', () => {
  it('keeps the route with its query', () => {
    const route = `/workspace/${WS_A}/datasets/sales?view=table&sort=name`;
    rememberFeaturePath(WS_A, 'datasets', route);
    expect(featureReturnPath(WS_A, 'datasets', `/workspace/${WS_A}/datasets`)).toBe(route);
  });

  it('keeps nothing for a route of another feature', () => {
    rememberFeaturePath(WS_A, 'datasets', `/workspace/${WS_A}/files?view=all`);
    expect(featureReturnPath(WS_A, 'datasets', 'fallback')).toBe('fallback');
  });

  it('keeps nothing for a route of another workspace', () => {
    rememberFeaturePath(WS_A, 'files', `/workspace/${WS_B}/files?view=all`);
    expect(featureReturnPath(WS_A, 'files', 'fallback')).toBe('fallback');
    expect(featureReturnPath(WS_B, 'files', 'fallback')).toBe('fallback');
  });

  it('keys each feature by workspace: a switch does not carry routes across', () => {
    rememberFeatureRoute(`/workspace/${WS_A}/ontology?browser=files&view=network`);
    expect(featureReturnPath(WS_B, 'ontology', `/workspace/${WS_B}/ontology`)).toBe(`/workspace/${WS_B}/ontology`);
    rememberFeatureRoute(`/workspace/${WS_B}/ontology?browser=dictionary&view=classes`);
    expect(featureReturnPath(WS_A, 'ontology', '')).toBe(`/workspace/${WS_A}/ontology?browser=files&view=network`);
    expect(featureReturnPath(WS_B, 'ontology', '')).toBe(`/workspace/${WS_B}/ontology?browser=dictionary&view=classes`);
  });

  it('does not remember Settings, Home or pages outside a feature', () => {
    rememberFeatureRoute(`/workspace/${WS_A}/settings/members`);
    rememberFeatureRoute(`/workspace/${WS_A}/settings/agents/abi`);
    rememberFeatureRoute(`/workspace/${WS_A}/home`);
    rememberFeatureRoute(`/workspace/${WS_A}/not-available?from=x`);
    rememberFeatureRoute('/account/profile');
    expect(storage.length).toBe(0);
  });

  it('ignores a stored value that is not a route of that feature', () => {
    rememberFeatureRoute(`/workspace/${WS_A}/files?view=all`);
    const key = storage.key(0) as string;
    storage.setItem(key, 'https://example.org/elsewhere');
    expect(featureReturnPath(WS_A, 'files', 'fallback')).toBe('fallback');
  });

  it('falls back when the remembered route may no longer be opened', () => {
    const project = `/workspace/${WS_A}/apps/p/demo`;
    rememberFeatureRoute(project);
    expect(featureReturnPath(WS_A, 'apps', `/workspace/${WS_A}/apps`, () => false)).toBe(`/workspace/${WS_A}/apps`);
    expect(featureReturnPath(WS_A, 'apps', `/workspace/${WS_A}/apps`, () => true)).toBe(project);
  });

  it('survives blocked storage', () => {
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        get sessionStorage(): Storage {
          throw new Error('Storage disabled');
        },
      },
    });
    expect(() => rememberFeatureRoute(`/workspace/${WS_A}/files`)).not.toThrow();
    expect(featureReturnPath(WS_A, 'files', 'fallback')).toBe('fallback');
    expect(() => forgetFeaturePaths()).not.toThrow();
  });
});

describe('forgetFeaturePaths', () => {
  it('clears every feature of every workspace, and the old Ontology and Apps keys', () => {
    rememberFeatureRoute(`/workspace/${WS_A}/files?view=all`);
    rememberFeatureRoute(`/workspace/${WS_B}/datasets/sales`);
    storage.setItem(`ontology-route:${WS_A}`, 'browser=files');
    storage.setItem(`nexus.apps.last_open.${WS_A}`, 'demo');
    storage.setItem('nexus-settings-return-path:settings', '/account/profile');
    forgetFeaturePaths();
    expect(featureReturnPath(WS_A, 'files', 'fallback')).toBe('fallback');
    expect(featureReturnPath(WS_B, 'datasets', 'fallback')).toBe('fallback');
    expect(storage.getItem(`ontology-route:${WS_A}`)).toBeNull();
    expect(storage.getItem(`nexus.apps.last_open.${WS_A}`)).toBeNull();
    // Settings paths are the Settings helper's to clear.
    expect(storage.getItem('nexus-settings-return-path:settings')).toBe('/account/profile');
  });
});

describe('featureEntryPath (the rail and the other entry points)', () => {
  // The epic's default pages: nothing remembered, a feature opens its top.
  const DEFAULTS = [
    '/home', '/search', '/apps', '/files', '/chat', '/maps', '/ontology', '/graph/explorer', '/datasets',
    '/slides', '/documents', '/sheets', '/tasks', '/orchestrations', '/code/repos', '/marketplace',
  ];

  it.each(DEFAULTS)('opens %s when nothing is remembered (a new tab)', (page) => {
    const top = `/workspace/${WS_A}${page}`;
    expect(featureEntryPath(top)).toBe(top);
  });

  it('opens the page left on, after another feature was opened', () => {
    const datasets = `/workspace/${WS_A}/datasets/sales?view=table`;
    rememberFeatureRoute(datasets);
    rememberFeatureRoute(`/workspace/${WS_A}/files?drive=all&view=all&source=workspace-files&path=finance`);
    expect(featureEntryPath(`/workspace/${WS_A}/datasets`)).toBe(datasets);
  });

  it('Files reopens its last view and folder, not All Views', () => {
    const files = `/workspace/${WS_A}/files?drive=all&view=all&source=workspace-files&path=finance`;
    rememberFeatureRoute(files);
    rememberFeatureRoute(`/workspace/${WS_A}/datasets`);
    expect(featureEntryPath(`/workspace/${WS_A}/files`)).toBe(files);
  });

  it('Ontology reopens its last selection', () => {
    const ontology = `/workspace/${WS_A}/ontology?browser=dictionary&view=annotations&term=https%3A%2F%2Fexample.org%2Flabel&termType=annotation`;
    rememberFeatureRoute(ontology);
    rememberFeatureRoute(`/workspace/${WS_A}/datasets`);
    expect(featureEntryPath(`/workspace/${WS_A}/ontology`)).toBe(ontology);
  });

  it('Apps reopens the app left open, and the list once it was closed', () => {
    const app = `/workspace/${WS_A}/apps?open=${encodeURIComponent('demo.module:app')}`;
    rememberFeatureRoute(app);
    rememberFeatureRoute(`/workspace/${WS_A}/datasets`);
    expect(featureEntryPath(`/workspace/${WS_A}/apps`)).toBe(app);
    rememberFeatureRoute(`/workspace/${WS_A}/apps`);
    expect(featureEntryPath(`/workspace/${WS_A}/apps`)).toBe(`/workspace/${WS_A}/apps`);
  });

  it('Code reopens a route of its own under another top (ide, lab)', () => {
    rememberFeatureRoute(`/workspace/${WS_A}/ide?file=main.py`);
    expect(featureEntryPath(`/workspace/${WS_A}/code/repos`)).toBe(`/workspace/${WS_A}/ide?file=main.py`);
  });

  it('opens the default page when the remembered route is not allowed any more', () => {
    rememberFeatureRoute(`/workspace/${WS_A}/apps/p/demo`);
    expect(featureEntryPath(`/workspace/${WS_A}/apps`, { role: 'member', workspaceFlags: { apps: false } })).toBe(
      `/workspace/${WS_A}/apps`,
    );
    expect(featureEntryPath(`/workspace/${WS_A}/apps`, { role: 'owner' })).toBe(`/workspace/${WS_A}/apps/p/demo`);
  });

  it('leaves paths that are not a feature top alone', () => {
    rememberFeatureRoute(`/workspace/${WS_A}/settings/members`);
    expect(featureEntryPath(`/workspace/${WS_A}/settings`)).toBe(`/workspace/${WS_A}/settings`);
    expect(featureEntryPath('/account/profile')).toBe('/account/profile');
  });
});
