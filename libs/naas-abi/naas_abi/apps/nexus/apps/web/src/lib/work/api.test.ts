// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';

import {
  WorkApiError,
  createWorkApi,
  errorFromBody,
  errorKind,
  errorMessage,
  isWorkError,
  query,
  type FetchFn,
} from './api';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

function respond(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}

function api(status: number, body: unknown, headers: Record<string, string> = {}) {
  const fetchFn = vi.fn<FetchFn>(async () => respond(status, body, headers));
  return { fetchFn, work: createWorkApi(fetchFn) };
}

async function refusal(promise: Promise<unknown>): Promise<WorkApiError> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof WorkApiError) return error;
    throw error;
  }
  throw new Error('no refusal');
}

describe('errorKind', () => {
  it('maps each status', () => {
    expect(errorKind(404, null)).toBe('not_found');
    expect(errorKind(403, null)).toBe('forbidden');
    expect(errorKind(409, 'CONFLICT')).toBe('conflict');
    expect(errorKind(413, null)).toBe('too_large');
    expect(errorKind(422, 'INVALID')).toBe('invalid');
    expect(errorKind(429, null)).toBe('capacity');
    expect(errorKind(503, 'CAPACITY')).toBe('capacity');
    expect(errorKind(503, 'UNAVAILABLE')).toBe('unavailable');
    expect(errorKind(504, 'UNKNOWN')).toBe('unknown');
    expect(errorKind(500, null)).toBe('other');
  });
});

describe('errorFromBody', () => {
  it('reads a 409 with the stored version and the edit counts', () => {
    const error = errorFromBody(409, {
      detail: { code: 'CONFLICT', message: 'changed', version: 7, edits: { title: 2, description: 'x' } },
    });
    expect(error).toMatchObject({ kind: 'conflict', status: 409, code: 'CONFLICT', version: 7, message: 'changed' });
    expect(error.edits).toEqual({ title: 2 });
  });

  it('reads a 409 with no version (the caller may not read the stored one)', () => {
    expect(errorFromBody(409, { detail: { code: 'CONFLICT', message: 'changed' } }).version).toBeNull();
  });

  it('reads a 422 of the work rules with the element it names', () => {
    const error = errorFromBody(422, { detail: { code: 'INVALID', message: 'no final column', element: 'done' } });
    expect(error).toMatchObject({ kind: 'invalid', element: 'done', field: null, message: 'no final column' });
  });

  it("reads FastAPI's 422 list with the field", () => {
    const error = errorFromBody(422, {
      detail: [{ loc: ['body', 'name'], msg: 'String should have at least 1 character', type: 'string_too_short' }],
    });
    expect(error).toMatchObject({ kind: 'invalid', field: 'name', message: 'String should have at least 1 character' });
  });

  it('reads a 403 string and a 404 string', () => {
    expect(errorFromBody(403, { detail: 'You do not have permission to do this' })).toMatchObject({
      kind: 'forbidden',
      message: 'You do not have permission to do this',
    });
    expect(errorFromBody(404, { detail: 'Not found' })).toMatchObject({ kind: 'not_found' });
  });

  it('keeps Retry-After for a 503 only', () => {
    expect(errorFromBody(503, { detail: { code: 'UNAVAILABLE', message: 'down' } }, '5').retryAfter).toBe(5);
    expect(errorFromBody(503, { detail: { code: 'CAPACITY', message: 'full' } }, '5').retryAfter).toBeNull();
    expect(errorFromBody(503, null, 'soon').retryAfter).toBeNull();
  });

  it('says something for a body it cannot read', () => {
    expect(errorFromBody(403, null).message).toBe('You may not do this');
    expect(errorFromBody(500, 'html').message).toBe('HTTP 500');
  });
});

