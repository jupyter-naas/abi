'use client';

/** The middle pane: a service's header, path, search and its entries. */
import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react';
import {
  ChevronRight,
  CornerLeftUp,
  FileText,
  Folder,
  History,
  Keyboard,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  UploadCloud,
} from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useText, type Text } from '@/i18n/message';
import type { Failure } from './data-api';
import { childId, type Crumb } from './data-model';
import type { ResourceEntry, ResourceServiceInfo } from './data-types';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Input } from '@/components/ui/input';
import { DataCard } from '@/components/data-card';
import { Notice } from '@/components/ui/notice';
import { SearchBox } from '@/components/ui/search-box';
import { Loading } from '@/components/ui/spinner';
import { Hint } from './data-ui';
import { CopyButton } from '@/components/ui/copy-button';
import type { Column, Level, Noun, ServiceView } from './services/types';

/** The label of the create button: the view's own, else New <noun>. */
function useCreateLabel(view: ServiceView): string {
  const t = useTranslations('settings.platform.system.data.browser');
  const text = useText();
  return view.createLabel ? text(view.createLabel) : t('newNoun', { one: text(view.noun.one) });
}

function entryIcon(view: ServiceView, entry: ResourceEntry) {
  return view.entryIcon?.(entry) ?? (entry.kind === 'container' ? Folder : FileText);
}

/** The service's state and actions, under the page's title (which names the service). */
export function ServiceHeader({
  view,
  info,
  count,
  more,
  noun,
  onCreate,
  createBlocked,
  onRefresh,
  onRecent,
  onShortcuts,
}: {
  view: ServiceView;
  info: ResourceServiceInfo;
  count: number | null;
  more: boolean;
  noun: Noun;
  onCreate?: () => void;
  createBlocked?: Text | null;
  onRefresh: () => void;
  onRecent: () => void;
  onShortcuts: () => void;
}) {
  const t = useTranslations('settings.platform.system.data.browser');
  const tc = useTranslations('common');
  const text = useText();
  const createLabel = useCreateLabel(view);
  const caps = info.capabilities;
  return (
    <header className="data-service-header">
      <div className="data-service-heading">
        {view.readOnly && <Badge>{t('readOnly')}</Badge>}
        {caps.reveal && <Badge variant="warning">{t('masked')}</Badge>}
        {count !== null && (
          <span className="data-muted data-service-count">
            {t('count', { count, one: text(noun.one), many: text(noun.many), more: more ? 'true' : 'false' })}
          </span>
        )}
      </div>
      <div className="data-service-actions">
        <Button variant="secondary" size="sm" onClick={onRecent}>
          <History size={14} aria-hidden="true" /> {t('recentChanges')}
        </Button>
        <Hint label={t('shortcuts')} shortcut="?">
          <Button variant="secondary" size="icon" aria-label={t('shortcuts')} onClick={onShortcuts}>
            <Keyboard size={14} aria-hidden="true" />
          </Button>
        </Hint>
        <Hint label={tc('refresh')} shortcut="R">
          <Button variant="secondary" size="icon" aria-label={tc('refresh')} onClick={onRefresh}>
            <RefreshCw size={14} aria-hidden="true" />
          </Button>
        </Hint>
        {!onCreate && createBlocked && (
          <Hint label={createBlocked}>
            <span className="data-disabled-wrap">
              <Button size="sm" disabled>
                <Plus size={14} aria-hidden="true" /> {createLabel}
              </Button>
            </span>
          </Hint>
        )}
        {onCreate && (
          <Hint label={createLabel} shortcut="N">
            <Button size="sm" onClick={onCreate}>
              <Plus size={14} aria-hidden="true" /> {createLabel}
            </Button>
          </Hint>
        )}
      </div>
    </header>
  );
}

