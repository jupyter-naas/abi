// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import {
  LOGINS_NOT_OFFERED,
  type LoginList,
  LoginsError,
  ORGANISATION,
  addLogin,
  cleanToken,
  formatReadAt,
  formatReset,
  listLogins,
  moveEntry,
  orderOf,
  probeLogins,
  removeLogin,
  renameLogin,
  replaceToken,
  setLoginOrder,
  withOrganisation,
} from './agent-logins';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

const reply = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

// A token-like value made at run time: none sits in the source.
const token = (fill = 'x') => ['sk', 'ant', 'oat01'].join('-') + '-' + fill.repeat(40);

const NOW = Date.parse('2026-12-07T12:00:00Z');

describe('probeLogins', () => {
  it('is on when the list answers, off on a 404, else an error', async () => {
    expect(await probeLogins(vi.fn().mockResolvedValue(reply(200, { logins: [] })))).toBe('on');
    expect(await probeLogins(vi.fn().mockResolvedValue(reply(404, { detail: 'Not found' })))).toBe('off');
    expect(await probeLogins(vi.fn().mockResolvedValue(reply(503, {})))).toBe('error');
    expect(await probeLogins(vi.fn().mockRejectedValue(new Error('down')))).toBe('error');
  });
});

describe('the calls', () => {
  it('lists, with a refresh when asked', async () => {
    const fetcher = vi.fn().mockImplementation(async () => reply(200, { logins: [] }));
    await listLogins({}, fetcher);
    await listLogins({ refresh: true }, fetcher);
    expect(fetcher).toHaveBeenNthCalledWith(1, '/api/agent-logins');
    expect(fetcher).toHaveBeenNthCalledWith(2, '/api/agent-logins?refresh=true');
  });

  it('says that logins are not offered when the list is a 404, not that a login is gone', async () => {
    const fetcher = vi.fn().mockResolvedValue(reply(404, { detail: 'Not found' }));
    const failure = await listLogins({}, fetcher).catch((e: unknown) => e);
    expect(failure).toBeInstanceOf(LoginsError);
    expect((failure as LoginsError).code).toBe(LOGINS_NOT_OFFERED);
    expect((failure as LoginsError).status).toBe(404);
    expect((failure as LoginsError).message).toMatch(/not offered/);
    expect((failure as LoginsError).message).not.toMatch(/not there any more/);
  });

  it('sends the token once, in the body, with its edges trimmed, and never the owner', async () => {
    const fetcher = vi.fn().mockResolvedValue(reply(201, { id: 'l-1' }));
    await addLogin({ kind: 'claude_code_token', name: ' Work ', token: `${token()}\n`, acknowledged: 1 }, fetcher);
    const [url, options] = fetcher.mock.calls[0];
    expect(url).toBe('/api/agent-logins');
    expect(url).not.toContain(token());
    expect(options.method).toBe('POST');
    expect(JSON.parse(options.body)).toEqual({
      kind: 'claude_code_token',
      name: 'Work',
      token: token(),
      acknowledged: 1,
    });
  });

  it('renames, replaces, removes and orders on their routes', async () => {
    const fetcher = vi.fn().mockImplementation(async () => reply(200, { kind: 'k', entries: [] }));
    await renameLogin('l/1', 'Home', fetcher);
    await replaceToken('l-1', ` ${token('y')} `, fetcher);
    await setLoginOrder('claude_code_token', [ORGANISATION, 'l-1'], fetcher);
    fetcher.mockResolvedValueOnce(new Response(null, { status: 204 }));
    await removeLogin('l-1', fetcher);
    const calls = fetcher.mock.calls.map(([url, options]) => [url, options?.method, options?.body]);
    expect(calls).toEqual([
      ['/api/agent-logins/l%2F1', 'PATCH', JSON.stringify({ name: 'Home' })],
      ['/api/agent-logins/l-1', 'PATCH', JSON.stringify({ token: token('y') })],
      [
        '/api/agent-logins/order',
        'PUT',
        JSON.stringify({ kind: 'claude_code_token', entries: [ORGANISATION, 'l-1'] }),
      ],
      ['/api/agent-logins/l-1', 'DELETE', undefined],
    ]);
  });

  it("gives the service's words and code; a refused body gets the fallback", async () => {
    const rejected = reply(422, { detail: { code: 'TOKEN_REJECTED', message: 'Token rejected' } });
    const failure = await addLogin(
      { kind: 'claude_code_token', name: 'W', token: token(), acknowledged: 1 },
      vi.fn().mockResolvedValue(rejected),
    ).catch((error) => error);
    expect(failure).toBeInstanceOf(LoginsError);
    expect([failure.message, failure.code, failure.status]).toEqual(['Token rejected', 'TOKEN_REJECTED', 422]);
    const refused = await addLogin(
      { kind: 'claude_code_token', name: 'W', token: token(), acknowledged: 1 },
      vi.fn().mockResolvedValue(reply(422, { detail: [{ loc: ['body', 'name'], msg: 'too long' }] })),
    ).catch((error) => error);
    expect(refused.message).toBe('Could not add the login.');
    const gone = await removeLogin('l-1', vi.fn().mockResolvedValue(reply(404, { detail: 'Not found' }))).catch(
      (error) => error,
    );
    expect(gone.message).toBe('This login is not there any more.');
  });
});

