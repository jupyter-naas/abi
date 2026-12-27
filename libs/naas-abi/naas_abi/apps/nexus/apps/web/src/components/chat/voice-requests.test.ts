import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// The real `authFetch`: what matters is what leaves the browser (#2334).
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.test' }));

const { useAuthStore } = await import('@/stores/auth');
const { requestSpeech, requestTranscription } = await import('./voice-requests');

describe('dictation and read aloud send the session', () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    fetchMock.mockReset();
    fetchMock.mockResolvedValue(new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    useAuthStore.setState({ csrfToken: 'csrf-123', isAuthenticated: true });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('posts the recording with the cookie and the CSRF token', async () => {
    const form = new FormData();
    form.append('audio', new Blob(['audio']), 'recording.webm');
    await requestTranscription(form);

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('https://api.test/api/transcribe');
    expect(init.method).toBe('POST');
    expect(init.credentials).toBe('include');
    expect(init.body).toBe(form);
    const headers = new Headers(init.headers);
    expect(headers.get('X-CSRF-Token')).toBe('csrf-123');
    // The browser writes it, with the boundary of the form.
    expect(headers.has('Content-Type')).toBe(false);
  });

  it('posts the text to read with the cookie and the CSRF token', async () => {
    await requestSpeech('hello');

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('https://api.test/api/speech');
    expect(init.method).toBe('POST');
    expect(init.credentials).toBe('include');
    expect(JSON.parse(init.body)).toEqual({ text: 'hello' });
    const headers = new Headers(init.headers);
    expect(headers.get('X-CSRF-Token')).toBe('csrf-123');
    expect(headers.get('Content-Type')).toBe('application/json');
  });
});
