import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));

import { browserInstanceImageSrc } from './instance-image';
import { logoDataUri } from './logo-data-uri';

// An icon image the API keeps in the workspace's drive (#904, B5): served by the
// API alone, behind the session, so the browser must ask the API for it.
const ICON = '/api/ontology/icons/images/0123456789abcdef0123456789abcdef.png?workspace_id=ws-1';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('an uploaded icon image', () => {
  it('is fetched from the API, not the web server', () => {
    expect(browserInstanceImageSrc(ICON)).toBe(`https://api.example.test${ICON}`);
    // Other /api/ paths keep their same-origin form.
    expect(browserInstanceImageSrc('/api/files/raw/portrait.png')).toBe('/api/files/raw/portrait.png');
  });

  it('is read from the API with the session when the graph draws it', async () => {
    const fetchMock = vi.fn(async () => new Response(new Uint8Array([1, 2, 3]), {
      headers: { 'Content-Type': 'image/png' },
    }));
    vi.stubGlobal('fetch', fetchMock);

    const uri = await logoDataUri(ICON);

    expect(fetchMock).toHaveBeenCalledWith(`https://api.example.test${ICON}`, { credentials: 'include' });
    expect(uri).toBe('data:image/png;base64,AQID');
  });
});