export function Toolbar({
  rootLabel,
  path,
  onCrumb,
  onUp,
  search,
  onSearch,
  searchRef,
  placeholder,
}: {
  rootLabel: string;
  path: Crumb[];
  onCrumb: (crumb: Crumb) => void;
  onUp: () => void;
  search: string;
  onSearch: (text: string) => void;
  searchRef: React.RefObject<HTMLInputElement | null>;
  placeholder: string;
}) {
  const t = useTranslations('settings.platform.system.data.browser');
  const tc = useTranslations('common');
  return (
    <div className="data-toolbar">
      {path.length > 1 && (
        <Hint label={t('upOneLevel')} shortcut="⌫">
          <Button variant="ghost" size="icon" aria-label={t('upOneLevel')} onClick={onUp}>
            <CornerLeftUp size={14} aria-hidden="true" />
          </Button>
        </Hint>
      )}
      <nav className="data-crumbs" aria-label={t('path')}>
        {path.map((c, i) => {
          const label = i === 0 ? rootLabel : c.label;
          return (
            <span key={c.id || 'root'} className="data-crumb">
              {i > 0 && <ChevronRight size={12} aria-hidden="true" className="data-crumb-sep" />}
              {i === path.length - 1 ? (
                <span dir="auto" className="data-crumb-current" aria-current="location" title={c.id || undefined}>
                  {label}
                </span>
              ) : (
                <button type="button" dir="auto" className="data-crumb-link" onClick={() => onCrumb(c)} title={c.id || undefined}>
                  {label}
                </button>
              )}
            </span>
          );
        })}
      </nav>
      <SearchBox
        ref={searchRef}
        size="sm"
        className="data-search"
        placeholder={placeholder}
        label={tc('search')}
        value={search}
        onChange={onSearch}
        onKeyDown={(e) => {
          if (e.key === 'Escape') e.currentTarget.blur();
        }}
      />
    </div>
  );
}

function NameCell({ view, entry }: { view: ServiceView; entry: ResourceEntry }) {
  const text = useText();
  const Icon = entryIcon(view, entry);
  const summary = view.summary ? view.summary(entry) : entry.attributes.summary;
  return (
    <span className="data-row-name">
      <span className={`data-row-icon${entry.kind === 'container' ? ' data-row-icon-container' : ''}`}>
        <Icon size={15} strokeWidth={1.75} aria-hidden="true" />
      </span>
      <span className="data-row-text">
        <span className="data-row-title">
          <span dir="auto" className="data-row-label" title={entry.id}>
            {text(view.title?.(entry)) || entry.name}
          </span>
          {view.badges && <span className="data-row-badges">{view.badges(entry)}</span>}
        </span>
        {summary && <span dir="auto" className="data-row-summary own-direction">{summary}</span>}
      </span>
    </span>
  );
}

function RowActions({ entry, onDelete }: { entry: ResourceEntry; onDelete: (entry: ResourceEntry) => void }) {
  const t = useTranslations('settings.platform.system.data.browser');
  const tCommon = useTranslations('common');
  return (
    <span className="data-row-actions hover-reveal" onClick={(e) => e.stopPropagation()}>
      <CopyButton value={entry.id} label={t('copyId')} />
      {entry.kind === 'container' && entry.actions.includes('delete') && (
        <Button
          variant="destructive-ghost"
          size="icon"
          className="h-7 w-7"
          aria-label={tCommon('deleteNamed', { name: entry.name })}
          title={tCommon('deleteNamed', { name: entry.name })}
          onClick={() => onDelete(entry)}
        >
          <Trash2 size={14} aria-hidden="true" />
        </Button>
      )}
    </span>
  );
}

