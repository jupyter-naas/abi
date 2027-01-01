'use client';

/**
 * The message box of a session: text and files for the agent. It takes no message while the agent works
 * or waits for an answer, and says which of the two. Files are pasted, dropped or picked; each one
 * uploads at once into the session's sandbox and shows as a chip, and Send gives the text and the links
 * of the ready files. `stop` stands in the place of Send while a turn runs (on a phone): there is one Stop.
 */
import { useCallback, useEffect, useReducer, useRef, useState, type ReactNode } from 'react';
import { ArrowUp, Paperclip } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Field } from '@/components/ui/field';
import { Textarea } from '@/components/ui/input';
import { Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { isApiError, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import {
  admit,
  attachmentsReducer,
  canSend,
  filesOfPaste,
  formatBytes,
  MAX_FILE_BYTES,
  MAX_PROMPT_FILES,
  newAttachment,
  promptContent,
  readyIds,
  type Attachment,
  type AttachmentAction,
} from '@/lib/agent-sessions/attachments';
import type { ContentBlock } from '@/lib/agent-sessions/types';
import { FileChip } from './file-chip';

/** What became of a message: `refused` says what the person can correct in it. */
export type SendResult = { sent: true } | { sent: false; refused?: string };

export function SessionComposer({
  sessionId,
  api,
  off,
  placeholder,
  stop,
  onSend,
}: {
  sessionId: string;
  api: AgentSessionsApi;
  /** The agent takes no message now. */
  off: boolean;
  /** What to write here, or why nothing can be written now. */
  placeholder: string;
  stop?: ReactNode;
  onSend: (content: string | ContentBlock[]) => Promise<SendResult>;
}) {
  const t = useTranslations('agentSessions.view');
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [promptError, setPromptError] = useState<string | null>(null);
  const [files, dispatchToFiles] = useReducer(attachmentsReducer, []);
  // The chips as they are after every action, also those not rendered yet: two
  // adds before a render (a paste, then a drop) both count the first one.
  const filesNow = useRef<Attachment[]>([]);
  const dispatchFiles = useCallback((action: AttachmentAction) => {
    filesNow.current = attachmentsReducer(filesNow.current, action);
    dispatchToFiles(action);
  }, []);
  // No file while a message is sent or the box is off (set after each render, and at once
  // when a send starts).
  const filesBlocked = useRef(false);
  const [dragging, setDragging] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  useEffect(() => {
    filesBlocked.current = off || sending;
  }, [off, sending]);

  // -- files: each one uploads at once and shows as a chip ----------------------------------
  const addFiles = useCallback(
    (list: File[]) => {
      if (list.length === 0) return;
      if (filesBlocked.current) {
        toast({ tone: 'error', title: t('addWhenWaits') });
        return;
      }
      const { accepted, tooBig, tooMany } = admit(list, filesNow.current);
      if (tooBig.length > 0) {
        toast({
          tone: 'error',
          title: t('tooBig', { count: tooBig.length }),
          detail: t('tooBigDetail', { size: formatBytes(MAX_FILE_BYTES), names: tooBig.join(', ') }),
        });
      }
      if (tooMany.length > 0) {
        toast({ tone: 'error', title: t('tooMany', { max: MAX_PROMPT_FILES }), detail: tooMany.join(', ') });
      }
      const added = accepted.map((file) => ({ file, attachment: newAttachment(file) }));
      if (added.length === 0) return;
      dispatchFiles({ type: 'add', attachments: added.map((a) => a.attachment) });
      for (const { file, attachment } of added) {
        api.addFile(sessionId, file).then(
          (link) => dispatchFiles({ type: 'ready', id: attachment.id, link }),
          (err: unknown) =>
            dispatchFiles({
              type: 'failed',
              id: attachment.id,
              error: isApiError(err) ? err.message : t('fileNotAdded'),
            }),
        );
      }
    },
    [api, dispatchFiles, sessionId, t],
  );

  const send = async () => {
    const current = filesNow.current;
    if (sending || !canSend(text, current)) return;
    const content = promptContent(text, current);
    const sent = readyIds(current);
    filesBlocked.current = true;
    setSending(true);
    setPromptError(null);
    const result = await onSend(content);
    if (result.sent) {
      setText('');
      dispatchFiles({ type: 'sent', ids: sent });
    } else if (result.refused) {
      setPromptError(result.refused);
    }
    setSending(false);
  };

  return (
    <form
      className="agent-session-composer"
      data-off={off ? '' : undefined}
      data-dragging={dragging ? '' : undefined}
      onSubmit={(e) => {
        e.preventDefault();
        void send();
      }}
      onDragOver={(e) => {
        if (!Array.from(e.dataTransfer.types).includes('Files')) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'copy';
        setDragging(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
      }}
      onDrop={(e) => {
        setDragging(false);
        if (e.dataTransfer.files.length === 0) return;
        e.preventDefault();
        addFiles(Array.from(e.dataTransfer.files));
      }}
    >
      {files.length > 0 && (
        <div className="agent-session-files agent-session-composer-files" aria-label={t('filesToSend')} data-testid="agent-session-composer-files">
          {files.map((file) => (
            <FileChip
              key={file.id}
              name={file.name}
              size={file.size}
              mimeType={file.mimeType}
              status={file.status}
              error={file.error}
              onRemove={() => dispatchFiles({ type: 'remove', id: file.id })}
            />
          ))}
        </div>
      )}
      <Field label={<span className="sr-only">{t('message')}</span>} error={promptError ?? undefined} className="agent-session-composer-field">
        <Textarea
          aria-label={t('messageToAgent')}
          placeholder={placeholder}
          value={text}
          rows={2}
          disabled={off || sending}
          onChange={(e) => setText(e.target.value)}
          onPaste={(e) => {
            // A pasted file becomes a chip; pasted text stays text.
            const pasted = filesOfPaste(e.clipboardData);
            if (pasted.length === 0) return;
            e.preventDefault();
            addFiles(pasted);
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
              e.preventDefault();
              void send();
            }
          }}
          data-testid="agent-session-composer"
        />
      </Field>
      <div className="agent-session-composer-actions">
        <input
          ref={picker}
          type="file"
          multiple
          hidden
          data-testid="agent-session-file-input"
          onChange={(e) => {
            addFiles(Array.from(e.target.files ?? []));
            e.target.value = '';
          }}
        />
        <Button
          size="icon"
          variant="ghost"
          aria-label={t('addFiles')}
          title={t('addFilesHint')}
          disabled={off || sending}
          onClick={() => picker.current?.click()}
          data-testid="agent-session-attach"
        >
          <Paperclip size={16} aria-hidden="true" />
        </Button>
        <span className="agent-session-composer-hint">{!off && t('sendKeys')}</span>
        {stop ?? (
          <Button
            type="submit"
            size="icon"
            aria-label={t('send')}
            title={t('send')}
            disabled={off || sending || !canSend(text, files)}
            data-testid="agent-session-send"
          >
            {sending ? <Spinner size={14} /> : <ArrowUp size={16} aria-hidden="true" />}
          </Button>
        )}
      </div>
    </form>
  );
}
