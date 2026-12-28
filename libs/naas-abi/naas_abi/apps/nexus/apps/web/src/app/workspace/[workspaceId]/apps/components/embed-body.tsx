'use client';

import type { RefObject } from 'react';
import { useTranslations } from 'next-intl';
import { AlertTriangle, AppWindow, ExternalLink, RefreshCw } from 'lucide-react';
import { useText, type Text } from '@/i18n/message';
import { appIframeSandbox } from '@/lib/app-html';
import type { AppRecord } from './types';

const actionClass =
  'flex items-center gap-2 bg-workspace-accent px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-workspace-accent/90';

/**
 * The body of an opened app: its iframe, or the "Open" button of an app that opens in its
 * own tab (`open_in: new_tab`). The manifest says which: a page cannot tell a frame the site
 * refused from one that loaded.
 */
export function EmbedBody({
  record,
  embedUrl,
  error,
  onRetry,
  reloadKey,
  iframeRef,
}: {
  record: Pick<AppRecord, 'name' | 'url' | 'openIn'>;
  /** Where the app opens, its token included; null while it is asked for. */
  embedUrl: string | null;
  error: Text | null;
  onRetry: () => void;
  reloadKey: number;
  iframeRef: RefObject<HTMLIFrameElement | null>;
}) {
  const t = useTranslations('apps.embed');
  const tc = useTranslations('common');
  const text = useText();

  if (error) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-4 p-8 text-center">
        <AlertTriangle size={36} className="text-amber-500" />
        <div>
          <p className="font-semibold text-foreground">{t('errorTitle')}</p>
          <p className="mt-1 max-w-xs text-sm text-muted-foreground">{text(error)}</p>
        </div>
        <button type="button" onClick={onRetry} className={actionClass}>
          <RefreshCw size={14} />
          {tc('retry')}
        </button>
      </div>
    );
  }

  if (!embedUrl) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {t('preparing')}
      </div>
    );
  }

  if (record.openIn === 'new_tab') {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-4 p-8 text-center">
        <AppWindow size={36} className="text-muted-foreground" />
        <p className="font-semibold text-foreground">{t('opensInNewTab')}</p>
        <a href={embedUrl} target="_blank" rel="noopener noreferrer" className={actionClass}>
          <ExternalLink size={14} />
          {t('open', { name: record.name })}
        </a>
      </div>
    );
  }

  return (
    <iframe
      key={`${reloadKey}:${embedUrl}`}
      ref={iframeRef}
      src={embedUrl}
      title={record.name}
      className="h-full w-full border-0"
      sandbox={appIframeSandbox(record.url)}
      allow="fullscreen"
    />
  );
}
