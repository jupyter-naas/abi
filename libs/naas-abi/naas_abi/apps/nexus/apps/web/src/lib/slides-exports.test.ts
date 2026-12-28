import { afterEach, describe, expect, it, vi } from 'vitest';

const authFetch = vi.fn();
vi.mock('@/stores/auth', async (original) => ({
  ...(await original<typeof import('@/stores/auth')>()),
  authFetch: (...args: unknown[]) => authFetch(...args),
}));

import { exportSlidesDeck, SlidesExportError, slidesExportsFilesHref } from './slides-exports';

const stored = {
  format: 'pptx',
  path: 'operations/slides/board/board.pptx',
  version: '1.0.0',
  size: 10,
  sha256: 'x',
  created_at: '2026-12-23T10:00:00Z',
  parity: { passed: true },
};

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

afterEach(() => authFetch.mockReset());

describe('exportSlidesDeck', () => {
  it('asks the server for the export and returns what it kept', async () => {
    authFetch.mockResolvedValueOnce(json(200, { status: 'ready', format: 'pptx', export: stored }));
    await expect(exportSlidesDeck('ws-1', 'board', 'pptx')).resolves.toEqual(stored);
    expect(authFetch.mock.calls[0][0]).toBe('/api/slides/projects/board/export?workspace_id=ws-1&format=pptx');
    expect(authFetch.mock.calls[0][1]).toEqual({ method: 'POST' });
  });

  it('waits for a long deck’s job', async () => {
    authFetch
      .mockResolvedValueOnce(json(202, { status: 'running', format: 'pdf', job_id: 'j1' }))
      .mockResolvedValueOnce(json(200, { status: 'running', format: 'pdf', job_id: 'j1' }))
      .mockResolvedValueOnce(json(200, { status: 'ready', format: 'pdf', job_id: 'j1', export: stored }));
    const sleep = vi.fn(async () => {});
    await expect(exportSlidesDeck('ws-1', 'board', 'pdf', { sleep })).resolves.toEqual(stored);
    expect(sleep).toHaveBeenCalledTimes(2);
    expect(authFetch.mock.calls[1][0]).toBe('/api/slides/projects/board/export/jobs/j1?workspace_id=ws-1');
  });

  it('carries the server’s refusal', async () => {
    authFetch.mockResolvedValueOnce(json(409, { detail: 'This deck was made before layouts: it exports to HTML only.' }));
    const error = await exportSlidesDeck('ws-1', 'old', 'pptx').catch((e: unknown) => e);
    expect(error).toBeInstanceOf(SlidesExportError);
    expect((error as SlidesExportError).status).toBe(409);
    expect((error as Error).message).toContain('HTML only');
  });
});

describe('slidesExportsFilesHref', () => {
  it('opens the deck’s exports folder in the workspace Files', () => {
    expect(slidesExportsFilesHref('ws-1', 'board')).toBe(
      '/workspace/ws-1/files?source=workspace-files&path=operations%2Fslides%2Fboard',
    );
  });
});
