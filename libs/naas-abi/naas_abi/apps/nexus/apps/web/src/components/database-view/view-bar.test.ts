// @vitest-environment jsdom
/**
 * The bar's filter menu: by default it offers every property and the values of the rows it is
 * given; with `serverFilters` (opt-in) only what the server reads, with the server's values.
 */
import { createElement, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Table2 } from 'lucide-react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { MEDIA } from '@/lib/breakpoints';
import { createSchema, type ViewConfig } from './model';
import { useDatabaseViews, type DatabaseViewsOptions } from './use-database-views';
import { ViewBar, type ServerFilters } from './view-bar';

interface Row {
  name: string;
  team: string;
  owner: string;
}
type Key = 'name' | 'team' | 'owner';

const SCHEMA = createSchema<Row, Key>([
  { key: 'name', label: 'Name', type: 'title', values: (r) => [r.name] },
  { key: 'team', label: 'Team', type: 'select', values: (r) => [r.team] },
  { key: 'owner', label: 'Owner', type: 'select', values: (r) => [r.owner] },
]);

const VIEWS: DatabaseViewsOptions<Key, 'table'> = {
  storagePrefix: 'test.view-bar',
  viewTypeLabels: { table: 'Table' },
  propertyKeys: ['name', 'team', 'owner'],
  titleKey: 'name',
  createView: (type, name) => ({ name, type, visible: ['team', 'owner'], filters: [], sort: null, groupBy: null }),
  defaultViews: () => [VIEWS.createView('table', 'Table')],
};

const ROWS: Row[] = [
  { name: 'a', team: 'core', owner: 'usr_1' },
  { name: 'b', team: 'web', owner: 'usr_2' },
];

let seen: ViewConfig<Key, 'table'> | null = null;

function Bar({ server }: { server?: ServerFilters<Key> }) {
  const api = useDatabaseViews<Key, 'table'>('scope', VIEWS);
  const [search, setSearch] = useState('');
  seen = api.activeView;
  return createElement(ViewBar<Row, Key, 'table'>, {
    api,
    schema: SCHEMA,
    viewTypes: [{ type: 'table', label: 'Table', icon: Table2 }],
    records: ROWS,
    search,
    onSearchChange: setSearch,
    defaultFilterProperty: server ? 'owner' : 'team',
    serverFilters: server,
  });
}

function SingleRowBar() {
  const api = useDatabaseViews<Key, 'table'>('scope', VIEWS);
  const [search, setSearch] = useState('');
  return createElement(ViewBar<Row, Key, 'table'>, {
    api,
    schema: SCHEMA,
    viewTypes: [{ type: 'table', label: 'Table', icon: Table2 }],
    records: ROWS,
    search,
    onSearchChange: setSearch,
    defaultFilterProperty: 'team',
    singleRow: true,
  });
}

let mounted: Mounted | null = null;
// Read live: useIsMobile keeps one media query list per query for the whole file.
let phone = false;
beforeEach(() => {
  localStorage.clear();
  seen = null;
  phone = false;
  vi.stubGlobal('matchMedia', (query: string) => ({
    get matches() {
      return phone && query === MEDIA.mobile;
    },
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

async function addFilter(server?: ServerFilters<Key>) {
  mounted = await mount(Bar, { server });
  await mounted.flush();
  await mounted.click(document.querySelector('[aria-label="Filter"]'));
  const add = [...document.querySelectorAll('button')].find((b) => b.textContent?.includes('Add filter'));
  await mounted.click(add ?? null);
  return [...document.querySelectorAll('select')] as HTMLSelectElement[];
}

const options = (select: HTMLSelectElement) => [...select.options].map((o) => [o.value, o.textContent]);

describe('ViewBar filters', () => {
  it('offers every property, its operators and the values of the rows given, by default', async () => {
    const [property, operator, value] = await addFilter();

    expect(options(property).map(([v]) => v)).toEqual(['team', 'owner']);
    expect(options(operator).map(([v]) => v)).toEqual(['is', 'is_not', 'is_empty', 'is_not_empty']);
    expect(options(value)).toEqual([
      ['', 'Select a value…'],
      ['core', 'core'],
      ['web', 'web'],
    ]);
  });

  it("offers only the server's properties, operators and values when the server filters", async () => {
    const server: ServerFilters<Key> = {
      properties: ['owner', 'name'],
      operators: ['is', 'is_not'],
      choices: { owner: [{ value: 'usr_9', label: 'Ada' }] },
    };
    const [property, operator, value] = await addFilter(server);

    expect(options(property).map(([v]) => v)).toEqual(['owner', 'name']);
    expect(options(operator).map(([v]) => v)).toEqual(['is', 'is_not']);
    // Not the rows' owners: the server's, by name.
    expect(options(value)).toEqual([
      ['', 'Select a value…'],
      ['usr_9', 'Ada'],
    ]);

    await mounted!.select(value, 'usr_9');
    expect(seen?.filters.map((f) => [f.property, f.operator, f.value])).toEqual([['owner', 'is', 'usr_9']]);

    // A property without choices takes a typed value, with the server's operators only.
    await mounted!.select(property, 'name');
    const [, nameOperator, typed] = [...document.querySelectorAll('[class*="space-y-1"] select, [class*="space-y-1"] input')];
    expect(options(nameOperator as HTMLSelectElement).map(([v]) => v)).toEqual(['is', 'is_not']);
    expect(typed.tagName).toBe('INPUT');
  });
});

describe('ViewBar Search', () => {
  it('keeps the field on a wide screen', async () => {
    mounted = await mount(Bar, {});
    expect(mounted.host.querySelector('input[placeholder="Search"]')).not.toBeNull();
    expect(mounted.host.querySelector('button[aria-label="Search"]')).toBeNull();
  });
  it('gives the open field the room of the tabs on a phone', async () => {
    phone = true;
    mounted = await mount(SingleRowBar, {});
    expect(mounted.host.textContent).toContain('Table');
    await mounted.click(mounted.host.querySelector('button[aria-label="Search"]'));
    const item = mounted.host.querySelector<HTMLElement>('[data-toolbar-item="search"]');
    expect(item?.dataset.grow).toBe('');
    expect(mounted.host.querySelector('input[placeholder="Search"]')?.className).toContain('w-full');
    expect(mounted.host.textContent).not.toContain('Table');
    (mounted.host.querySelector('input[placeholder="Search"]') as HTMLInputElement).blur();
    await mounted.flush();
    expect(mounted.host.textContent).toContain('Table');
    expect(mounted.host.querySelector<HTMLElement>('[data-toolbar-item="search"]')?.dataset.grow).toBeUndefined();
  });
});

describe('ViewBar on a narrow bar', () => {
  it('folds Sort, Group and Properties into ⋯, keeping the search and Filter (#2098)', async () => {
    // jsdom lays nothing out: every control 60 px wide, in a 200 px bar.
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({ width: 60 } as DOMRect);
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(200);
    try {
      mounted = await mount(Bar, {});
      const folded = [...document.querySelectorAll<HTMLElement>('[data-toolbar-item][data-folded]')].map(
        (element) => element.dataset.toolbarItem,
      );
      expect(folded).toEqual(['sort', 'group', 'properties']);
      expect(document.querySelector('[aria-label="More view options"]')).not.toBeNull();
    } finally {
      vi.restoreAllMocks();
    }
  });
});
