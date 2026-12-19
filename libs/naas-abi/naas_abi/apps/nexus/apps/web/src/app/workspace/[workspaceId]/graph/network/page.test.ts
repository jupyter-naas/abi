import { describe, expect, it, vi } from 'vitest';

const redirected = vi.hoisted(() => [] as string[]);

vi.mock('next/navigation', () => ({
  redirect: (to: string) => {
    redirected.push(to);
  },
}));

import GraphNetworkRedirect from './page';

describe('Knowledge Graph › Network', () => {
  it('is gone: its URL opens the explorer', async () => {
    redirected.length = 0;
    await GraphNetworkRedirect({ params: Promise.resolve({ workspaceId: 'ws-1' }) });
    expect(redirected).toEqual(['/workspace/ws-1/graph/explorer']);
  });

  it('keeps its query: the class it had open is the one the explorer opens', async () => {
    redirected.length = 0;
    await GraphNetworkRedirect({
      params: Promise.resolve({ workspaceId: 'ws-1' }),
      searchParams: Promise.resolve({ class: 'http://example.org/Person', graph: ['g1', 'g2'] }),
    });
    expect(redirected).toEqual([
      '/workspace/ws-1/graph/explorer?class=http%3A%2F%2Fexample.org%2FPerson&graph=g1&graph=g2',
    ]);
  });
});
