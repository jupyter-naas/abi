// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { createElement, Fragment } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { countActions, PageHeader } from './page-header';
import type { ToolbarItem } from './toolbar';

const button = (label: string) => createElement('button', { key: label }, label);
const item = (id: string): ToolbarItem => ({ id, node: button(id), menu: [{ id, label: id }] });

describe('countActions', () => {
  it('counts what a fragment holds, and nothing for null', () => {
    expect(countActions(null)).toBe(0);
    expect(countActions(button('New'))).toBe(1);
    expect(countActions(createElement(Fragment, null, button('A'), null, createElement(Fragment, null, button('B'), button('C'))))).toBe(3);
  });
});

let mounted: Mounted | null = null;

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

const foldsOnPhone = (id: string) =>
  document.querySelector(`[data-toolbar-item="${id}"]`)?.className.split(' ').includes('phone:hidden');

describe('PageHeader', () => {
  it('takes its own row for the actions on a phone', async () => {
    mounted = await mount(PageHeader, { title: 'Users', description: 'The members', actions: button('Invite') });
    const actions = document.querySelector('button')?.parentElement;
    expect(actions?.className.split(' ')).toContain('phone:basis-full');
  });

  it('folds its secondary actions on a phone past two actions, never the primary one', async () => {
    mounted = await mount(PageHeader, { title: 'Users', actions: button('Invite'), secondary: [item('reload'), item('export')] });
    expect(foldsOnPhone('reload')).toBe(true);
    expect(foldsOnPhone('export')).toBe(true);
    expect([...document.querySelectorAll('button')].some((b) => b.textContent === 'Invite')).toBe(true);
  });

  it('keeps a lone secondary action beside the primary one', async () => {
    mounted = await mount(PageHeader, { title: 'Files', actions: button('Save'), secondary: [item('export')] });
    expect(foldsOnPhone('export')).toBe(false);
  });
});
