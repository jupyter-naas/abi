/**
 * A deck's exports, made on the server (#2208): HTML, native PPTX and PDF from
 * deck.json and its theme, kept in the workspace Files under
 * `operations/slides/<deck>/` (the latest at the root, the previous versions in
 * `versions/<semver>/`). The browser only asks for one and downloads what was kept.
 *
 *   POST /api/slides/projects/{slug}/export?workspace_id=&format=   200, or 202 for a job
 *   GET  /api/slides/projects/{slug}/export/jobs/{job_id}?workspace_id=
 *   GET  /api/slides/projects/{slug}/exports/{file}?workspace_id=   the stored file
 */
import { slidesApiErrorMessage } from '@/lib/create-slides-project';
import { authFetch } from '@/stores/auth';

export type SlidesExportFormat = 'html' | 'pptx' | 'pdf';

export interface SlidesStoredExport {
  format: SlidesExportFormat;
  /** Path in the workspace drive: `operations/slides/<deck>/<deck>.<ext>`. */
  path: string;
  version: string;
  size: number;
  sha256: string;
  created_at: string;
  report_path?: string | null;
  /** The PPTX's parity check against the preview; null for HTML and PDF. */
  parity?: { passed: boolean | null; moved?: number; error?: string | null } | null;
}

interface ExportAnswer {
  status: 'ready' | 'running' | 'failed';
  format: SlidesExportFormat;
  job_id?: string | null;
  export?: SlidesStoredExport | null;
  error?: string | null;
}

/** Thrown when the server refuses the export; `status` is the HTTP status. */
export class SlidesExportError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

const POLL_MS = 1500;
const POLL_LIMIT = 400; // 10 minutes

/** The folder of a deck's exports in the workspace drive. */
export function slidesExportsFolder(slug: string): string {
  return `operations/slides/${slug}`;
}

/** Where the workspace Files page shows a deck's exports. */
export function slidesExportsFilesHref(workspaceId: string, slug: string): string {
  const query = new URLSearchParams({ source: 'workspace-files', path: slidesExportsFolder(slug) });
  return `/workspace/${encodeURIComponent(workspaceId)}/files?${query.toString()}`;
}

async function refused(res: Response): Promise<SlidesExportError> {
  const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
  return new SlidesExportError(slidesApiErrorMessage(body.detail, `Export failed (${res.status})`), res.status);
}

async function answer(res: Response): Promise<ExportAnswer> {
  if (!res.ok) throw await refused(res);
  return (await res.json()) as ExportAnswer;
}

/** Make the deck's export on the server and wait for it (a long deck runs as a job). */
export async function exportSlidesDeck(
  workspaceId: string,
  slug: string,
  format: SlidesExportFormat,
  { sleep = (ms: number) => new Promise<void>((done) => setTimeout(done, ms)) } = {},
): Promise<SlidesStoredExport> {
  const base = `/api/slides/projects/${encodeURIComponent(slug)}`;
  const query = new URLSearchParams({ workspace_id: workspaceId, format });
  let state = await answer(await authFetch(`${base}/export?${query.toString()}`, { method: 'POST' }));
  for (let tries = 0; state.status === 'running' && state.job_id && tries < POLL_LIMIT; tries += 1) {
    await sleep(POLL_MS);
    const jobQuery = new URLSearchParams({ workspace_id: workspaceId });
    state = await answer(
      await authFetch(`${base}/export/jobs/${encodeURIComponent(state.job_id)}?${jobQuery.toString()}`),
    );
  }
  if (state.status !== 'ready' || !state.export) {
    throw new SlidesExportError(state.error || `Export failed (${state.status})`, 500);
  }
  return state.export;
}

/** Download a stored export (`exportSlidesDeck`'s) from the workspace drive. */
export async function downloadSlidesExport(
  workspaceId: string,
  slug: string,
  stored: Pick<SlidesStoredExport, 'path'>,
): Promise<void> {
  const name = stored.path.split('/').pop() || `${slug}.pptx`;
  const query = new URLSearchParams({ workspace_id: workspaceId });
  const res = await authFetch(
    `/api/slides/projects/${encodeURIComponent(slug)}/exports/${encodeURIComponent(name)}?${query.toString()}`,
  );
  if (!res.ok) throw await refused(res);
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.rel = 'noopener';
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}
