// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createElement, useState } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { ServerTablePager, TablePager, usePagedRows, type PageSize } from './table-pager';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

const ROWS = Array.from({ length: 141 }, (_, i) => `row-${i + 1}`);

/** A table of `rows`, searched by the box above it (all the rows, not a page). */
function Table({ rows }: { rows: string[] }) {
  const [search, setSearch] = useState('');
  const shown = rows.filter((r) => r.includes(search));
  const paged = usePagedRows(shown, search);
  return createElement(
    'div',
    null,
    createElement('input', { 'data-field': 'search', value: search, onChange: (e: { target: { value: string } }) => setSearch(e.target.value) }),
    createElement('ul', null, ...paged.pageRows.map((r) => createElement('li', { key: r, 'data-row': r }, r))),
    createElement(TablePager, { total: shown.length, paged })
  );
}

const q = (selector: string) => mounted!.host.querySelector<HTMLElement>(selector);
const rows = () => [...mounted!.host.querySelectorAll('[data-row]')].map((li) => li.getAttribute('data-row'));

describe('a settings table, a page at a time', () => {
  it('shows 20 rows, then the next 20, then 50 or 100 a page', async () => {
    mounted = await mount(Table, { rows: ROWS });
    expect(rows()).toHaveLength(20);
    expect(q('[data-field="rows-shown"]')?.textContent).toBe('Rows 1–20 of 141');
    expect((q('[data-action="previous-page"]') as HTMLButtonElement).disabled).toBe(true);
    await mounted.click(q('[data-action="next-page"]'));
    expect(rows()[0]).toBe('row-21');
    await mounted.select(q('[data-field="page-size"]'), '100');
    // The first row shown stays in view: rows 1–100 hold row 21.
    expect(rows()).toHaveLength(100);
    expect(q('[data-field="rows-shown"]')?.textContent).toBe('Rows 1–100 of 141');
    await mounted.click(q('[data-action="next-page"]'));
    expect(rows()).toHaveLength(41);
    expect((q('[data-action="next-page"]') as HTMLButtonElement).disabled).toBe(true);
  });

  it('searches every row and goes back to the first page', async () => {
    mounted = await mount(Table, { rows: ROWS });
    await mounted.click(q('[data-action="next-page"]'));
    await mounted.type(q('[data-field="search"]'), 'row-14');
    // row-14 and row-140, row-141: found beyond the page that was shown.
    expect(rows()).toEqual(['row-14', 'row-140', 'row-141']);
    expect(q('[data-pager]')).toBeNull(); // no more than a page
  });

  it('stays on the first page when the search is cleared', async () => {
    mounted = await mount(Table, { rows: ROWS });
    await mounted.click(q('[data-action="next-page"]'));
    await mounted.type(q('[data-field="search"]'), 'row-1');
    await mounted.type(q('[data-field="search"]'), '');
    expect(q('[data-field="rows-shown"]')?.textContent).toBe('Rows 1–20 of 141');
    expect(rows()[0]).toBe('row-1');
  });
});

describe('the same pager over pages the server reads', () => {
  const props = (overrides: Partial<Parameters<typeof ServerTablePager>[0]> = {}) => ({
    page: 0,
    size: 50 as PageSize,
    rows: 50,
    hasMore: true,
    onChange: vi.fn(),
    ...overrides,
  });

  it('asks the server for the next page, while it says there is more', async () => {
    const onChange = vi.fn();
    mounted = await mount(ServerTablePager, props({ onChange }));
    expect(q('[data-field="rows-shown"]')?.textContent).toBe('Rows 1–50');
    expect(mounted.host.textContent).toContain('Page 1');
    expect((q('[data-action="previous-page"]') as HTMLButtonElement).disabled).toBe(true);
    await mounted.click(q('[data-action="next-page"]'));
    expect(onChange).toHaveBeenCalledWith({ page: 1, size: 50 });
    await mounted.unmount();
    mounted = await mount(ServerTablePager, props({ page: 2, rows: 12, hasMore: false, onChange }));
    expect(q('[data-field="rows-shown"]')?.textContent).toBe('Rows 101–112');
    expect((q('[data-action="next-page"]') as HTMLButtonElement).disabled).toBe(true);
    await mounted.click(q('[data-action="previous-page"]'));
    expect(onChange).toHaveBeenLastCalledWith({ page: 1, size: 50 });
  });

  it('keeps the first row in view on a new page size', async () => {
    const onChange = vi.fn();
    mounted = await mount(ServerTablePager, props({ page: 3, onChange }));
    await mounted.select(q('[data-field="page-size"]'), '100');
    // Rows 151–200 were shown: page 2 of 100 (rows 101–200) holds row 151.
    expect(onChange).toHaveBeenCalledWith({ page: 1, size: 100 });
  });

  it('waits while a page is read, and hides when one page holds every row', async () => {
    mounted = await mount(ServerTablePager, props({ page: 1, rows: 0, busy: true }));
    expect(q('[data-field="rows-shown"]')?.textContent).toBe('Loading rows…');
    expect((q('[data-action="next-page"]') as HTMLButtonElement).disabled).toBe(true);
    expect((q('[data-field="page-size"]') as HTMLSelectElement).disabled).toBe(true);
    await mounted.unmount();
    mounted = await mount(ServerTablePager, props({ rows: 12, hasMore: false }));
    expect(q('[data-pager]')).toBeNull();
  });
});
