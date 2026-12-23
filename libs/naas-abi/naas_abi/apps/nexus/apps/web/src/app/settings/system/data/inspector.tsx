'use client';

/** The right pane: one entry, previewed, raw, described, with its history and actions. */
import { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  Download,
  Eye,
  EyeOff,
  FileText,
  Folder,
  History as HistoryIcon,
  Lock,
  Pencil,
  Trash2,
  X,
} from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useText, type Text } from '@/i18n/message';
import { inlineStep, startPanelDelta } from '@/i18n/bidi';
import type { Failure, Result } from './data-api';
import { absoluteTime, detectLanguage, formatBytes } from './data-model';
import type { AuditEntry, ResourceDetail } from './data-types';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { Tabs } from '@/components/ui/tabs';
import { Avatar, Hint, Property, RelativeTime, StatusPill, useNow } from './data-ui';
import { CopyButton } from '@/components/ui/copy-button';
import type { ServiceView } from './services/types';
import { CodeView } from './viewers/code-view';
import { Preview, type PreviewContext } from './viewers/preview';

type Tab = 'preview' | 'raw' | 'details' | 'history';

/** Percent-encoded ids (IRIs inside ids) shown decoded; copies keep the raw id. */
export function readableId(id: string): string {
  if (!/%[0-9A-Fa-f]{2}/.test(id)) return id;
  try {
    return decodeURIComponent(id);
  } catch {
    return id;
  }
}

const TABS: readonly Tab[] = ['preview', 'raw', 'details', 'history'];

/** One line per change: a ``requested`` record merged with its outcome. */
export function groupHistory(entries: AuditEntry[]): (AuditEntry & { outcome: string })[] {
  const out: (AuditEntry & { outcome: string })[] = [];
  const used = new Set<number>();
  entries.forEach((entry, i) => {
    if (used.has(i)) return;
    if (entry.phase === 'requested') {
      out.push({ ...entry, outcome: 'unknown' });
      return;
    }
    const match = entries.findIndex(
      (other, j) =>
        j > i &&
        !used.has(j) &&
        other.phase === 'requested' &&
        other.operation === entry.operation &&
        other.actor_id === entry.actor_id,
    );
    if (match >= 0) used.add(match);
    out.push({ ...entry, outcome: entry.phase });
  });
  return out;
}

function HistoryTab({ load }: { load: () => Promise<Result<{ entries: AuditEntry[] }>> }) {
  const t = useTranslations('settings.platform.system.data.inspector');
  const [entries, setEntries] = useState<AuditEntry[] | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  useEffect(() => {
    let cancelled = false;
    void load().then((result) => {
      if (cancelled) return;
      if (result.ok) setEntries(result.data.entries);
      else setFailure(result);
    });
    return () => {
      cancelled = true;
    };
  }, [load]);
  if (failure) return <Notice tone="error">{failure.reason}</Notice>;
  if (!entries) return <Loading />;
  const grouped = groupHistory(entries);
  if (!grouped.length) {
    return (
      <EmptyState
        icon={<HistoryIcon size={22} strokeWidth={1.5} />}
        title={t('noHistory')}
        description={t('noHistoryText')}
      />
    );
  }
  return (
    <ol className="data-history">
      {grouped.map((e, i) => (
        <li key={`${e.at}-${i}`} className="data-history-item">
          <Avatar name={e.actor || e.actor_id} />
          <div className="data-history-body">
            <p className="data-history-line">
              {t.rich('historyLine', {
                name: e.actor || e.actor_id,
                operation: e.operation,
                actor: (chunks) => <strong>{chunks}</strong>,
              })}
              {e.outcome === 'failed' && <StatusPill tone="destructive" label={t('failed')} />}
              {e.outcome === 'unknown' && <StatusPill tone="warning" label={t('noOutcome')} />}
            </p>
            <p className="data-history-meta">
              <RelativeTime iso={e.at} />
              {e.error ? ` · ${e.error}` : ''}
            </p>
          </div>
        </li>
      ))}
    </ol>
  );
}

function RawTab({ detail }: { detail: ResourceDetail }) {
  const t = useTranslations('settings.platform.system.data.inspector');
  const content = detail.content;
  if (!content) return <EmptyState icon={<FileText size={22} strokeWidth={1.5} />} title={t('noValue')} />;
  if (content.encoding === 'masked') {
    return <EmptyState icon={<Lock size={22} strokeWidth={1.5} />} title={t('valueHidden')} description={t('valueHiddenText')} />;
  }
  if (content.encoding === 'binary') {
    return (
      <EmptyState
        icon={<FileText size={22} strokeWidth={1.5} />}
        title={t('binary')}
        description={t('binaryText', { size: formatBytes(content.size) })}
      />
    );
  }
  const language = detectLanguage(detail.entry.name, detail.entry.attributes.media_type, content.text);
  const text =
    language === 'json' && content.text
      ? (() => {
          try {
            return JSON.stringify(JSON.parse(content.text), null, 2);
          } catch {
            return content.text;
          }
        })()
      : (content.text ?? '');
  return (
    <div className="data-raw">
      <CodeView value={text} language={language} />
    </div>
  );
}

