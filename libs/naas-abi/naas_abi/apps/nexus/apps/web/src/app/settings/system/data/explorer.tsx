'use client';

/**
 * One kernel service's data, browsable and editable by platform super admins: a
 * Platform Settings page per service (lib/service-pages.ts). Service-specific
 * rendering lives in ``services/``; changes are confirmed by typing the id and
 * audited by the API before they happen.
 */
import './data.css';

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import * as Tooltip from '@radix-ui/react-tooltip';
import { useTranslations } from 'next-intl';
import { translate, useText } from '@/i18n/message';
import { servicePagePath } from '../../lib/service-pages';
import { SystemFrame } from '../system-frame';
import { createDataApi, type DataApi, type Failure } from './data-api';
import { childId, decodeLocation, encodeLocation } from './data-model';
import { dm } from './data-text';
import type { ResourceEntry } from './data-types';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { CreateDialog, DeleteDialog, EditorDialog, type EditorRequest } from './dialogs';
import { Inspector } from './inspector';
import { RecentChanges } from './recent';
import { ShortcutsSheet } from './shortcuts';
import { Browser, ServiceHeader, Toolbar } from './browser';
import { useServiceView } from './services/registry';
import type { ServiceView } from './services/types';
import { useExplorer } from './use-explorer';

const WIDTH_KEY = 'nexus-data-inspector-width';
const MIN_WIDTH = 340;
const MAX_WIDTH = 860;

/** The width the user chose, or null to use the service's default. */
function readWidth(): number | null {
  try {
    const stored = Number(window.localStorage.getItem(WIDTH_KEY));
    if (stored >= MIN_WIDTH && stored <= MAX_WIDTH) return stored;
  } catch {
    // Storage may be unavailable (private mode): use the default.
  }
  return null;
}

function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

function typing(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const el = target;
  return (
    el.isContentEditable ||
    ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName) ||
    Boolean(el.closest('.monaco-editor, [role="dialog"]'))
  );
}

type DataExplorerProps = {
  /** The service's name in the data API. */
  service: string;
  api?: DataApi;
  nonce?: number;
  save?: (blob: Blob, name: string) => void;
};

/** The service's page once its view's code is loaded (it loads on first open). */
export function DataExplorer(props: DataExplorerProps) {
  const t = useTranslations('settings.platform.system.data.explorer');
  const { view, failed } = useServiceView(props.service);
  if (failed) {
    return (
      <Notice tone="error" className="m-6">
        {t('loadFailed')}
      </Notice>
    );
  }
  if (!view) return <Loading />;
  return <ServiceExplorer {...props} view={view} />;
}

