// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { useAuthStore } from '@/stores/auth';
import type { Connection } from '@/lib/connections';
import { ConnectTableDialog } from '@/components/connections/connection-dialog';
import ConnectionsPage from './connections';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));

const ORDERS: Connection = {
  id: 'abcdefghijklmnop',
  workspace_id: 'ws-1',
  namespace: 'sales',
  table: 'orders',
  address: 'https://api.example.test/api/odata/datasets/ws-1/sales/orders',
  username: 'ann@example.com',
  created_at: '2026-12-01T10:00:00Z',
  expires_at: '2027-12-01T10:00:00Z',
  last_read_at: null,
  expired: false,
};
const PASSWORD = 'abi_pk_abcdefghijklmnop_secret';

let mounted: Mounted | null = null;
let calls: [string, string, unknown][];
let replies: Record<string, () => [number, unknown]>;
beforeEach(() => {
  calls = [];
  replies = { 'GET /api/iam/connections': () => [200, [ORDERS]] };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const path = String(url).replace('https://api.example.test', '');
      const method = init.method ?? 'GET';
      calls.push([method, path, init.body ? JSON.parse(String(init.body)) : null]);
      const [status, body] = replies[`${method} ${path}`]?.() ?? [404, { detail: 'nothing here' }];
      return new Response(status === 204 ? null : JSON.stringify(body), { status });
    }),
  );
  useAuthStore.setState({ view: null, csrfToken: 'csrf', isAuthenticated: true });
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

const dialog = () => document.querySelector('[role="dialog"]');
const action = (name: string) => document.querySelector(`[data-action="${name}"]`);
const buttonNamed = (name: string) =>
  [...(dialog()?.querySelectorAll('button') ?? [])].find((b) => b.textContent?.trim() === name) ?? null;

describe('Account › Connections', () => {
  it('lists the connected tables and when each was last read', async () => {
    mounted = await mount(ConnectionsPage, {});
    await mounted.waitFor(() => expect(mounted!.host.textContent).toContain('sales › orders'));
    expect(mounted.host.textContent).toContain('Never');
    expect(mounted.host.textContent).not.toContain('abi_pk_');
  });

  it('dates are ISO, to the minute, in the time zone of the reader', async () => {
    const readAt = new Date(2026, 11, 30, 9, 5);
    replies['GET /api/iam/connections'] = () => [200, [{ ...ORDERS, last_read_at: readAt.toISOString() }]];
    mounted = await mount(ConnectionsPage, {});
    await mounted.waitFor(() => expect(mounted!.host.textContent).toContain('2026-12-30 09:05'));
    expect(mounted.host.textContent).toMatch(/2027-12-01 \d\d:\d\d/);
  });

  it('says how to connect a table when there is none', async () => {
    replies['GET /api/iam/connections'] = () => [200, []];
    mounted = await mount(ConnectionsPage, {});
    await mounted.waitFor(() => expect(mounted!.host.textContent).toContain('No table is connected yet'));
  });

  it('warns before a new password, then shows it once', async () => {
    replies[`POST /api/iam/connections/${ORDERS.id}/password`] = () => [200, { connection: ORDERS, password: PASSWORD }];
    mounted = await mount(ConnectionsPage, {});
    await mounted.waitFor(() => expect(action('regenerate')).not.toBeNull());
    await mounted.click(action('regenerate'));
    expect(dialog()?.textContent).toContain('will stop refreshing');
    expect(calls.some(([method]) => method === 'POST')).toBe(false);
    await mounted.click(buttonNamed('Generate'));
    await mounted.waitFor(() => expect(dialog()?.textContent).toContain(PASSWORD));
    await mounted.click(buttonNamed('Done'));
    expect(document.body.textContent).not.toContain(PASSWORD);
  });

  it('warns before deleting, and keeps the connection when it fails', async () => {
    const url = `DELETE /api/iam/connections/${ORDERS.id}`;
    replies[url] = () => [500, {}];
    mounted = await mount(ConnectionsPage, {});
    await mounted.waitFor(() => expect(action('delete')).not.toBeNull());
    await mounted.click(action('delete'));
    expect(dialog()?.textContent).toContain('will stop refreshing');
    await mounted.click(buttonNamed('Delete'));
    await mounted.waitFor(() => expect(dialog()?.textContent).toContain('Could not delete the connection.'));
    replies[url] = () => [204, null];
    await mounted.click(buttonNamed('Delete'));
    await mounted.waitFor(() => expect(mounted!.host.textContent).toContain('No table is connected yet'));
  });
});

describe('the dialog of a table', () => {
  const open = () =>
    mount(ConnectTableDialog, {
      table: { workspaceId: 'ws-1', namespace: 'sales', table: 'orders' },
      onClose: () => undefined,
    });

  it('connects the table and gives the three values', async () => {
    replies['POST /api/iam/connections'] = () => [201, { connection: ORDERS, password: PASSWORD }];
    mounted = await open();
    await mounted.waitFor(() => expect(dialog()?.textContent).toContain(PASSWORD));
    expect(calls).toEqual([
      ['POST', '/api/iam/connections', { workspace_id: 'ws-1', namespace: 'sales', table: 'orders' }],
    ]);
    const text = dialog()!.textContent!;
    for (const part of [ORDERS.address, ORDERS.username, 'Shown only once', 'From OData Feed', 'the whole table'])
      expect(text).toContain(part);
  });

  it('says a table is connected already, and makes a new password only when asked', async () => {
    replies['POST /api/iam/connections'] = () => [200, { connection: ORDERS, password: null }];
    replies[`POST /api/iam/connections/${ORDERS.id}/password`] = () => [200, { connection: ORDERS, password: PASSWORD }];
    mounted = await open();
    await mounted.waitFor(() => expect(dialog()?.textContent).toContain('already connected'));
    expect(dialog()?.textContent).not.toContain(PASSWORD);
    await mounted.click(action('regenerate'));
    await mounted.waitFor(() => expect(dialog()?.textContent).toContain(PASSWORD));
  });

  it('says why a table cannot be connected', async () => {
    replies['POST /api/iam/connections'] = () => [409, { detail: 'x' }];
    mounted = await open();
    await mounted.waitFor(() => expect(dialog()?.textContent).toContain('You have too many connections'));
  });
});
