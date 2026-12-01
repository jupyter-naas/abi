import { describe, expect, it, vi } from 'vitest';

vi.mock('@/stores/auth', () => ({ authFetch: vi.fn() }));

import type { CategoryPreference } from './api';
import { CATEGORY_DESCRIPTIONS, isDirty, loadedForm, saveForm, toggled } from './preferences';

const CATEGORIES: CategoryPreference[] = [
  { id: 'needs_you', label: 'Needs you', wait: true, email: true, push: true },
  { id: 'agent_finished', label: 'Agent finished', wait: false, email: false, push: true },
  { id: 'mentions', label: 'Mentions', wait: false, email: true, push: false },
  { id: 'security', label: 'Security', wait: false, email: true, push: true },
];

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

describe('the preferences form', () => {
  it('keeps Save faded until a switch differs from what was loaded', () => {
    const form = loadedForm(CATEGORIES);
    expect(isDirty(form)).toBe(false);
    const changed = toggled(form, 'mentions', 'push');
    expect(isDirty(changed)).toBe(true);
    expect(changed.draft.find((c) => c.id === 'mentions')?.push).toBe(true);
    // Switched back: nothing to save again.
    expect(isDirty(toggled(changed, 'mentions', 'push'))).toBe(false);
  });

  it('saves the switches and keeps the answer as the saved state', async () => {
    const answer = CATEGORIES.map((c) => (c.id === 'mentions' ? { ...c, push: true, email: false } : c));
    const fetcher = vi.fn(async () => json({ categories: answer }));
    const form = toggled(loadedForm(CATEGORIES), 'mentions', 'push');

    const saved = await saveForm(form, fetcher);

    expect(fetcher).toHaveBeenCalledTimes(1);
    const [url, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/api/notifications/preferences');
    expect(init.method).toBe('PUT');
    expect(JSON.parse(String(init.body))).toEqual({
      categories: {
        needs_you: { email: true, push: true },
        agent_finished: { email: false, push: true },
        mentions: { email: true, push: true },
        security: { email: true, push: true },
      },
    });
    // The server's answer wins (it turned email off), and Save is faded again.
    expect(saved.saved).toEqual(answer);
    expect(saved.draft).toEqual(answer);
    expect(isDirty(saved)).toBe(false);
  });

  it('keeps the form when the save fails', async () => {
    const fetcher = vi.fn(async () => json({ detail: 'No.' }, 400));
    const form = toggled(loadedForm(CATEGORIES), 'security', 'email');
    await expect(saveForm(form, fetcher)).rejects.toThrow('No.');
    expect(isDirty(form)).toBe(true);
  });

  it('describes each category in one line', () => {
    expect(Object.keys(CATEGORY_DESCRIPTIONS).sort()).toEqual(['agent_finished', 'mentions', 'needs_you', 'security']);
  });
});
