import { msg, UserError, type Message } from '@/i18n/message';

/** The formats a document, workbook or deck exports to; the same word in every language. */
export type OfficeExportFormat = 'PDF' | 'PPTX' | 'HTML' | 'XLSX';

/** The preview frame is not mounted yet: nothing to export from. */
export function exportNotReady(format: OfficeExportFormat): UserError {
  return new UserError(msg('documents.office.export.notReady', { format }));
}

/** The preview frame did not answer in time. */
export function exportTimedOut(format: OfficeExportFormat): UserError {
  return new UserError(msg('documents.office.export.timedOut', { format }));
}

/** The preview frame said the export failed: its own words when it gave some. */
export function exportFailed(format: OfficeExportFormat, detail?: string | null): Error {
  return detail ? new Error(detail) : new UserError(msg('documents.office.export.failed', { format }));
}

/**
 * What a page shows when an export throws: a message of the catalog as it is, else "PDF export
 * failed: <what the browser or the frame said>".
 */
export function officeExportError(error: unknown, format: OfficeExportFormat): Message {
  if (error instanceof UserError) return error.text;
  const detail = error instanceof Error ? error.message : '';
  return detail
    ? msg('documents.office.export.failedWithDetail', { format, detail })
    : msg('documents.office.export.failed', { format });
}
