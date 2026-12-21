import { describe, expect, it, vi } from 'vitest';

vi.mock('@/stores/auth', () => ({ authFetch: vi.fn() }));

import type { ArchiveJob } from './archive-jobs';
import { prepareArchiveView as view0 } from './prepare-archive-view';
import { testTranslator } from '@/i18n/testing';
import type { Text } from '@/i18n/message';

const t = testTranslator('en');
/** What a person reads, in English: a message of the catalog translated, the API's words as they are. */
const en = (text: Text | null | undefined) =>
  text == null ? text : typeof text === 'string' ? text : t(text.key as never, text.values as never);

/** The view as the dialog shows it, in English. */
const prepareArchiveView = (...args: Parameters<typeof view0>) => {
  const view = view0(...args);
  const shown: Record<string, unknown> = { ...view, title: en(view.title) };
  for (const key of ['description', 'detail', 'error'] as const) {
    if (key in view) shown[key] = en(view[key]);
  }
  return shown;
};

const GB = 1024 ** 3;

function job(fields: Partial<ArchiveJob> = {}): ArchiveJob {
  return {
    id: 'job-1',
    status: 'pending',
    scope: 'workspace',
    workspace_id: 'ws-1',
    path: 'naas_abi/workspace-drive/ws-1/reports',
    filename: 'reports.zip',
    file_count: 12_480,
    total_bytes: 3.2 * GB,
    done_files: 0,
    done_bytes: 0,
    archive_bytes: null,
    error_code: null,
    created_at: '2026-12-04T13:00:00Z',
    started_at: null,
    finished_at: null,
    expires_at: null,
    ...fields,
  };
}

describe('the Prepare archive dialog', () => {
  it('counts the folder first, and may be left at once', () => {
    expect(prepareArchiveView({ phase: 'asking' }, 'reports')).toEqual({
      title: 'Preparing archive',
      description: 'Counting the files of “reports”…',
      progress: {},
      tone: 'neutral',
      actions: ['background'],
    });
  });

  it('shows the folder being prepared, its progress, Cancel and Continue in the background', () => {
    const waiting = prepareArchiveView({ phase: 'job', job: job() }, 'reports');
    expect(waiting.title).toBe('Preparing archive: 12,480 files, 3.2 GB');
    expect(waiting.progress).toEqual({});
    expect(waiting.detail).toBe('Waiting for a free worker…');
    expect(waiting.actions).toEqual(['cancel', 'background']);

    const running = prepareArchiveView(
      { phase: 'job', job: job({ status: 'running', done_files: 6_000, done_bytes: 1.6 * GB }) },
      'reports',
    );
    expect(running.progress).toEqual({ value: 1.6 * GB, max: 3.2 * GB });
    expect(running.detail).toBe('6,000 of 12,480 files · 1.6 GB of 3.2 GB');
    expect(running.actions).toEqual(['cancel', 'background']);
  });

  it('offers the download once ready, with its size and expiry', () => {
    const view = prepareArchiveView(
      {
        phase: 'job',
        job: job({
          status: 'ready',
          archive_bytes: 1.2 * GB,
          finished_at: '2026-12-04T14:30:00Z',
          expires_at: '2026-12-05T14:30:00Z',
        }),
        error: 'The download was interrupted before it finished. Check your connection and try again.',
      },
      'reports',
      'UTC',
    );
    expect(view.title).toBe('Archive “reports.zip” is ready (1.2 GB)');
    expect(view.description).toBe('Available until 14:30 (24 h).');
    expect(view.actions).toEqual(['close', 'download']);
    expect(view.error).toMatch(/interrupted/);
  });

  it('says why it failed or was refused', () => {
    const failed = prepareArchiveView({ phase: 'job', job: job({ status: 'failed', error_code: 'interrupted' }) }, 'reports');
    expect(failed).toMatchObject({ tone: 'danger', actions: ['close'] });
    expect(failed.description).toMatch(/restarted/);
    const refused = prepareArchiveView({ phase: 'refused', message: 'Too large.' }, 'reports');
    expect(refused).toMatchObject({ title: 'The archive could not be prepared', description: 'Too large.', actions: ['close'] });
  });

  it('closes on a cancelled or expired archive', () => {
    expect(prepareArchiveView({ phase: 'job', job: job({ status: 'cancelled' }) }, 'r').title).toBe('Archive cancelled');
    expect(prepareArchiveView({ phase: 'job', job: job({ status: 'expired' }) }, 'r').title).toBe('Archive expired');
  });
});
