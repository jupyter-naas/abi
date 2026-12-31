'use client';

import { type ReactNode } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { GitBranch, RefreshCw } from 'lucide-react';
import { ApiStatusIndicator } from '@/components/shell/api-status-indicator';
import { useCodeStore } from '@/stores/code';
import { useFilesStore } from '@/stores/files';
import { usePlatformStatusStore } from '@/stores/platform-status';
import { useSlidesStore } from '@/stores/slides';
import { useWorkspaceStore } from '@/stores/workspace';
import { parseOfficeRoute } from '@/lib/office-route';
import { officeSurfaceFromPath } from '@/lib/pick-workspace-default-agent';
import { cn } from '@/lib/utils';
import { FOOTER_HEIGHT } from '@/lib/shell-columns';

/** Empty field glyph when a slot does not apply to the current surface. */
const NA = '\u2014';

function parseCodeRepoFromPath(pathname: string): string | null {
  const match = pathname.match(/\/code\/r\/([^/]+)\/([^/]+)/);
  if (!match) return null;
  return `${decodeURIComponent(match[1])}/${decodeURIComponent(match[2])}`;
}

function Slot({
  label,
  value,
  title,
  mono,
  leading,
}: {
  label: string;
  value: string;
  title?: string;
  mono?: boolean;
  leading?: ReactNode;
}) {
  const empty = value === NA;
  return (
    <span
      className="inline-flex min-w-0 max-w-[14rem] items-center gap-1.5"
      title={title ?? `${label}: ${value}`}
    >
      {leading}
      <span className="shrink-0 text-muted-foreground/70">{label}</span>
      <span
        // An identifier (a branch, a repository) reads left to right in every language.
        dir={mono ? 'ltr' : undefined}
        className={cn(
          'truncate',
          mono && 'font-mono',
          empty ? 'text-muted-foreground/60' : 'font-medium text-foreground/90',
        )}
      >
        {value}
      </span>
    </span>
  );
}

/**
 * Global platform status footer, mounted once by WorkspaceLayout spanning
 * the full app width (same glass chrome as TopNav) instead of once per
 * main column.
 * Left: Repo / Branch [/ dirty]
 * Right: Refresh + API health
 */
export function PlatformStatusFooter() {
  const t = useTranslations('shell.statusFooter');
  const tc = useTranslations('common');
  const text = useText();
  const pathname = usePathname() || '';
  const router = useRouter();
  const fetchWorkspaces = useWorkspaceStore((s) => s.fetchWorkspaces);

  const onRefresh = usePlatformStatusStore((s) => s.onRefresh);
  const refreshTitle = usePlatformStatusStore((s) => s.refreshTitle);
  const refreshing = usePlatformStatusStore((s) => s.refreshing);
  const repoOverride = usePlatformStatusStore((s) => s.repoOverride);
  const branchOverride = usePlatformStatusStore((s) => s.branchOverride);
  const dirtyOverride = usePlatformStatusStore((s) => s.dirtyOverride);

  const selectedRepoId = useCodeStore((s) => s.selectedRepoId);
  const codeBranch = useCodeStore((s) => s.activeBranch);
  const unsavedChanges = useFilesStore((s) => s.unsavedChanges);

  // An open deck's repository and branch, as the API names them (#2209).
  const deckRepo = useSlidesStore((s) => s.deckRepo);
  const selectedSlug = useSlidesStore((s) => s.selectedSlug);
  const deckDirty = useSlidesStore((s) => s.deckDirty);
  const requestDeckRefresh = useSlidesStore((s) => s.requestDeckRefresh);

  const isSlides = officeSurfaceFromPath(pathname).onSlides;
  const isOffice = parseOfficeRoute(pathname).kind !== null;
  const isCode = pathname.includes('/code');
  const pathRepo = parseCodeRepoFromPath(pathname);

  const repo = (() => {
    if (repoOverride) return repoOverride;
    if (isSlides) return deckRepo?.repoId ?? null;
    if (isCode) return pathRepo || selectedRepoId || null;
    return null;
  })();

  const branch = (() => {
    if (branchOverride) return branchOverride;
    if (isSlides) return deckRepo?.branch ?? null;
    if (isCode) return codeBranch;
    return null;
  })();

  const dirtyState = (() => {
    if (dirtyOverride !== null && dirtyOverride !== undefined) {
      return dirtyOverride;
    }
    if (isSlides && selectedSlug) return deckDirty;
    if (isCode) {
      return Object.values(unsavedChanges || {}).some(Boolean);
    }
    return null;
  })();

  const handleRefresh = () => {
    if (onRefresh) {
      onRefresh();
      return;
    }
    if (isSlides) {
      requestDeckRefresh(selectedSlug);
      return;
    }
    void fetchWorkspaces();
    router.refresh();
  };

  const dirtyTitle = (() => {
    if (dirtyState === null) return undefined;
    if (dirtyState) {
      if (isSlides) {
        return t('dirty.slidesBuffer');
      }
      return t('dirty.openFiles');
    }
    return t('dirty.none');
  })();

  return (
    <footer
      className={cn(
        'glass-nav-footer relative z-[200] flex shrink-0 items-center justify-between gap-3',
        'px-3 text-caption text-muted-foreground',
      )}
      style={{ height: FOOTER_HEIGHT }}
      data-platform-status-footer="true"
    >
      <div className="flex min-w-0 flex-1 items-center gap-2 overflow-hidden sm:gap-3">
        <Slot label={t('repo')} value={repo || NA} mono title={t('repoTitle')} />
        <span className="text-border/80" aria-hidden>
          /
        </span>
        <Slot
          label={t('branch')}
          value={branch || NA}
          mono
          title={t('branchTitle')}
          leading={
            branch ? <GitBranch size={11} className="shrink-0 opacity-70" /> : undefined
          }
        />
        {dirtyState !== null ? (
          <>
            <span className="text-border/80" aria-hidden>
              /
            </span>
            <span
              className={cn(
                'inline-flex shrink-0 items-center gap-1',
                dirtyState ? 'font-medium text-amber-600' : 'text-muted-foreground/80',
              )}
              title={dirtyTitle}
              data-dirty={dirtyState ? 'true' : 'false'}
            >
              {dirtyState ? (
                <>
                  <span aria-hidden>●</span>
                  <span>{t('unsavedChanges')}</span>
                </>
              ) : (
                <span>{tc('saved')}</span>
              )}
            </span>
          </>
        ) : null}
      </div>

      <div className="flex shrink-0 items-center gap-0.5">
        <button
          type="button"
          onClick={handleRefresh}
          disabled={refreshing}
          className={cn(
            'inline-flex items-center gap-1 rounded px-1.5 py-0.5 transition-colors',
            'hover:bg-muted hover:text-foreground',
            refreshing && 'opacity-60',
          )}
          title={text(refreshTitle)}
        >
          <RefreshCw size={11} className={cn(refreshing && 'animate-spin')} />
          <span className="hidden sm:inline">{tc('refresh')}</span>
        </button>
        <ApiStatusIndicator compact />
      </div>
    </footer>
  );
}
