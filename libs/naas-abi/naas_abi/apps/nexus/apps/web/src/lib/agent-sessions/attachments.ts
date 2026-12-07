/**
 * The files of the composer: a person pastes, drops or picks a file, it uploads at once
 * (`POST /api/agent-sessions/{id}/files`) and shows as a chip. Send gives the text and the
 * link of each ready file; the agent reads the files in its sandbox. No preview, no
 * download: a file goes to the sandbox only.
 */
import type { ContentBlock, ResourceLink } from './types';

/** The service's default `max_file_bytes`: a bigger file is refused before its upload. */
export const MAX_FILE_BYTES = 25 * 1024 * 1024;
/** The service's default `max_prompt_files`: the links of one prompt, at most. */
export const MAX_PROMPT_FILES = 10;

export type AttachmentStatus = 'uploading' | 'ready' | 'failed';

export interface Attachment {
  /** The chip's own id (a file has no id before its upload ends). */
  id: string;
  name: string;
  size: number;
  mimeType: string;
  status: AttachmentStatus;
  link: ResourceLink | null;
  error: string | null;
}

export type AttachmentAction =
  | { type: 'add'; attachments: Attachment[] }
  | { type: 'ready'; id: string; link: ResourceLink }
  | { type: 'failed'; id: string; error: string }
  | { type: 'remove'; id: string }
  /** The chips of a sent message go; one added while it was sent stays. */
  | { type: 'sent'; ids: string[] }
  | { type: 'clear' };

export function attachmentsReducer(state: Attachment[], action: AttachmentAction): Attachment[] {
  switch (action.type) {
    case 'add':
      return [...state, ...action.attachments];
    case 'ready':
      return state.map((a) =>
        a.id === action.id && a.status === 'uploading'
          ? { ...a, status: 'ready', link: action.link, name: action.link.name, error: null }
          : a,
      );
    case 'failed':
      return state.map((a) => (a.id === action.id && a.status === 'uploading' ? { ...a, status: 'failed', error: action.error } : a));
    case 'remove':
      return state.filter((a) => a.id !== action.id);
    case 'sent': {
      const sent = new Set(action.ids);
      return state.filter((a) => !sent.has(a.id));
    }
    case 'clear':
      return [];
  }
}

let nextId = 0;

export function newAttachment(file: File): Attachment {
  nextId += 1;
  return {
    id: `file-${nextId}`,
    name: file.name || 'file',
    size: file.size,
    mimeType: file.type,
    status: 'uploading',
    link: null,
    error: null,
  };
}

/** The files of a paste: only files, never the pasted text (that goes into the textarea). */
export function filesOfPaste(data: Pick<DataTransfer, 'files'> | null): File[] {
  if (!data || !data.files) return [];
  return Array.from(data.files);
}

/** The files a person may add now, and the names of those refused for their size or count.
 *  A failed chip takes no room: only an uploading or a ready one goes with the message. */
export function admit(files: File[], current: Attachment[], maxBytes = MAX_FILE_BYTES, maxFiles = MAX_PROMPT_FILES) {
  const accepted: File[] = [];
  const tooBig: string[] = [];
  const tooMany: string[] = [];
  let room = maxFiles - current.filter((a) => a.status !== 'failed').length;
  for (const file of files) {
    if (file.size > maxBytes) tooBig.push(file.name || 'file');
    else if (room <= 0) tooMany.push(file.name || 'file');
    else {
      accepted.push(file);
      room -= 1;
    }
  }
  return { accepted, tooBig, tooMany };
}

export const uploading = (attachments: Attachment[]) => attachments.some((a) => a.status === 'uploading');

/** The ids of the chips whose link goes with a message. */
export const readyIds = (attachments: Attachment[]) => attachments.filter((a) => a.status === 'ready' && a.link).map((a) => a.id);

/** The content of a prompt: the text, then the link of each ready file. */
export function promptContent(text: string, attachments: Attachment[]): string | ContentBlock[] {
  const links = attachments.flatMap((a) => (a.status === 'ready' && a.link ? [a.link] : []));
  const trimmed = text.trim();
  if (links.length === 0) return trimmed;
  return trimmed ? [{ type: 'text', text: trimmed }, ...links] : links;
}

/** Send is on with text or a ready file, and off while a file uploads. */
export function canSend(text: string, attachments: Attachment[]): boolean {
  if (uploading(attachments)) return false;
  return text.trim().length > 0 || attachments.some((a) => a.status === 'ready');
}

export function formatBytes(size: number | null | undefined): string {
  if (size === null || size === undefined || !Number.isFinite(size) || size < 0) return '';
  if (size < 1024) return `${size} B`;
  const units = ['KB', 'MB', 'GB'];
  let value = size / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${units[unit]}`;
}

/** The kind of a file, for its icon. */
export function fileKind(mimeType: string | null | undefined, name: string): 'image' | 'text' | 'other' {
  const type = (mimeType ?? '').toLowerCase();
  if (type.startsWith('image/')) return 'image';
  if (type.startsWith('text/') || type === 'application/pdf' || type === 'application/json') return 'text';
  if (/\.(md|txt|csv|json|pdf|log|ya?ml)$/i.test(name)) return 'text';
  return 'other';
}
