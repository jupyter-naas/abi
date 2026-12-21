/**
 * Client-side chat transcript export for the Nexus AI pane (and any chrome
 * that already holds conversation messages in the workspace store).
 *
 * Prefer this over the server /export endpoint for the pane: drafts may not be
 * persisted yet, and the store already has the live user/assistant turns.
 *
 * Headings are written in the page's language (`chat.transcript`); the messages as they are.
 */

import { msg, translate, type MessageKey, type MessageValues } from '@/i18n/message';

export type TranscriptFormat = 'md' | 'txt';

/** A heading of the transcript: `chat.transcript.<key>` with its values. */
export type TranscriptLabel = (key: TranscriptLabelKey, values?: MessageValues) => string;

export type TranscriptLabelKey =
  | 'untitled'
  | 'user'
  | 'assistant'
  | 'assistantNamed'
  | 'md.conversationId'
  | 'md.exported'
  | 'md.workspace'
  | 'md.messages'
  | 'txt.conversation'
  | 'txt.id'
  | 'txt.exported'
  | 'txt.workspace'
  | 'txt.messages'
  | 'txt.timestamp'
  | 'txt.user'
  | 'txt.assistant'
  | 'txt.assistantNamed';

/** The page's catalog (the chat namespace is on every workspace page). */
const pageLabel: TranscriptLabel = (key, values) =>
  translate(msg(`chat.transcript.${key}` as MessageKey, values));

export interface TranscriptMessage {
  role: 'user' | 'assistant' | 'system';
  content: string;
  agent?: string;
  timestamp?: Date | string;
}

export interface TranscriptConversation {
  id: string;
  title: string;
  messages: TranscriptMessage[];
  workspaceId?: string;
}

function iso(value: Date | string | undefined): string {
  if (!value) return '';
  if (value instanceof Date) return value.toISOString();
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toISOString();
}

function visibleMessages(messages: TranscriptMessage[]): TranscriptMessage[] {
  return messages.filter((m) => m.role === 'user' || m.role === 'assistant');
}

function roleHeading(message: TranscriptMessage, format: TranscriptFormat, label: TranscriptLabel): string {
  const agent = message.agent?.trim();
  if (format === 'md') {
    if (message.role === 'user') return `## ${label('user')}`;
    return `## ${agent ? label('assistantNamed', { agent }) : label('assistant')}`;
  }
  if (message.role === 'user') return label('txt.user');
  return agent ? label('txt.assistantNamed', { agent }) : label('txt.assistant');
}

/** Markdown transcript of user/assistant turns. */
export function formatTranscriptMarkdown(
  conversation: TranscriptConversation,
  label: TranscriptLabel = pageLabel,
): string {
  const title = conversation.title?.trim() || label('untitled');
  const messages = visibleMessages(conversation.messages);
  const exportedAt = new Date().toISOString();

  let out = `# ${title}\n\n`;
  out += `${label('md.conversationId', { id: conversation.id })}  \n`;
  out += `${label('md.exported', { date: exportedAt })}  \n`;
  if (conversation.workspaceId) {
    out += `${label('md.workspace', { id: conversation.workspaceId })}  \n`;
  }
  out += `${label('md.messages', { count: messages.length })}\n\n`;
  out += '---\n\n';

  for (const message of messages) {
    out += `${roleHeading(message, 'md', label)}\n\n`;
    const when = iso(message.timestamp);
    if (when) out += `*${when}*\n\n`;
    out += `${message.content || ''}\n\n`;
    out += '---\n\n';
  }

  return out;
}

/** Plain-text transcript of user/assistant turns. */
export function formatTranscriptText(
  conversation: TranscriptConversation,
  label: TranscriptLabel = pageLabel,
): string {
  const title = conversation.title?.trim() || label('untitled');
  const messages = visibleMessages(conversation.messages);
  const exportedAt = new Date().toISOString();

  let out = `${label('txt.conversation', { title })}\n`;
  out += `${label('txt.id', { id: conversation.id })}\n`;
  out += `${label('txt.exported', { date: exportedAt })}\n`;
  if (conversation.workspaceId) {
    out += `${label('txt.workspace', { id: conversation.workspaceId })}\n`;
  }
  out += `${label('txt.messages', { count: messages.length })}\n`;
  out += `\n${'='.repeat(80)}\n\n`;

  for (const message of messages) {
    out += `${roleHeading(message, 'txt', label)}\n`;
    const when = iso(message.timestamp);
    if (when) out += `${label('txt.timestamp', { date: when })}\n`;
    out += `${message.content || ''}\n`;
    out += `\n${'-'.repeat(80)}\n\n`;
  }

  return out;
}

export function formatTranscript(
  conversation: TranscriptConversation,
  format: TranscriptFormat,
  label: TranscriptLabel = pageLabel,
): string {
  return format === 'txt'
    ? formatTranscriptText(conversation, label)
    : formatTranscriptMarkdown(conversation, label);
}

export function transcriptFilename(
  conversation: TranscriptConversation,
  format: TranscriptFormat
): string {
  const slug = (conversation.title?.trim() || 'conversation')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 48) || 'conversation';
  return `${slug}-${conversation.id}-${Date.now()}.${format}`;
}

/** Trigger a browser download for a text payload. */
export function downloadTextFile(
  filename: string,
  content: string,
  mimeType: string
): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

/** Format + download the current conversation transcript. */
export function downloadConversationTranscript(
  conversation: TranscriptConversation,
  format: TranscriptFormat = 'md'
): void {
  const content = formatTranscript(conversation, format);
  const mime = format === 'txt' ? 'text/plain;charset=utf-8' : 'text/markdown;charset=utf-8';
  downloadTextFile(transcriptFilename(conversation, format), content, mime);
}