function DetailsTab({ detail }: { detail: ResourceDetail }) {
  const t = useTranslations('settings.platform.system.data.inspector');
  const tc = useTranslations('common');
  const e = detail.entry;
  const attributes = Object.entries(e.attributes).filter(([k]) => k !== 'summary');
  return (
    <dl className="data-fields">
      <Property label={t('id')}>
        <span className="data-field-copy">
          <code className="data-mono">{e.id}</code>
          <CopyButton value={e.id} label={t('copyId')} />
        </span>
      </Property>
      <Property label={tc('name')}>{e.name}</Property>
      <Property label={t('kind')}>{t('kindValue', { kind: e.kind })}</Property>
      {e.size !== null && (
        <Property label={tc('size')}>{t('sizeValue', { size: formatBytes(e.size), bytes: e.size })}</Property>
      )}
      {e.modified && <Property label={t('modified')}>{absoluteTime(e.modified)}</Property>}
      {attributes.map(([key, value]) => (
        <Property key={key} label={key.replace(/_/g, ' ')}>
          <span className="data-field-copy">
            <span className="data-mono">{value}</span>
            <CopyButton value={value} label={t('copyKey', { key })} />
          </span>
        </Property>
      ))}
      <Property label={tc('actions')}>{e.actions.length ? e.actions.join(', ') : t('noActions')}</Property>
    </dl>
  );
}

function RevealBar({ until, onHide }: { until: number; onHide: () => void }) {
  const t = useTranslations('settings.platform.system.data.inspector');
  const now = useNow(250);
  const left = Math.max(0, Math.ceil((until - now) / 1000));
  return (
    <div className="data-reveal-bar" role="status">
      <Eye size={14} aria-hidden="true" />
      <span>{t.rich('visibleFor', { seconds: left, strong: (chunks) => <strong>{chunks}</strong> })}</span>
      <button type="button" className="data-text-button" onClick={onHide}>
        {t('hideNow')}
      </button>
    </div>
  );
}

