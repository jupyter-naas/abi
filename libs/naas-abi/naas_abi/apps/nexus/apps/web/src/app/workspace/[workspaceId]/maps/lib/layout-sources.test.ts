// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { mount } from '@/lib/testing/mount';

// The real session code: what matters is what leaves the browser (#2337).
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.test' }));

const { useAuthStore } = await import('@/stores/auth');
const { buildLayoutEntries } = await import('./layouts');
const { layoutPinSource } = await import('./layout-sources');
const { useFeedTypes } = await import('../components/maps-feed-layer-form');

const FEED_URL = 'https://api.test/api/acme/sites?kind=office&workspace_id=ws-1';
const COLLECTION = {
  type: 'FeatureCollection',
  features: [
    { type: 'Feature', id: 'hq', geometry: { type: 'Point', coordinates: [2, 48] }, properties: { label: 'HQ', classLabel: 'Office' } },
  ],
};
const feed = (feed_url: string) => ({
  id: 'acme-sites', title: 'Acme', description: '', icon: 'MapPin', color: '#2563eb', query: '', graphs: [],
  order: 1, feed_type: 'geojson_url' as const, feed_url,
});
const sourceOf = (feed_url: string) => layoutPinSource(buildLayoutEntries([], [], [feed(feed_url)])[0], 'ws-1');

describe('a layer fed by a Nexus API path', () => {
  /** The API: it knows the browser by its cookie, which the browser sends to this host only. */
  let member = true;
  const fetchMock = vi.fn(async (url: string, init: RequestInit = {}) => {
    if (url !== FEED_URL) return Response.json({ detail: 'Not Found' }, { status: 404 });
    if (init.credentials !== 'include') return Response.json({ detail: 'Not authenticated' }, { status: 401 });
    return member ? Response.json(COLLECTION) : Response.json({ detail: 'Not allowed in this workspace' }, { status: 403 });
  });

  beforeEach(() => {
    member = true;
    fetchMock.mockClear();
    vi.stubGlobal('fetch', fetchMock);
    useAuthStore.setState({ csrfToken: 'csrf-123', isAuthenticated: true });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('is read on the API with the session, no bearer token and no cache', async () => {
    const { pins } = await sourceOf('/api/acme/sites?kind=office')!(new AbortController().signal);

    expect(pins.map((pin) => pin.label)).toEqual(['HQ']);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const init = fetchMock.mock.calls[0][1]!;
    expect(init.cache).toBe('no-store');
    expect(new Headers(init.headers).has('authorization')).toBe(false);
  });

  it('shows the refusal of the API to a person without access', async () => {
    member = false;
    await expect(sourceOf('/api/acme/sites?kind=office')!(new AbortController().signal)).rejects.toThrow(
      'Not allowed in this workspace',
    );
  });

  it('gives up on a feed that hangs, so the other layers still show', async () => {
    const bound = new AbortController();
    const timeout = vi.spyOn(AbortSignal, 'timeout').mockReturnValue(bound.signal);
    fetchMock.mockImplementationOnce((_url, init) => new Promise((_resolve, reject) => {
      init!.signal!.addEventListener('abort', () => reject(init!.signal!.reason));
    }));
    const load = sourceOf('/api/acme/sites?kind=office')!(new AbortController().signal);
    bound.abort(new Error('timed out'));
    await expect(load).rejects.toThrow('timed out');
    expect(timeout).toHaveBeenCalledWith(15_000);
    timeout.mockRestore();
  });

  it('never sends the session anywhere else than the Nexus API', () => {
    for (const url of ['', 'https://evil.test/api/x', '//evil.test/api/x', '/other', '/api/../x', '/api//evil.test', '/api/\\evil', '/api/a b']) {
      expect(sourceOf(url), url).toBeNull();
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('gives the layer form its feature types', async () => {
    let types: { label: string; count: number }[] | null = null;
    const record = feed('/api/acme/sites?kind=office');
    const Probe = () => {
      types = useFeedTypes('ws-1', record).types;
      return null;
    };
    const view = await mount(Probe, {});
    await view.waitFor(() => expect(types).toEqual([{ label: 'Office', count: 1 }]));
    await view.unmount();
  });
});
