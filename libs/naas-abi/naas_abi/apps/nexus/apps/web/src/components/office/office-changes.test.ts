import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { applyDocumentCommands, deleteSection } from '@/components/documents/documents-outline';
import { deleteWorkbookTab } from '@/components/sheets/sheets-outline';
import { OfficeConflictError } from '@/lib/office-revision';
import { authFetch } from '@/stores/auth';

vi.mock('@/stores/auth', async (original) => ({
  ...(await original<typeof import('@/stores/auth')>()),
  authFetch: vi.fn(),
}));

const answer = (status: number, body: unknown) =>
  vi.mocked(authFetch).mockResolvedValue(new Response(JSON.stringify(body), { status }));

beforeEach(() => vi.mocked(authFetch).mockReset());
afterEach(() => vi.restoreAllMocks());

describe.each([
  ['a section', () => deleteSection('ws', 'one', 'c1', 0)],
  ['a document command', () => applyDocumentCommands('ws', 'one', 'c1', [])],
  ['a tab', () => deleteWorkbookTab('ws', 'one', 'c1', 0)],
])('a change to %s made by the server', (_what, change) => {
  it('names the revision on screen and gives back the new one', async () => {
    answer(200, { ok: true, commit_sha: 'c2', html: '<p>' });
    await expect(change()).resolves.toMatchObject({ commit_sha: 'c2' });
    const [, init] = vi.mocked(authFetch).mock.calls[0];
    expect(JSON.parse(String(init?.body))).toMatchObject({ workspace_id: 'ws', base: 'c1' });
  });

  it('tells a conflict from any other refusal', async () => {
    answer(409, { detail: { conflict: true, base: 'c3', message: 'changed' } });
    await expect(change()).rejects.toMatchObject({ current: 'c3' });
    answer(409, { detail: 'busy' });
    await expect(change()).rejects.not.toBeInstanceOf(OfficeConflictError);
  });
});