describe('the token', () => {
  it('loses only the spaces and line breaks at its edges', () => {
    expect(cleanToken(`  ${token()}\r\n`)).toBe(token());
    expect(cleanToken('a b')).toBe('a b'); // the API refuses this one
  });
});

describe('the order', () => {
  it('moves an entry up or down, never past an edge', () => {
    expect(moveEntry(['a', 'b', 'c'], 1, -1)).toEqual(['b', 'a', 'c']);
    expect(moveEntry(['a', 'b', 'c'], 1, 1)).toEqual(['a', 'c', 'b']);
    expect(moveEntry(['a', 'b'], 0, -1)).toEqual(['a', 'b']);
    expect(moveEntry(['a', 'b'], 1, 1)).toEqual(['a', 'b']);
  });

  it('adds the organisation key at the end once, or takes it out', () => {
    expect(withOrganisation(['a'], true)).toEqual(['a', ORGANISATION]);
    expect(withOrganisation([ORGANISATION, 'a'], true)).toEqual(['a', ORGANISATION]);
    expect(withOrganisation([ORGANISATION, 'a'], false)).toEqual(['a']);
  });

  it('shows the stored order, without what is gone, and a new login at its end', () => {
    const list = {
      logins: [
        { id: 'a', kind: 'claude_code_token' },
        { id: 'b', kind: 'claude_code_token' },
        { id: 'c', kind: 'claude_code_token' },
      ],
      orders: { claude_code_token: ['b', ORGANISATION, 'gone', 'a'] },
    } as unknown as LoginList;
    expect(orderOf(list, 'claude_code_token')).toEqual(['b', ORGANISATION, 'a', 'c']);
  });
});

describe('words', () => {
  it('says when a window resets and how old a reading is', () => {
    expect(formatReset(null, NOW)).toBe('');
    expect(formatReset('2026-12-07T12:30:00Z', NOW)).toBe('resets in 30 min');
    expect(formatReset('2026-12-07T15:05:00Z', NOW)).toBe('resets in 3 h 5 min');
    expect(formatReset('2026-12-10T16:00:00Z', NOW)).toBe('resets in 3 d 4 h');
    expect(formatReadAt('2026-12-07T11:59:40Z', NOW)).toBe('read just now');
    expect(formatReadAt('2026-12-07T11:55:00Z', NOW)).toBe('read 5 min ago');
    expect(formatReadAt('2026-12-07T09:00:00Z', NOW)).toBe('read 3 h ago');
  });
});
