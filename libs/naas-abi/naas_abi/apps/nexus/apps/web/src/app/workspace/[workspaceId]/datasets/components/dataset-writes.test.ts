// @vitest-environment jsdom
import { createElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { DatasetInfo } from '@/components/datasets/datasets-types';
import { testTranslator } from '@/i18n/testing';
import type { Message } from '@/i18n/message';

/** A message as an English page shows it. */
const en = (message: Message | null | undefined) =>
  message ? testTranslator('en')(message.key as never, message.values as never) : message;
const enAll = (problems: Partial<Record<string, Message>>) =>
  Object.fromEntries(Object.entries(problems).map(([key, value]) => [key, en(value)]));

const nav = vi.hoisted(() => ({ push: vi.fn(), pathname: '/workspace/ws-1/datasets/sales/orders' }));
vi.mock('next/navigation', () => ({
  usePathname: () => nav.pathname,
  useRouter: () => nav,
}));

import { useWorkspaceStore, type Workspace } from '@/stores/workspace';
import { useDatasetsStore } from '@/stores/datasets';
import {
  canWriteDatasets,
  deleteTableMessage,
  dropDialog,
  fileMenuWriteEntries,
  newTableProblems,
  uploadProblem,
  useDatasetWrites,
} from '../lib/dataset-writes';
import { DatasetsMenuBar, useDatasetsFileMenu } from './datasets-menu-bar';

const table = (namespace: string, name: string, rows: number | null = null): DatasetInfo => ({
  namespace,
  name,
  columns: [],
  partitions: [],
  primary_key: [],
  snapshot_id: 1,
  location: '',
  rows,
});

let mounted: Mounted | null = null;

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
  useDatasetWrites.setState({ dialog: null, revision: 0 });
});

function asRole(role: string) {
  useWorkspaceStore.setState({
    currentWorkspaceId: 'ws-1',
    workspaces: [{ id: 'ws-1', name: 'One', currentUserRole: role } as Workspace],
  });
}

/** The File menu's row ids, as the menu bar builds them for the person. */
function MenuRows() {
  const ids = useDatasetsFileMenu()
    .filter((item) => item.kind !== 'separator')
    .map((item) => item.id);
  return createElement('output', { 'data-testid': 'rows' }, ids.join(','));
}

const rowIds = () => document.querySelector('[data-testid="rows"]')?.textContent?.split(',');

/** The menu bar, and a button that selects File › Delete table… as the menu would. */
function BarAndDelete() {
  const del = useDatasetsFileMenu().find((item) => item.id === 'delete-table') as { onSelect?: () => void } | undefined;
  return createElement(
    'div',
    null,
    createElement(DatasetsMenuBar),
    createElement('button', { 'data-testid': 'select-delete', onClick: () => del?.onSelect?.() }),
  );
}

describe('who may write', () => {
  it('is a workspace owner or admin', () => {
    expect(canWriteDatasets('owner')).toBe(true);
    expect(canWriteDatasets('admin')).toBe(true);
    expect(canWriteDatasets('member')).toBe(false);
    expect(canWriteDatasets('viewer')).toBe(false);
    expect(canWriteDatasets(undefined)).toBe(false);
  });
});

describe('the File menu', () => {
  it.each(['member', 'viewer'])('shows a %s Refresh alone', async (role) => {
    asRole(role);
    mounted = await mount(MenuRows, {});
    expect(rowIds()).toEqual(['refresh']);
  });

  it.each(['owner', 'admin'])('gives an %s the writes on a table page', async (role) => {
    asRole(role);
    mounted = await mount(MenuRows, {});
    expect(rowIds()).toEqual(['new-table', 'upload-csv', 'delete-table', 'refresh']);
  });

  it('offers only New table outside a table', () => {
    const open = vi.fn();
    const ids = (entries: ReturnType<typeof fileMenuWriteEntries>) =>
      entries.filter((e) => e.kind !== 'separator').map((e) => e.id);
    const label = (id: string) => id;
    expect(ids(fileMenuWriteEntries({ canWrite: true, namespace: 'sales', name: null, open, label }))).toEqual(['new-table']);
    expect(fileMenuWriteEntries({ canWrite: false, namespace: 'sales', name: 'orders', open, label })).toEqual([]);
  });

  it('opens the delete confirm with the row count', async () => {
    asRole('owner');
    useDatasetsStore.setState({ workspaceId: 'ws-1', datasets: [table('sales', 'orders', 1234)] });
    mounted = await mount(BarAndDelete, {});
    await mounted.click(document.querySelector('[data-testid="select-delete"]'));
    const dialog = document.querySelector('[role="dialog"]');
    expect(dialog?.textContent).toContain(
      'Drops orders and its 1,234 rows. Jobs and queries reading it fail afterwards.',
    );
  });
});

describe('the delete message', () => {
  it('says how many rows go, or all of them when unknown', () => {
    expect(en(deleteTableMessage('orders', 1))).toBe('Drops orders and its 1 row. Jobs and queries reading it fail afterwards.');
    expect(en(deleteTableMessage('orders', null))).toBe(
      'Drops orders and all its rows. Jobs and queries reading it fail afterwards.',
    );
  });
});

describe('CSV checks', () => {
  const tables = [table('sales', 'orders')];

  it('names what stops a new table', () => {
    expect(newTableProblems({ namespace: 'sales', name: 'invoices', csv: 'id,name\n1,a\n' }, tables)).toEqual({});
    expect(enAll(newTableProblems({ namespace: '', name: '9x', csv: '' }, tables))).toEqual({
      namespace: 'Name the namespace.',
      name: 'Letters, digits and "_", starting with a letter.',
      csv: 'Start with a header row naming the columns, e.g. id,name.',
    });
    expect(enAll(newTableProblems({ namespace: 'sales', name: 'orders', csv: 'id,id' }, tables))).toEqual({
      name: 'sales already has a table named orders.',
      csv: 'The column "id" appears twice in the header.',
    });
    expect(en(newTableProblems({ namespace: 'sales', name: 't', csv: 'id,my col' }, tables).csv)).toBe(
      'The column "my col" must start with a letter, then letters, digits or "_".',
    );
  });

  it('checks an upload as Platform does', () => {
    expect(uploadProblem('# rows: 2\nid,name\n1,a\n')).toBeNull();
    expect(en(uploadProblem('id,,name'))).toBe('The header row has an empty column name.');
  });
});

describe('a dropped CSV', () => {
  const tables = [table('sales', 'orders')];

  it('uploads to the table it is named after, or creates it', () => {
    expect(dropDialog('orders.csv', 'a\n1\n', 'sales', tables)).toEqual({
      kind: 'upload',
      namespace: 'sales',
      name: 'orders',
      csv: 'a\n1\n',
    });
    expect(dropDialog('Leads.CSV', 'a\n', 'sales', tables)).toEqual({
      kind: 'create',
      namespace: 'sales',
      name: 'Leads',
      csv: 'a\n',
    });
    expect(dropDialog('my leads.csv', 'a\n', 'sales', tables)).toBeNull();
    expect(dropDialog('orders.xlsx', 'a\n', 'sales', tables)).toBeNull();
  });
});
