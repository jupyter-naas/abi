// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createElement } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { createSchema, type ViewConfig } from './model';
import { DatabaseBody } from './views';

type Doc = { id: string; title: string; template: string; updated: string };
type Key = 'title' | 'template' | 'updated';

const schema = createSchema<Doc, Key>([
  { key: 'title', label: 'Title', type: 'title', values: (d) => [d.title] },
  { key: 'template', label: 'Template', type: 'select', values: (d) => (d.template ? [d.template] : []) },
  { key: 'updated', label: 'Updated', type: 'date', values: (d) => (d.updated ? [d.updated] : []) },
]);

const docs: Doc[] = [
  { id: 'q3', title: 'Q3 board review', template: 'Article', updated: '2026-12-18' },
  { id: 'pricing', title: 'Pricing 2027', template: '', updated: '2026-12-19' },
];

const view: ViewConfig<Key, 'table'> = {
  id: 'table',
  name: 'Table',
  type: 'table',
  visible: ['template', 'updated'],
  filters: [],
  sort: null,
  groupBy: null,
};

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

async function render(onOpen = vi.fn()) {
  mounted = await mount(DatabaseBody<Doc, Key, 'table'>, {
    schema,
    view,
    groups: [{ key: '__all__', label: '', records: docs }],
    getId: (d) => d.id,
    onOpen,
    renderCard: (d) => createElement('div', null, d.title),
    renderValue: (d, key) => createElement('span', null, schema.propertyText(d, key) || '—'),
    renderTableTrailing: () => createElement('span', null, 'open'),
  });
  return onOpen;
}

describe('the Table view on a narrow screen (#2099)', () => {
  it('sits in a scroller that fades its hidden side', async () => {
    await render();
    const scroller = document.querySelector('table')?.parentElement;
    expect(scroller?.classList.contains('database-view-table')).toBe(true);
    expect(scroller?.classList.contains('table-scroll-fade')).toBe(true);
  });

  it('marks the cells a card reads: the title, each value, a missing one, the trailing hint', async () => {
    await render();
    const rows = [...document.querySelectorAll('tbody tr')];
    expect(rows).toHaveLength(2);
    const [q3, pricing] = rows;
    expect(q3.querySelector('td.database-view-title')?.textContent).toBe('Q3 board review');
    expect(q3.querySelectorAll('td.database-view-value')).toHaveLength(2);
    expect(q3.querySelectorAll('td[data-empty]')).toHaveLength(0);
    // Pricing has no template: a card leaves that value out (its table cell keeps the dash).
    const empty = pricing.querySelectorAll('td[data-empty]');
    expect(empty).toHaveLength(1);
    expect(empty[0].textContent).toBe('—');
    expect(pricing.querySelector('td.database-view-trailing')?.textContent).toBe('open');
  });

  it('opens a row on a tap, card or row alike', async () => {
    const onOpen = await render();
    await mounted!.click(document.querySelector('tbody tr'));
    expect(onOpen).toHaveBeenCalledWith(docs[0]);
  });
});
