import { authFetch, LONG_READ_TIMEOUT_MS } from '@/stores/auth';
import { sheetsApiErrorMessage } from '@/lib/create-sheets-project';

/** Download the live workbook as XLSX (formulas evaluated server-side). */
export async function downloadSheetsWorkbookXlsx(
  workspaceId: string,
  slug: string,
  filename?: string,
): Promise<void> {
  const q = new URLSearchParams({ workspace_id: workspaceId });
  // An export: a long read, under its own bound (#2065).
  const res = await authFetch(
    `/api/sheets/projects/${encodeURIComponent(slug)}/export/xlsx?${q}`,
    {},
    { timeoutMs: LONG_READ_TIMEOUT_MS },
  );
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(
      sheetsApiErrorMessage(detail?.detail, `XLSX export failed (${res.status})`),
    );
  }
  const blob = await res.blob();
  const name = filename || `${slug || 'workbook'}.xlsx`;
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  URL.revokeObjectURL(url);
}