export function Inspector({
  view,
  detail,
  loading,
  failure,
  revealedUntil,
  revealing,
  width,
  onResize,
  onClose,
  onReveal,
  onHide,
  onDownload,
  onEdit,
  onDelete,
  loadHistory,
  previewContext,
}: {
  view: ServiceView;
  detail: ResourceDetail | null;
  loading: boolean;
  failure: Failure | null;
  revealedUntil: number | null;
  revealing: boolean;
  width: number;
  onResize: (width: number) => void;
  onClose: () => void;
  onReveal: () => void;
  onHide: () => void;
  onDownload: () => void;
  onEdit: () => void;
  onDelete: () => void;
  loadHistory: () => Promise<Result<{ entries: AuditEntry[] }>>;
  previewContext: PreviewContext;
}) {
  const t = useTranslations('settings.platform.system.data.inspector');
  const tc = useTranslations('common');
  const text = useText();
  const [tab, setTab] = useState<Tab>('preview');
  const entryId = detail?.entry.id;
  useEffect(() => setTab('preview'), [entryId]);
  const facts = useMemo(() => {
    if (!detail) return [];
    if (view.facts) return view.facts(detail);
    const out: { label: Text; value: React.ReactNode }[] = [];
    if (detail.entry.size !== null) out.push({ label: tc('size'), value: formatBytes(detail.entry.size) });
    if (detail.entry.modified) out.push({ label: t('modified'), value: <RelativeTime iso={detail.entry.modified} /> });
    return out;
  }, [detail, view, t, tc]);
  const noun = text(view.noun.one);

  const startResize = (event: React.PointerEvent) => {
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = width;
    const handle = event.currentTarget;
    // The inspector sits at the end of the line: it grows as the pointer moves toward the start.
    const move = (e: PointerEvent) => onResize(startWidth - startPanelDelta(e.clientX - startX, handle));
    const up = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  };

  const actions = detail?.entry.actions ?? [];
  const readOnly = Boolean(detail) && !actions.some((a) => a === 'write' || a === 'delete');
  const Icon = detail ? (view.entryIcon?.(detail.entry) ?? (detail.entry.kind === 'container' ? Folder : FileText)) : FileText;
  const custom = detail && tab === 'preview' ? view.preview?.(detail, previewContext) : null;

  return (
    <aside className="data-inspector" style={{ width }} aria-label={t('selectedEntry')}>
      <div
        className="data-inspector-handle"
        role="separator"
        aria-orientation="vertical"
        aria-label={t('resize')}
        tabIndex={0}
        onPointerDown={startResize}
        onKeyDown={(e) => {
          const step = inlineStep(e.key, e.currentTarget);
          if (step) onResize(width - step * 24);
        }}
      />
      {loading && !detail ? (
        <Loading />
      ) : failure && !detail ? (
        <div className="data-inspector-loading">
          <div className="data-inspector-top">
            <span className="data-spacer" />
            <Button variant="ghost" size="icon" aria-label={tc('close')} onClick={onClose}>
              <X size={16} aria-hidden="true" />
            </Button>
          </div>
          <EmptyState
            icon={<AlertTriangle size={22} strokeWidth={1.5} />}
            title={failure.status === 404 ? t('notFound') : t('openFailed')}
            description={failure.reason}
          />
        </div>
      ) : detail ? (
        <>
          <header className="data-inspector-header">
            <div className="data-inspector-top">
              <span className="data-inspector-icon">
                <Icon size={18} strokeWidth={1.75} aria-hidden="true" />
              </span>
              <div className="data-inspector-heading">
                <h3 dir="auto" className="data-inspector-title own-direction" title={detail.entry.name}>
                  {text(view.title?.(detail.entry)) || detail.entry.name}
                </h3>
                {detail.entry.id !== detail.entry.name ? (
                  <div className="data-inspector-id">
                    <code className="data-mono" title={detail.entry.id}>
                      {readableId(detail.entry.id)}
                    </code>
                    <CopyButton value={detail.entry.id} label={t('copyId')} />
                  </div>
                ) : (
                  <div className="data-inspector-id">
                    <span className="data-muted">{noun.charAt(0).toLocaleUpperCase() + noun.slice(1)}</span>
                    <CopyButton value={detail.entry.id} label={t('copyName')} />
                  </div>
                )}
              </div>
              <Hint label={tc('close')} shortcut="Esc">
                <Button variant="ghost" size="icon" aria-label={tc('close')} onClick={onClose}>
                  <X size={16} aria-hidden="true" />
                </Button>
              </Hint>
            </div>
            {(facts.length > 0 || view.badges || readOnly) && (
              <div className="data-inspector-facts">
                {readOnly && <Badge>{t('readOnly')}</Badge>}
                {view.badges?.(detail.entry)}
                {facts.map((f, i) => (
                  <span key={i} className="data-fact">
                    <span className="data-fact-label">{text(f.label)}</span>
                    <span className="data-fact-value">{f.value}</span>
                  </span>
                ))}
              </div>
            )}
            <Tabs
              items={TABS.map((id) => ({ id, label: t(`tabs.${id}`) }))}
              value={tab}
              onChange={setTab}
              label={t('views')}
              className="data-inspector-tabs border-b-0"
            />
          </header>
          {revealedUntil !== null && <RevealBar until={revealedUntil} onHide={onHide} />}
          <div className={`data-inspector-body data-inspector-body-${tab}`}>
            {tab === 'preview' && (custom ?? <Preview detail={detail} ctx={previewContext} />)}
            {tab === 'raw' && <RawTab detail={detail} />}
            {tab === 'details' && <DetailsTab detail={detail} />}
            {tab === 'history' && <HistoryTab load={loadHistory} />}
          </div>
          {actions.some((a) => a !== 'read') && (
            <footer className="data-inspector-actions">
              {actions.includes('reveal') &&
                (revealedUntil !== null ? (
                  <Button variant="secondary" size="sm" onClick={onHide}>
                    <EyeOff size={14} aria-hidden="true" /> {tc('hide')}
                  </Button>
                ) : (
                  <Hint label={t('revealHint')}>
                    <Button variant="secondary" size="sm" onClick={onReveal} disabled={revealing}>
                      <Eye size={14} aria-hidden="true" /> {revealing ? t('revealing') : t('reveal')}
                    </Button>
                  </Hint>
                ))}
              {actions.includes('download') && (
                <Hint label={tc('download')} shortcut="D">
                  <Button variant="secondary" size="sm" onClick={onDownload}>
                    <Download size={14} aria-hidden="true" /> {tc('download')}
                  </Button>
                </Hint>
              )}
              {actions.includes('write') && (
                <Hint label={t('editValue')} shortcut="E">
                  <Button variant="secondary" size="sm" onClick={onEdit}>
                    <Pencil size={14} aria-hidden="true" /> {tc('edit')}
                  </Button>
                </Hint>
              )}
              <span className="data-spacer" />
              {actions.includes('delete') && (
                <Hint label={t('deleteVerb', { verb: view.deleteVerb ?? 'delete' })} shortcut="⌘⌫">
                  <Button variant="destructive-ghost" size="sm" onClick={onDelete}>
                    <Trash2 size={14} aria-hidden="true" /> {t('deleteVerb', { verb: view.deleteVerb ?? 'delete' })}
                  </Button>
                </Hint>
              )}
            </footer>
          )}
        </>
      ) : null}
    </aside>
  );
}
