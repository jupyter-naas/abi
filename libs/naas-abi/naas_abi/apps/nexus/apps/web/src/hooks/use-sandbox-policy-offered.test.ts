// @vitest-environment jsdom
import { createElement, useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { mount } from '@/lib/testing/mount';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
const authFetch = vi.hoisted(() => vi.fn());
vi.mock('@/stores/auth', () => ({ authFetch }));

import { probeSandboxPolicy, useSandboxPolicyOffered } from './use-sandbox-policy-offered';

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

describe('useSandboxPolicyOffered', () => {
  function Probe({ orgId }: { orgId: string }) {
    const [page, setPage] = useState('/a');
    const offered = useSandboxPolicyOffered(orgId, true, page);
    return createElement('button', { onClick: () => setPage(`${page}/next`) }, offered ? 'offered' : 'not offered');
  }

  it('asks again at the next page while the feature is not offered, and keeps "offered"', async () => {
    authFetch.mockReset();
    authFetch.mockResolvedValueOnce(new Response(null, { status: 404 }));
    authFetch.mockResolvedValue(new Response(null, { status: 200 }));
    const mounted = await mount(Probe, { orgId: 'o-recheck' });
    await mounted.flush();
    expect(mounted.host.textContent).toBe('not offered');
    // An admin offers agent sessions; the person opens another settings page.
    await mounted.click(mounted.host.querySelector('button'));
    await mounted.flush();
    expect(mounted.host.textContent).toBe('offered');
    expect(authFetch).toHaveBeenCalledTimes(2);
    // Offered: not asked again.
    await mounted.click(mounted.host.querySelector('button'));
    await mounted.flush();
    expect(mounted.host.textContent).toBe('offered');
    expect(authFetch).toHaveBeenCalledTimes(2);
    await mounted.unmount();
  });
});
