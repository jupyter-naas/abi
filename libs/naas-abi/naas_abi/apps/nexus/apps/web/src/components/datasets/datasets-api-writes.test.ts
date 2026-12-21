import { testTranslator } from '@/i18n/testing';
import { describe, expect, it, vi } from 'vitest';
import type { DataApi } from '@/app/settings/system/data/data-api';
import { createPlatformDatasetsApi, createWorkspaceDatasetsApi, DatasetsApiError } from './datasets-api';
import { csvDropName, csvProblem, nameProblem } from './dataset-csv';
import { csvProblem as platformCsvProblem } from '@/app/settings/system/data/services/dataset';

const INFO = { name: 'orders', namespace: 'sales', columns: [], partitions: [], primary_key: [], snapshot_id: 1, location: '' };

function fakeFetch(status = 200, body: unknown = INFO) {
  return vi.fn(async (_url: string, _init?: RequestInit) =>
    new Response(status === 204 ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }),
  );
}

describe('workspace writes', () => {
  it('creates a table from CSV', async () => {
    const fetcher = fakeFetch(201);
    const info = await createWorkspaceDatasetsApi('ws-1', fetcher).create('sales', 'orders', 'id\n1\n');
    expect(info.name).toBe('orders');
    const [url, init] = fetcher.mock.calls[0];
    expect(url).toBe('/api/datasets/sales/orders?workspace_id=ws-1');
    expect(init?.method).toBe('POST');
    expect((init?.headers as Record<string, string>)['Content-Type']).toBe('text/csv');
    expect(init?.body).toBe('id\n1\n');
  });

  it('uploads with the mode', async () => {
    const fetcher = fakeFetch();
    await createWorkspaceDatasetsApi('ws-1', fetcher).upload('sales', 'orders', 'id\n2\n', 'replace');
    expect(fetcher.mock.calls[0][0]).toBe('/api/datasets/sales/orders/rows?workspace_id=ws-1&mode=replace');
  });

  it('drops a table', async () => {
    const fetcher = fakeFetch(204);
    await createWorkspaceDatasetsApi('ws-1', fetcher).drop('sales', 'orders');
    expect(fetcher.mock.calls[0][0]).toBe('/api/datasets/sales/orders?workspace_id=ws-1');
    expect(fetcher.mock.calls[0][1]?.method).toBe('DELETE');
  });

  it('rejects with the API reason', async () => {
    const fetcher = fakeFetch(403, { detail: 'Only workspace owners and admins can change tables' });
    await expect(createWorkspaceDatasetsApi('ws-1', fetcher).drop('sales', 'orders')).rejects.toEqual(
      new DatasetsApiError('Only workspace owners and admins can change tables', 403),
    );
  });
});

describe('Platform writes', () => {
  function fakeData(): DataApi {
    return {
      write: vi.fn(async () => ({ ok: true, data: { id: 'sales/orders', name: 'orders', kind: 'item', actions: [], attributes: {} } })),
      remove: vi.fn(async () => ({ ok: true, data: null })),
      read: vi.fn(async () => ({
        ok: true,
        data: { entry: {}, content: null, view: { type: 'table', columns: [{ name: 'id', type: 'string' }], rows: [], total: 0 } },
      })),
    } as unknown as DataApi;
  }

  it('maps create, replace and drop onto the resources API', async () => {
    const data = fakeData();
    const api = createPlatformDatasetsApi(data);
    await api.create('sales', 'orders', 'id\n');
    expect(data.write).toHaveBeenCalledWith('dataset', 'sales/orders', 'id\n');
    await api.upload('sales', 'orders', 'id\n', 'replace');
    expect(data.write).toHaveBeenLastCalledWith('dataset', 'sales/orders', 'id\n', 'sales/orders');
    await api.drop('sales', 'orders');
    expect(data.remove).toHaveBeenCalledWith('dataset', 'sales/orders', 'sales/orders');
  });

  it("can't append", async () => {
    await expect(createPlatformDatasetsApi(fakeData()).upload('sales', 'orders', 'id\n', 'append')).rejects.toMatchObject({
      status: 501,
    });
  });
});

describe('CSV helpers', () => {
  it('are the ones Platform uses', () => {
    expect(platformCsvProblem).toBe(csvProblem);
  });

  it('name a table after its file', () => {
    expect(csvDropName({ name: 'orders.csv' })).toBe('orders');
    expect(csvDropName({ name: '_x.csv' })).toBeNull();
    expect(nameProblem('orders')).toBeNull();
    expect(nameProblem(' ')).toEqual({ key: 'datasets.csv.nameMissing', values: { what: 'table' } });
    expect(testTranslator('en')('datasets.csv.nameMissing', { what: 'table' })).toBe('Name the table.');
  });
});