function ListLayout({
  view,
  columns,
  entries,
  selected,
  groupBy,
  onActivate,
  onDelete,
}: {
  view: ServiceView;
  columns: Column[];
  groupBy?: (entry: ResourceEntry) => Text;
  entries: ResourceEntry[];
  selected: string | null;
  onActivate: (entry: ResourceEntry) => void;
  onDelete: (entry: ResourceEntry) => void;
}) {
  const t = useTranslations('settings.platform.system.data.browser');
  const tc = useTranslations('common');
  const text = useText();
  const groupOf = (entry: ResourceEntry) => (groupBy ? text(groupBy(entry)) : undefined);
  // The name always keeps room; extra columns scroll sideways in a narrow pane.
  const template = ['minmax(200px, 1fr)', ...columns.map((c) => c.width), '64px'].join(' ');
  return (
    <div className="data-list" role="listbox" aria-label={t('entries')} style={{ ['--data-cols' as string]: template }}>
      <div className="data-list-head" aria-hidden="true">
        <span>{tc('name')}</span>
        {columns.map((c) => (
          <span key={c.id} className={c.align === 'end' ? 'data-align-end' : undefined}>
            {text(c.label)}
          </span>
        ))}
        <span />
      </div>
      {entries.map((entry, i) => {
        const group = groupOf(entry);
        const newGroup = group !== undefined && (i === 0 || groupOf(entries[i - 1]) !== group);
        return (
          <Fragment key={entry.id}>
            {newGroup && (
              <div className="data-list-group" role="presentation">
                {group}
              </div>
            )}
            <div
              role="option"
              aria-selected={selected === entry.id}
              tabIndex={-1}
              data-entry={entry.id}
              className={`data-row${selected === entry.id ? ' data-row-selected' : ''}`}
              onClick={() => onActivate(entry)}
            >
              <NameCell view={view} entry={entry} />
              {columns.map((c) => (
                <span key={c.id} className={`data-row-cell${c.align === 'end' ? ' data-align-end' : ''}`}>
                  {c.render(entry)}
                </span>
              ))}
              <RowActions entry={entry} onDelete={onDelete} />
            </div>
          </Fragment>
        );
      })}
    </div>
  );
}

function CardsLayout({
  view,
  level,
  columns,
  entries,
  selected,
  onActivate,
  onDelete,
}: {
  view: ServiceView;
  level: Level;
  columns: Column[];
  entries: ResourceEntry[];
  selected: string | null;
  onActivate: (entry: ResourceEntry) => void;
  onDelete: (entry: ResourceEntry) => void;
}) {
  const t = useTranslations('settings.platform.system.data.browser');
  const text = useText();
  return (
    <div className="data-cards" role="listbox" aria-label={t('entries')}>
      {entries.map((entry) => {
        const Icon = entryIcon(view, entry);
        const summary = view.summary ? view.summary(entry) : entry.attributes.summary;
        return (
          <DataCard
            key={entry.id}
            role="option"
            aria-selected={selected === entry.id}
            tabIndex={-1}
            data-entry={entry.id}
            selected={selected === entry.id}
            onClick={() => onActivate(entry)}
            icon={Icon}
            title={text(view.title?.(entry)) || entry.name}
            titleHint={entry.id}
            actions={<RowActions entry={entry} onDelete={onDelete} />}
            badges={view.badges?.(entry)}
            summary={level.card ? undefined : summary}
            facts={columns.map((c) => ({ id: c.id, label: text(c.label), value: c.render(entry) }))}
          >
            {level.card?.(entry)}
          </DataCard>
        );
      })}
    </div>
  );
}