describe('createWorkApi', () => {
  it('calls the route with JSON and returns the body', async () => {
    const project = { id: 1, name: 'Site', allowed: ['GetProject'] };
    const { fetchFn, work } = api(200, project);
    await expect(work.updateProject(1, { name: 'Site' })).resolves.toEqual(project);
    const [url, init] = fetchFn.mock.calls[0];
    expect(url).toBe('/api/work/projects/1');
    expect(init?.method).toBe('PATCH');
    expect(init?.body).toBe(JSON.stringify({ name: 'Site' }));
    expect(new Headers(init?.headers).get('Content-Type')).toBe('application/json');
  });

  it('encodes the workspace and builds the board query', async () => {
    const { fetchFn, work } = api(200, { tasks: [], allowed: {} });
    await work.board('a b', { projectId: 3, archived: false });
    expect(fetchFn.mock.calls[0][0]).toBe('/api/work/workspaces/a%20b/board?project_id=3');
    await work.board('ws', { archived: true });
    expect(fetchFn.mock.calls[1][0]).toBe('/api/work/workspaces/ws/board?archived=true');
    await work.board('ws', { projectId: 3, taskIds: [7, 9] });
    expect(fetchFn.mock.calls[2][0]).toBe('/api/work/workspaces/ws/board?project_id=3&task_id=7&task_id=9');
    await work.board('ws', { taskIds: [7] });
    expect(fetchFn.mock.calls[3][0]).toBe('/api/work/workspaces/ws/board?task_id=7');
  });

  it('throws a conflict with the stored version', async () => {
    const { work } = api(409, { detail: { code: 'CONFLICT', message: 'Version 3 is not 4', version: 4 } });
    const error = await refusal(work.updateProject(1, { name: 'x' }));
    expect(isWorkError(error, 'conflict')).toBe(true);
    expect(error.version).toBe(4);
  });

  it('throws a forbidden, a not found and an invalid', async () => {
    expect((await refusal(api(403, { detail: 'no' }).work.createProject('ws', { name: 'x' }))).kind).toBe('forbidden');
    expect((await refusal(api(404, { detail: 'Not found' }).work.project(9))).kind).toBe('not_found');
    const invalid = await refusal(api(422, { detail: [{ loc: ['body', 'name'], msg: 'too long' }] }).work.createProject('ws', { name: 'x' }));
    expect(invalid).toMatchObject({ kind: 'invalid', field: 'name' });
  });

  it('throws unavailable with the wait', async () => {
    const error = await refusal(
      api(503, { detail: { code: 'UNAVAILABLE', message: 'down' } }, { 'Retry-After': '2' }).work.projects('ws'),
    );
    expect(error).toMatchObject({ kind: 'unavailable', retryAfter: 2 });
  });

  it('returns nothing for a 204', async () => {
    const fetchFn = vi.fn<FetchFn>(async () => new Response(null, { status: 204 }));
    await expect(createWorkApi(fetchFn).deleteProject(1)).resolves.toBeUndefined();
  });
});

describe('schedule calls', () => {
  it('reads the field and the busy task of a refusal', () => {
    expect(errorFromBody(422, { detail: { code: 'INVALID', message: 'bad cron', field: 'cron' } })).toMatchObject({
      kind: 'invalid',
      field: 'cron',
      message: 'bad cron',
    });
    expect(errorFromBody(409, { detail: { code: 'BUSY', message: 'open', task_id: 12 } })).toMatchObject({
      kind: 'conflict',
      code: 'BUSY',
      taskId: 12,
    });
    expect(errorFromBody(409, { detail: { code: 'CONFLICT', message: 'x', version: 2 } }).taskId).toBeNull();
  });

  it('builds the paths of the schedule routes', async () => {
    const { fetchFn, work } = api(200, { items: [], due: [] });
    await work.schedules('a b');
    await work.previewSchedule('ws', { cron: '0 9 * * 1-5', timezone: 'Europe/Paris', count: 5, projectId: 3 });
    await work.previewSchedule('ws', { cron: '@daily', timezone: 'UTC' });
    await work.schedule(4);
    await work.createSchedule(3, { title: 'Nightly', cron: '0 3 * * *', timezone: 'UTC' });
    await work.updateSchedule(4, { title: 'New', version: 2 });
    await work.pauseSchedule(4);
    await work.resumeSchedule(4);
    await work.runSchedule(4);
    await work.handOverSchedule(4, 'principal-1');
    await work.addScheduleFile(4, 'a b.txt', new Blob(['x']), 'text/plain');
    await work.removeScheduleFile(4, 6);
    await work.deleteSchedule(4);
    const calls = fetchFn.mock.calls.map(([url, init]) => `${init?.method ?? 'GET'} ${url}`);
    expect(calls).toEqual([
      'GET /api/work/workspaces/a%20b/schedules',
      'GET /api/work/workspaces/ws/schedules/preview?cron=0+9+*+*+1-5&timezone=Europe%2FParis&count=5&project_id=3',
      'GET /api/work/workspaces/ws/schedules/preview?cron=%40daily&timezone=UTC',
      'GET /api/work/schedules/4',
      'POST /api/work/projects/3/schedules',
      'PATCH /api/work/schedules/4',
      'POST /api/work/schedules/4/pause',
      'POST /api/work/schedules/4/resume',
      'POST /api/work/schedules/4/run',
      'POST /api/work/schedules/4/owner',
      'POST /api/work/schedules/4/files?name=a+b.txt',
      'DELETE /api/work/schedules/4/files/6',
      'DELETE /api/work/schedules/4',
    ]);
    expect(fetchFn.mock.calls[9][1]?.body).toBe(JSON.stringify({ owner_id: 'principal-1' }));
    expect(new Headers(fetchFn.mock.calls[10][1]?.headers).get('Content-Type')).toBe('text/plain');
    expect(work.scheduleFilePath(4, 6)).toBe('/api/work/schedules/4/files/6');
  });
});

describe('helpers', () => {
  it('builds a query with only the values given', () => {
    expect(query({ a: 1, b: null, c: undefined, d: '', e: true })).toBe('?a=1&e=true');
    expect(query({})).toBe('');
  });

  it('says a failure in words', () => {
    expect(errorMessage(new WorkApiError('forbidden', 403, 'No'))).toBe('No');
    expect(errorMessage(new TypeError('Failed to fetch'))).toBe('Work could not be reached. Check your connection.');
  });
});
