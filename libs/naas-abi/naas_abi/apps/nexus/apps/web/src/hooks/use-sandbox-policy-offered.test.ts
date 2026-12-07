// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

import { probeSandboxPolicy } from './use-sandbox-policy-offered';

const answering = (status: number) => vi.fn(async () => new Response(null, { status }));

describe('probeSandboxPolicy', () => {
  it('reads 200 and 403 as offered, 404 as not offered', async () => {
    expect(await probeSandboxPolicy('o1', answering(200))).toBe(true);
    expect(await probeSandboxPolicy('o1', answering(403))).toBe(true);
    expect(await probeSandboxPolicy('o1', answering(404))).toBe(false);
  });

  it('reads any other answer, or none, as an error (asked again next time)', async () => {
    for (const status of [401, 500, 502, 503]) {
      expect(await probeSandboxPolicy('o1', answering(status))).toBe('error');
    }
    const offline = vi.fn(async () => {
      throw new TypeError('Failed to fetch');
    });
    expect(await probeSandboxPolicy('o1', offline)).toBe('error');
  });

  it('asks for the organization of the page', async () => {
    const fetchFn = answering(200);
    await probeSandboxPolicy('org 1', fetchFn);
    expect(fetchFn).toHaveBeenCalledWith(expect.stringContaining('/sandbox-policy/organizations/org%201'));
  });
});
