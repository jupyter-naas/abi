'use client';

/**
 * A file of a session as a chip: its type icon, its name and its size. In the composer it
 * also shows its upload (a spinner), a failure (its message) and Remove.
 */
import { AlertCircle, File as FileIcon, FileImage, FileText, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Spinner } from '@/components/ui/spinner';
import { fileKind, formatBytes, type AttachmentStatus } from '@/lib/agent-sessions/attachments';

const ICONS = { image: FileImage, text: FileText, other: FileIcon } as const;

export function FileChip({
  name,
  size,
  mimeType,
  status = 'ready',
  error,
  onRemove,
}: {
  name: string;
  size?: number | null;
  mimeType?: string | null;
  status?: AttachmentStatus;
  error?: string | null;
  onRemove?: () => void;
}) {
  const t = useTranslations('agentSessions.file');
  const Icon = ICONS[fileKind(mimeType, name)];
  const sizeText = formatBytes(size);
  return (
    <span className="agent-session-file" data-status={status} data-testid="agent-session-file" title={error ?? name}>
      {status === 'uploading' ? (
        <Spinner size={12} />
      ) : status === 'failed' ? (
        <AlertCircle size={14} aria-hidden="true" className="agent-session-file-alert" />
      ) : (
        <Icon size={14} aria-hidden="true" />
      )}
      <span className="agent-session-file-name">{name}</span>
      {sizeText && <span className="agent-session-file-size">{sizeText}</span>}
      {status === 'uploading' && <span className="sr-only">{t('uploading')}</span>}
      {status === 'failed' && error && <span className="agent-session-file-error">{error}</span>}
      {onRemove && status !== 'uploading' && (
        <Button
          size="icon"
          variant="ghost"
          className="agent-session-file-remove"
          aria-label={t('remove', { name })}
          onClick={onRemove}
          data-testid="agent-session-file-remove"
        >
          <X size={12} aria-hidden="true" />
        </Button>
      )}
    </span>
  );
}