function ServiceExplorer({
  service,
  view,
  api: injected,
  nonce = 0,
  save = saveBlob,
}: DataExplorerProps & { view: ServiceView }) {
  const t = useTranslations('settings.platform.system.data.explorer');
  const tc = useTranslations('common');
  const text = useText();
  const api = useMemo(() => injected ?? createDataApi(), [injected]);
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const initial = useMemo(() => decodeLocation(new URLSearchParams(params.toString())), []); // eslint-disable-line react-hooks/exhaustive-deps
  const x = useExplorer(api, service, initial, nonce);
  const searchRef = useRef<HTMLInputElement>(null);
  const [chosenWidth, setWidth] = useState<number | null>(null);
  const [editor, setEditor] = useState<EditorRequest | null>(null);
  const [creating, setCreating] = useState(false);
  const [deleting, setDeleting] = useState<ResourceEntry | null>(null);
  const [recent, setRecent] = useState(false);
  const [shortcuts, setShortcuts] = useState(false);

  useEffect(() => setWidth(readWidth()), []);
  const resize = useCallback((next: number) => {
    const clamped = Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, next));
    setWidth(clamped);
    try {
      window.localStorage.setItem(WIDTH_KEY, String(clamped));
    } catch {
      // Not persisted: fine.
    }
  }, []);

  const depth = x.path.length - 1;
  const level = useMemo(
    () => (view.level ? view.level(depth, x.parent, x.entries ?? undefined) : {}),
    [view, depth, x.parent, x.entries],
  );
  const noun = level.noun ?? view.noun;
  const createHere = view.canCreate?.(depth, x.parent) ?? true;
  const createBlocked = createHere === true || createHere === false ? null : createHere;
  const canCreate = Boolean(x.service?.capabilities.create) && createHere === true;
  const viewLabel = text(view.label);
  const parentLabel = x.path.length > 1 ? x.path[x.path.length - 1].label : viewLabel;
  const itemId = x.detail?.entry.id ?? null;

  // Keep the location in the URL so a refresh or a shared link lands in the same place.
  useEffect(() => {
    const next = encodeLocation({ path: x.path, item: itemId }, new URLSearchParams(params.toString()));
    if (next.toString() !== params.toString()) {
      const query = next.toString();
      router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
    }
  }, [x.path, itemId]); // eslint-disable-line react-hooks/exhaustive-deps

  const notify = useCallback(
    (failure: Failure) =>
      toast({ tone: 'error', title: failure.source === 'audit' ? t('auditUnavailable') : tc('somethingWentWrong'), detail: failure.reason }),
    [t, tc],
  );

  const activate = (entry: ResourceEntry) => {
    if (entry.kind === 'container') x.open({ id: entry.id, label: entry.name });
    else void x.openItem(entry.id);
  };

  const startCreate = () => {
    if (!canCreate) return;
    if (view.create) setCreating(true);
    else setEditor({ mode: 'create', parent: x.parent, parentLabel, initial: view.editor?.template?.(x.parent) ?? '' });
  };

  const startEdit = async () => {
    if (!x.detail || !x.detail.entry.actions.includes('write')) return;
    let initial = '';
    const content = x.detail.content;
    if (content?.encoding === 'text' && !content.truncated) initial = content.text ?? '';
    else if (content?.encoding === 'masked' || content?.truncated) {
      const full = await x.download(x.detail.entry.id);
      if (full.ok) initial = await full.data.text();
    }
    setEditor({ mode: 'edit', parent: x.parent, parentLabel, entry: x.detail.entry, initial });
  };

  const download = async (id: string, name: string) => {
    const result = await x.download(id);
    if (result.ok) save(result.data, name);
    else notify(result);
  };

  const upload = async (files: File[]) => {
    let done = 0;
    for (const file of files) {
      const name = view.dropName ? view.dropName(file) : file.name;
      if (!name) {
        toast({ tone: 'error', title: t('notUploaded', { name: file.name }), detail: view.dropHint ? translate(view.dropHint) : undefined });
        continue;
      }
      const result = await x.write(childId(x.parent, name), file);
      if (result.ok) done += 1;
      else if (result.status === 409) toast({ tone: 'error', title: t('alreadyExists', { name: file.name }), detail: t('alreadyExistsHint') });
      else notify(result);
    }
    if (done) toast({ tone: 'success', title: t('uploaded', { count: done }), detail: t('uploadedTo', { parent: parentLabel }) });
  };

  // Keyboard: / search · j k ↑ ↓ move · Enter open · Esc close · ⌫ up · n new · e edit · d download · r refresh · ⌘⌫ delete
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (typing(event.target) || editor || creating || deleting || recent || shortcuts) return;
      const list = x.entries ?? [];
      const index = list.findIndex((e) => e.id === x.selected);
      const move = (step: number) => {
        if (!list.length) return;
        const next = list[Math.min(list.length - 1, Math.max(0, index + step))];
        x.select(next.id);
        document.querySelector<HTMLElement>(`[data-entry="${CSS.escape(next.id)}"]`)?.scrollIntoView?.({ block: 'nearest' });
        if (next.kind === 'item' && x.detail) void x.openItem(next.id);
      };
      if (event.key === '?') {
        setShortcuts(true);
      } else if (event.key === '/') {
        event.preventDefault();
        searchRef.current?.focus();
      } else if (event.key === 'ArrowDown' || event.key === 'j') {
        event.preventDefault();
        move(index < 0 ? 0 : 1);
      } else if (event.key === 'ArrowUp' || event.key === 'k') {
        event.preventDefault();
        move(-1);
      } else if (event.key === 'Enter' && index >= 0) {
        activate(list[index]);
      } else if (event.key === 'Escape') {
        if (x.detail || x.detailFailure) x.closeItem();
        else x.select(null);
      } else if (event.key === 'Backspace' && (event.metaKey || event.ctrlKey)) {
        if (x.detail?.entry.actions.includes('delete')) setDeleting(x.detail.entry);
      } else if (event.key === 'Backspace') {
        x.up();
      } else if (event.key === 'n' && canCreate) {
        startCreate();
      } else if (event.key === 'e' && x.detail) {
        void startEdit();
      } else if (event.key === 'd' && x.detail?.entry.actions.includes('download')) {
        void download(x.detail.entry.id, x.detail.entry.name);
      } else if (event.key === 'r') {
        x.refresh();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  const frame = (body: ReactNode) => (
    <SystemFrame title={viewLabel} subtitle={text(view.description)} flush>
      {body}
    </SystemFrame>
  );

  if (x.servicesFailure) {
    return frame(
      <div className="data-explorer-state">
        <Notice tone="error">{x.servicesFailure.reason}</Notice>
      </div>,
    );
  }
  if (!x.services) {
    return frame(<Loading />);
  }
  if (!x.service || !x.service.available) {
    return frame(
      <div className="data-explorer">
        <EmptyState
          className="flex-1"
          icon={<view.icon size={22} strokeWidth={1.5} />}
          title={x.service ? t('serviceOff', { service: viewLabel }) : t('noService', { service: viewLabel.toLowerCase() })}
          description={x.service?.reason || null}
        />
      </div>,
    );
  }

  const showInspector = Boolean(x.detail || x.detailLoading || x.detailFailure);

  return frame(
    <Tooltip.Provider>
      <div className="data-explorer">
        <section className="data-main" data-service={x.service.name} aria-label={viewLabel}>
          <ServiceHeader
            view={view}
            info={x.service}
            count={x.entries ? x.loadedCount : null}
            more={x.hasMore}
            noun={noun}
            onCreate={canCreate ? startCreate : undefined}
            createBlocked={x.service.capabilities.create ? createBlocked : null}
            onRefresh={x.refresh}
            onRecent={() => setRecent(true)}
            onShortcuts={() => setShortcuts(true)}
          />
          <Toolbar
            rootLabel={viewLabel}
            path={x.path}
            onCrumb={x.open}
            onUp={x.up}
            search={x.search}
            onSearch={x.setSearch}
            searchRef={searchRef}
            placeholder={t(x.service.capabilities.search ? 'searchNoun' : 'filterNoun', { many: text(noun.many) })}
          />
          <Browser
            view={view}
            level={level}
            entries={x.entries}
            failure={x.listFailure}
            listable={x.listable}
            parent={x.parent}
            search={x.search}
            selected={x.selected}
            hasMore={x.hasMore}
            loadingMore={x.loadingMore}
            canCreate={canCreate}
            onActivate={activate}
            onDelete={setDeleting}
            onLookup={(id) => void x.openItem(id)}
            onLoadMore={x.loadMore}
            onCreate={canCreate ? startCreate : undefined}
            onDrop={view.acceptsDrops ? (files) => void upload(files) : undefined}
          />
        </section>
        {showInspector && (
          <Inspector
            view={view}
            detail={x.detail}
            loading={x.detailLoading}
            failure={x.detailFailure}
            revealedUntil={x.revealedUntil}
            revealing={x.revealing}
            width={chosenWidth ?? view.inspectorWidth ?? 460}
            onResize={resize}
            onClose={x.closeItem}
            onReveal={async () => {
              const failure = await x.reveal(view.revealSeconds ?? 30);
              if (failure) notify(failure);
            }}
            onHide={x.hide}
            onDownload={() => x.detail && void download(x.detail.entry.id, x.detail.entry.name)}
            onEdit={() => void startEdit()}
            onDelete={() => x.detail && setDeleting(x.detail.entry)}
            loadHistory={() => x.history(x.detail?.entry.id ?? '')}
            previewContext={{
              download: async () => {
                if (!x.detail) return null;
                const result = await x.download(x.detail.entry.id);
                return result.ok ? result.data : null;
              },
              reveal: async () => {
                const failure = await x.reveal(view.revealSeconds ?? 30);
                if (failure) notify(failure);
              },
              revealing: x.revealing,
              open: (id) => void x.openItem(id),
            }}
          />
        )}
        {editor && (
          <EditorDialog
            request={editor}
            view={view}
            writeFormat={x.service.capabilities.write_format}
            expiry={Boolean(x.service.capabilities.expiry)}
            onClose={() => setEditor(null)}
            onSave={async (id, body, confirm, options) => {
              const result = await x.write(id, body, confirm, options);
              if (result.ok) {
                setEditor(null);
                toast({
                  tone: 'success',
                  title: editor.mode === 'edit' ? tc('saved') : t('created', { name: result.data.name }),
                  detail: t('recorded'),
                });
              }
              return result;
            }}
          />
        )}
        {creating && (
          <CreateDialog
            view={view}
            parent={x.parent}
            parentLabel={parentLabel}
            onClose={() => setCreating(false)}
            onSave={async (id, body) => {
              const result = await x.write(id, body);
              if (result.ok) {
                setCreating(false);
                toast({
                  tone: 'success',
                  title: view.createLabel
                    ? t('createdWith', { label: text(view.createLabel), name: result.data.name })
                    : t('created', { name: result.data.name }),
                  detail: t('recorded'),
                });
              }
              return result;
            }}
          />
        )}
        {deleting && (
          <DeleteDialog
            entry={deleting}
            noun={text(
              (view.nounFor?.(deleting, depth) ??
                (deleting.kind === 'container' ? { one: dm('nouns.container.one'), many: dm('nouns.container.many') } : view.noun)).one,
            )}
            verb={view.deleteVerb ?? 'delete'}
            warning={view.deleteWarning ? text(view.deleteWarning(deleting)) : undefined}
            onClose={() => setDeleting(null)}
            onConfirm={async (typed) => {
              const result = await x.remove(deleting.id, typed);
              if (!result.ok) return result;
              toast({
                tone: 'success',
                title: t('deleted', { verb: view.deleteVerb ?? 'delete', name: deleting.name }),
                detail: t('recorded'),
              });
              setDeleting(null);
              return null;
            }}
          />
        )}
        {recent && (
          <RecentChanges
            api={api}
            onClose={() => setRecent(false)}
            onOpen={(other, id) => {
              setRecent(false);
              if (other === service) x.goTo(id);
              else router.push(id ? `${servicePagePath(other)}?item=${encodeURIComponent(id)}` : servicePagePath(other));
            }}
          />
        )}
        {shortcuts && <ShortcutsSheet onClose={() => setShortcuts(false)} />}
      </div>
    </Tooltip.Provider>,
  );
}
