// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import {
  MachinesError,
  createEnrolCode,
  enrolCommands,
  formatLastSeen,
  formatPlatform,
  listMachines,
  probeMachines,
  removeMachine,
  timeLeft,
} from './machines';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

const reply = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

const NOW = Date.parse('2026-12-02T12:00:00Z');

describe('probeMachines', () => {
  it('is on when the list answers, off on a 404, else an error', async () => {
    expect(await probeMachines(vi.fn().mockResolvedValue(reply(200, { items: [] })))).toBe('on');
    expect(await probeMachines(vi.fn().mockResolvedValue(reply(404, { detail: 'Not found' })))).toBe(
      'off',
    );
    expect(await probeMachines(vi.fn().mockResolvedValue(reply(503, {})))).toBe('error');
    expect(await probeMachines(vi.fn().mockRejectedValue(new Error('down')))).toBe('error');
  });
});

describe('listMachines', () => {
  it('reads every page of the signed-in user', async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValueOnce(reply(200, { items: [{ id: 'a' }], cursor: 'c+1' }))
      .mockResolvedValueOnce(reply(200, { items: [{ id: 'b' }], cursor: null }));
    expect((await listMachines(fetcher)).map((m) => m.id)).toEqual(['a', 'b']);
    expect(fetcher).toHaveBeenNthCalledWith(1, '/api/machines?limit=200');
    expect(fetcher).toHaveBeenNthCalledWith(2, '/api/machines?limit=200&cursor=c%2B1');
  });

  it('says what went wrong', async () => {
    const fetcher = vi.fn().mockResolvedValue(reply(500, {}));
    await expect(listMachines(fetcher)).rejects.toThrow('Could not load your machines.');
  });
});

describe('createEnrolCode', () => {
  it('posts for a code', async () => {
    const code = { code: 'ACDE-FGHJ', expires_at: '2026-12-02T12:10:00Z', api_url: 'https://api.x' };
    const fetcher = vi.fn().mockResolvedValue(reply(201, code));
    expect(await createEnrolCode(fetcher)).toEqual(code);
    expect(fetcher).toHaveBeenCalledWith('/api/machines/codes', { method: 'POST' });
  });

  it('says so at the limit of open codes', async () => {
    const fetcher = vi.fn().mockResolvedValue(
      reply(409, { detail: { code: 'ENROL_CODE_LIMIT', message: 'At most 5 enrol codes are open' } }),
    );
    const error = await createEnrolCode(fetcher).catch((e) => e);
    expect(error).toBeInstanceOf(MachinesError);
    expect(error.status).toBe(409);
    expect(error.message).toBe('At most 5 enrol codes are open');
  });
});

describe('removeMachine', () => {
  it('deletes the machine named', async () => {
    const fetcher = vi.fn().mockResolvedValue(reply(200, { id: 'm/1', state: 'removed' }));
    expect((await removeMachine('m/1', fetcher)).state).toBe('removed');
    expect(fetcher).toHaveBeenCalledWith('/api/machines/m%2F1', { method: 'DELETE' });
  });

  it('says when the machine is not there', async () => {
    const fetcher = vi.fn().mockResolvedValue(reply(404, { detail: 'Not found' }));
    await expect(removeMachine('m-1', fetcher)).rejects.toThrow('This machine is not there any more.');
  });
});

describe('the words of the page', () => {
  it('gives the three commands with the API and the code', () => {
    expect(enrolCommands('ACDE-FGHJ', 'https://api.example.com//')).toEqual([
      "pipx install 'naas-abi-sdk[node]'",
      'abi-node enrol https://api.example.com --code ACDE-FGHJ',
      'abi-node up',
    ]);
  });

  it('counts down the time left of a code', () => {
    expect(timeLeft('2026-12-02T12:10:00Z', NOW)).toBe('10:00');
    expect(timeLeft('2026-12-02T12:00:09Z', NOW)).toBe('0:09');
    expect(timeLeft('2026-12-02T12:00:00Z', NOW)).toBeNull();
    expect(timeLeft('nonsense', NOW)).toBeNull();
  });

  it('says when a machine was last seen', () => {
    expect(formatLastSeen(null, NOW)).toBe('Never');
    expect(formatLastSeen('2026-12-02T11:59:30Z', NOW)).toBe('Just now');
    expect(formatLastSeen('2026-12-02T11:55:00Z', NOW)).toBe('5 min ago');
    expect(formatLastSeen('2026-12-02T09:00:00Z', NOW)).toBe('3 h ago');
  });

  it('gives the OS and the architecture', () => {
    expect(formatPlatform({ os: 'linux', arch: 'x86_64' })).toBe('linux / x86_64');
    expect(formatPlatform({ os: '', arch: '' })).toBe('—');
  });
});
