// @vitest-environment jsdom
/** The address wins: a saved view never changes what a link shows, and a link changes no saved view. */
import { act, createElement, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { boardQueryString, parseBoardQuery, type BoardQuery } from '@/lib/work/board-model';
import { useBoardViews } from './use-board-views';

type Hook = ReturnType<typeof useBoardViews>;
let hook: Hook;
let address: string;
/** Another way to the page than its bar: a link, Back. */
let goTo: (search: string) => void;

function Page({ start }: { start: string }) {
  const [search, setSearch] = useState(start);
  const query = parseBoardQuery(search);
  address = boardQueryString(query);
  goTo = (next) => act(() => setSearch(next));
  hook = useBoardViews('ws', query, (next: Partial<BoardQuery>) => setSearch((now) => boardQueryString({ ...parseBoardQuery(now), ...next })));
  return createElement('p');
}

const names = () => hook.api.views.map((view) => view.name);
const tab = () => hook.api.activeView.name;
const kept = () => JSON.parse(localStorage.getItem('nexus.work.views.ws') ?? '{}').views as { name: string; type: string; filters: { property: string }[] }[];
const filtersOf = (name: string) => kept().find((view) => view.name === name)!.filters.map((filter) => filter.property);

let mounted: Mounted | null = null;
const open = async (search: string) => {
  mounted = await mount(Page, { start: search });
};
beforeEach(() => localStorage.clear());
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('the address and the saved views', () => {
  it('an old link shows what it says, under the tab that is nearest, and changes no saved view', async () => {
    await open('view=list&project=3&mine=1&needs=1');
    expect(address).toBe('view=list&project=3&mine=1&needs=1');
    expect(names()).toEqual(['Board', 'List', 'Mine', 'Archived']);
    expect(tab()).toBe('List');
    expect(hook.view.type).toBe('list');
    expect(filtersOf('List')).toEqual([]);
    goTo('view=list&archived=1');
    expect(tab()).toBe('Archived');
  });

  it('a tab goes to the address, and leaves the project and the search', async () => {
    await open('project=3&q=vat');
    act(() => hook.api.selectView('mine'));
    expect(address).toBe('project=3&mine=1&q=vat');
    expect(tab()).toBe('Mine');
    act(() => hook.api.selectView('list'));
    expect(address).toBe('view=list&project=3&q=vat');
    expect(tab()).toBe('List');
  });

  it('a filter goes to the address and into the tab open, which stays', async () => {
    await open('');
    act(() => hook.api.selectView('list'));
    act(() => hook.change({ hideDone: true }));
    expect(address).toBe('view=list&done=0');
    expect(tab()).toBe('List');
    expect(filtersOf('List')).toEqual(['hide_done']);
    expect(filtersOf('Board')).toEqual([]);
  });

  it('when the address changes after that, it wins over the tab, and the tab keeps its filters', async () => {
    await open('');
    act(() => hook.api.selectView('list'));
    act(() => hook.change({ hideDone: true }));
    goTo('mine=1');
    expect(address).toBe('mine=1');
    expect(hook.view.type).toBe('columns');
    expect(tab()).toBe('Mine');
    expect(filtersOf('Mine')).toEqual(['mine']);
    expect(filtersOf('List')).toEqual(['hide_done']);
    // The tab again: its own filters come back.
    act(() => hook.api.selectView('list'));
    expect(address).toBe('view=list&done=0');
  });

  it('the page opened again on a link does not go to the tab it had last', async () => {
    await open('');
    act(() => hook.api.selectView('archived'));
    await mounted!.unmount();
    await open('needs=1');
    expect(address).toBe('needs=1');
    expect(tab()).toBe('Board');
    expect(hook.view.type).toBe('columns');
  });
});