function LoadMore({ onVisible, loading }: { onVisible: () => void; loading: boolean }) {
  const tc = useTranslations('common');
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = ref.current;
    if (!node || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver((items) => items[0]?.isIntersecting && onVisible(), {
      rootMargin: '240px',
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, [onVisible]);
  return (
    <div ref={ref} className="data-load-more">
      <Button variant="secondary" size="sm" onClick={onVisible} disabled={loading}>
        {loading ? tc('loading') : tc('loadMore')}
      </Button>
    </div>
  );
}

export function Browser({
  view,
  level,
  entries,
  failure,
  listable,
  parent,
  search,
  selected,
  hasMore,
  loadingMore,
  canCreate,
  onActivate,
  onDelete,
  onLookup,
  onLoadMore,
  onCreate,
  onDrop,
}: {
  view: ServiceView;
  level: Level;
  entries: ResourceEntry[] | null;
  failure: Failure | null;
  listable: boolean;
  parent: string;
  search: string;
  selected: string | null;
  hasMore: boolean;
  loadingMore: boolean;
  canCreate: boolean;
  onActivate: (entry: ResourceEntry) => void;
  onDelete: (entry: ResourceEntry) => void;
  onLookup: (id: string) => void;
  onLoadMore: () => void;
  onCreate?: () => void;
  onDrop?: (files: File[]) => void;
}) {
  const t = useTranslations('settings.platform.system.data.browser');
  const tc = useTranslations('common');
  const text = useText();
  const createLabel = useCreateLabel(view);
  const many = text((level.noun ?? view.noun).many);
  const [lookup, setLookup] = useState('');
  const [dragging, setDragging] = useState(false);
  const columns = level.columns ?? [];
  const dropTarget = onDrop && canCreate;

  let body: ReactNode;
  if (entries === null) body = <Loading />;
  else if (entries.length === 0 && failure === null && listable) {
    body = search ? (
      <EmptyState
        icon={<Search size={22} strokeWidth={1.5} />}
        title={t('noMatches')}
        description={t('noMatchesText', { search, more: hasMore ? 'true' : 'false' })}
      />
    ) : (
      <EmptyState
        icon={<view.icon size={22} strokeWidth={1.5} />}
        title={level.emptyTitle ? text(level.emptyTitle) : t('emptyTitle', { many })}
        description={level.emptyText ? text(level.emptyText) : undefined}
        action={
          onCreate && (
            <Button size="sm" onClick={onCreate}>
              <Plus size={14} aria-hidden="true" /> {createLabel}
            </Button>
          )
        }
      />
    );
  } else if (entries.length === 0) body = null;
  else if (level.layout === 'cards') {
    body = (
      <CardsLayout
        view={view}
        level={level}
        columns={columns}
        entries={entries}
        selected={selected}
        onActivate={onActivate}
        onDelete={onDelete}
      />
    );
  } else {
    body = (
      <ListLayout
        view={view}
        columns={columns}
        entries={entries}
        selected={selected}
        groupBy={level.groupBy}
        onActivate={onActivate}
        onDelete={onDelete}
      />
    );
  }

  return (
    <div
      className={`data-browser${dragging ? ' data-browser-dragging' : ''}`}
      onDragOver={(e) => {
        if (!dropTarget || !e.dataTransfer.types.includes('Files')) return;
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={(e) => {
        if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
        setDragging(false);
      }}
      onDrop={(e) => {
        if (!dropTarget) return;
        e.preventDefault();
        setDragging(false);
        const files = Array.from(e.dataTransfer.files);
        if (files.length) onDrop?.(files);
      }}
    >
      {failure && (
        <Notice tone="error" className="data-level-notice">
          {failure.source === 'audit' ? t('auditFailure', { reason: failure.reason }) : failure.reason}
        </Notice>
      )}
      {level.notice && <div className="data-level-notice">{level.notice}</div>}
      {!listable && (
        <form
          className="data-lookup"
          onSubmit={(e) => {
            e.preventDefault();
            if (lookup.trim()) onLookup(childId(parent, lookup));
          }}
        >
          <p className="data-lookup-text">
            {t('cannotList', { many })}
          </p>
          <div className="data-lookup-row">
            <Input
              aria-label={t('idToOpen')}
              placeholder={t('idPlaceholder')}
              value={lookup}
              onChange={(e) => setLookup(e.target.value)}
              autoComplete="off"
              spellCheck={false}
            />
            <Button type="submit" variant="secondary" disabled={!lookup.trim()}>
              {tc('open')}
            </Button>
          </div>
        </form>
      )}
      {body}
      {entries !== null && hasMore && <LoadMore onVisible={onLoadMore} loading={loadingMore} />}
      {dragging && (
        <div className="data-drop-overlay" aria-hidden="true">
          <UploadCloud size={28} />
          <p>{t('dropToUpload')}</p>
        </div>
      )}
    </div>
  );
}
