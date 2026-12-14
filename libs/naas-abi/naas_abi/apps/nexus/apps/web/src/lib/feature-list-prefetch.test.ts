// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fakeApi, freshFeatureCache } from '@/lib/feature-list-cache.testkit';
import { RAIL_HOVER_INTENT_MS, createHoverIntent, prefetchSectionData, prefetchesSectionData } from './feature-list-prefetch';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

describe('the rail hover intent', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('fires once the pointer rests on an item, never for an item only crossed', () => {
    const fired: string[] = [];
    const intent = createHoverIntent();
    // Crossing the rail: each item entered then left (or another entered) before the delay.
    intent.enter('apps', () => fired.push('apps'));
    vi.advanceTimersByTime(RAIL_HOVER_INTENT_MS - 1);
    intent.enter('files', () => fired.push('files'));
    vi.advanceTimersByTime(RAIL_HOVER_INTENT_MS - 1);
    intent.leave();
    vi.advanceTimersByTime(RAIL_HOVER_INTENT_MS * 2);
    expect(fired).toEqual([]);

    intent.enter('datasets', () => fired.push('datasets'));
    intent.enter('datasets', () => fired.push('datasets'));
    vi.advanceTimersByTime(RAIL_HOVER_INTENT_MS);
    expect(fired).toEqual(['datasets']);
  });
});

describe('prefetchSectionData', () => {
  let api: { calls: string[] };
  beforeEach(() => {
    api = fakeApi(({ path }) => (path === '/api/apps/' ? Response.json({ apps: [] }) : Response.json([])));
    freshFeatureCache();
  });
  const settle = async () => {
    for (let i = 0; i < 5; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
  };

  it("warms a section's list for the workspace", async () => {
    prefetchSectionData('code', 'ws-1', true);
    prefetchSectionData('home', 'ws-1', true);
    await vi.waitFor(() => expect(api.calls).toHaveLength(2));
    expect([...api.calls].sort()).toEqual([
      'GET /api/apps/?workspace_id=ws-1',
      'GET /api/coding-environments/repos?workspace_id=ws-1',
    ]);
  });

  it('asks nothing for a feature the caller may not open, without a workspace, or for a section without lists', async () => {
    prefetchSectionData('code', 'ws-1', false);
    prefetchSectionData('datasets', null, true);
    prefetchSectionData('chat', 'ws-1', true);
    // A control prefetch lands: the ones refused would have landed by then too.
    prefetchSectionData('vectors', 'ws-2', true);
    await vi.waitFor(() => expect(api.calls).toHaveLength(1));
    await settle();
    expect(api.calls).toEqual(['GET /api/vectors/?workspace_id=ws-2']);
    expect(prefetchesSectionData('chat')).toBe(false);
    expect(prefetchesSectionData('slides')).toBe(true);
  });
});
