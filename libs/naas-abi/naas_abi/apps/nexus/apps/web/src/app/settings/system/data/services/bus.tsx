'use client';

import './bus.css';

import { Binary, File, FileJson, FileText, Lock, MessagesSquare, Waypoints, type LucideIcon } from 'lucide-react';
import { absoluteTime, formatBytes, formatCount } from '../data-model';
import type { ResourceDetail, ResourceEntry } from '../data-types';
import { Badge } from '@/components/ui/badge';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Hint, RelativeTime, type Tone } from '../data-ui';
import { CopyButton } from '@/components/ui/copy-button';
import { BinaryView } from '../viewers/binary-view';
import { TextPreview, type PreviewContext } from '../viewers/preview';
import { useTranslations } from 'next-intl';
import { dm, navLabel, noun, Say } from '../data-text';
import type { ServiceView } from './types';

const KIND_TONES: Record<string, Tone> = { kv: 'warning', jobs: 'info', bus: 'primary', other: 'neutral' };

const KV_READ_ONLY = dm('services.bus.kvReadOnly');

const PAYLOAD_ICONS: Record<string, LucideIcon> = { json: FileJson, text: FileText, binary: Binary, empty: File };

export function isKvStream(id: string): boolean {
  return id.split('/')[0].startsWith('KV_');
}

export function KindBadge({ kind }: { kind: string | undefined }) {
  const t = useTranslations('settings.platform.system.data.services.bus');
  const known = kind && Object.hasOwn(KIND_TONES, kind) ? kind : 'other';
  return <Badge variant={KIND_TONES[known]}>{t('kind', { kind: known })}</Badge>;
}

function Subjects({ value }: { value: string | undefined }) {
  const t = useTranslations('settings.platform.system.data.services.bus');
  const subjects = (value ?? '').split(', ').filter(Boolean);
  if (!subjects.length) return <span className="data-muted">{t('noSubjects')}</span>;
  return (
    <span className="data-bus-subjects">
      {subjects.slice(0, 4).map((s) => (
        <code key={s} className="data-bus-subject">
          {s}
        </code>
      ))}
      {subjects.length > 4 && <span className="data-muted">+{subjects.length - 4}</span>}
    </span>
  );
}

function StreamBadges({ entry }: { entry: ResourceEntry }) {
  const t = useTranslations('settings.platform.system.data.services.bus');
  return (
    <>
      <KindBadge kind={entry.attributes.kind} />
      {(entry.attributes.read_only || isKvStream(entry.id)) && (
        <Hint label={KV_READ_ONLY}>
          <span className="data-bus-lock" aria-label={t('readOnly')}>
            <Lock size={11} aria-hidden="true" /> {t('readOnlyBadge')}
          </span>
        </Hint>
      )}
    </>
  );
}

function MessageLock() {
  const t = useTranslations('settings.platform.system.data.services.bus');
  return (
    <span className="data-bus-lock" aria-label={t('readOnly')}>
      <Lock size={11} aria-hidden="true" />
    </span>
  );
}

function headersOf(detail: ResourceDetail): Record<string, string> {
  const view = detail.view as { type?: string; headers?: Record<string, string> } | null | undefined;
  if (view?.type === 'message' && view.headers) return view.headers;
  return Object.fromEntries(
    Object.entries(detail.entry.attributes)
      .filter(([k]) => k.startsWith('header:'))
      .map(([k, v]) => [k.slice('header:'.length), v]),
  );
}

export function MessagePreview({ detail, ctx }: { detail: ResourceDetail; ctx: PreviewContext }) {
  const t = useTranslations('settings.platform.system.data.services.bus');
  const tc = useTranslations('common');
  const view = (detail.view ?? {}) as { subject?: string; sequence?: number; published_at?: string };
  const subject = view.subject ?? detail.entry.attributes.subject ?? detail.entry.name;
  const seq = view.sequence ?? Number(detail.entry.attributes.seq);
  const published = view.published_at ?? detail.entry.modified;
  const headers = Object.entries(headersOf(detail));
  const content = detail.content;
  return (
    <div className="data-bus-preview">
      {isKvStream(detail.entry.id) && (
        <Notice tone="warning" className="mb-3">
          <Say text={KV_READ_ONLY} />
        </Notice>
      )}
      <div className="data-bus-envelope">
        <div className="data-bus-envelope-subject">
          <code className="data-mono">{subject}</code>
          <CopyButton value={subject} label={t('copySubject')} />
        </div>
        <dl className="data-bus-envelope-facts">
          <div>
            <dt>{t('sequence')}</dt>
            <dd className="data-mono">{Number.isFinite(seq) ? formatCount(seq) : '—'}</dd>
          </div>
          <div>
            <dt>{t('published')}</dt>
            <dd title={absoluteTime(published)}>
              <RelativeTime iso={published} />
            </dd>
          </div>
          <div>
            <dt>{tc('size')}</dt>
            <dd>{formatBytes(detail.entry.size)}</dd>
          </div>
          <div>
            <dt>{t('stream')}</dt>
            <dd className="data-mono">{detail.entry.id.split('/')[0]}</dd>
          </div>
        </dl>
      </div>
      <section className="data-section">
        <h4 className="data-section-title">{t('payload')}</h4>
        {!content || (content.encoding === 'text' && !content.text) ? (
          <EmptyState icon={<File size={22} strokeWidth={1.5} />} title={t('emptyPayload')} description={t('headersOnly')} />
        ) : content.encoding === 'binary' ? (
          <BinaryView name={subject} size={content.size} load={ctx.download} />
        ) : (
          <TextPreview text={content.text ?? ''} name={subject} />
        )}
        {content?.truncated && (
          <p className="data-muted">
            {t('truncated', { shown: formatBytes((content.text ?? '').length), size: formatBytes(content.size) })}
          </p>
        )}
      </section>
      <section className="data-section">
        <h4 className="data-section-title">{t('headers', { count: headers.length })}</h4>
        {headers.length ? (
          <table className="data-kv">
            <tbody>
              {headers.map(([k, v]) => (
                <tr key={k}>
                  <th>{k}</th>
                  <td className={v === '[REDACTED]' ? 'data-mono data-bus-redacted' : 'data-mono'}>{v}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="data-muted">{t('noHeaders')}</p>
        )}
      </section>
    </div>
  );
}

export const busView: ServiceView = {
  name: 'bus',
  label: navLabel('bus'),
  description: dm('services.bus.description'),
  icon: MessagesSquare,
  noun: noun('message'),
  nounFor: (entry) => (entry.kind === 'container' ? noun('stream') : noun('message')),
  entryIcon: (entry) =>
    entry.kind === 'container' ? Waypoints : (PAYLOAD_ICONS[entry.attributes.payload ?? ''] ?? FileText),
  badges: (entry) => {
    if (entry.kind === 'container') return <StreamBadges entry={entry} />;
    return isKvStream(entry.id) ? <MessageLock /> : null;
  },
  summary: (entry) =>
    entry.kind === 'container' ? (
      <Subjects value={entry.attributes.subjects} />
    ) : entry.attributes.summary ? (
      <span dir="auto" className="data-bus-summary own-direction">{entry.attributes.summary}</span>
    ) : null,
  level: (depth, parent) =>
    depth === 0
      ? {
          noun: noun('stream'),
          layout: 'cards',
          card: (e) => <Subjects value={e.attributes.subjects} />,
          columns: [
            {
              id: 'messages',
              label: dm('services.bus.messages'),
              width: '1fr',
              render: (e) => <span className="data-num">{formatCount(Number(e.attributes.messages ?? 0))}</span>,
            },
            { id: 'size', label: dm('columns.size'), width: '1fr', render: (e) => <span className="data-num">{formatBytes(e.size)}</span> },
            {
              id: 'consumers',
              label: dm('services.bus.consumers'),
              width: '1fr',
              render: (e) => <span className="data-num">{formatCount(Number(e.attributes.consumers ?? 0))}</span>,
            },
            {
              id: 'last',
              label: dm('services.bus.lastMessage'),
              width: '1fr',
              render: (e) => (e.modified ? <RelativeTime iso={e.modified} /> : <span className="data-muted">—</span>),
            },
          ],
          emptyTitle: dm('services.bus.streamsEmptyTitle'),
          emptyText: dm('services.bus.streamsEmptyText'),
        }
      : {
          noun: noun('message'),
          columns: [
            { id: 'seq', label: dm('services.bus.seq'), width: '72px', align: 'end', render: (e) => <span className="data-num">#{e.attributes.seq}</span> },
            { id: 'size', label: dm('columns.size'), width: '64px', align: 'end', render: (e) => <span className="data-num">{formatBytes(e.size)}</span> },
            { id: 'published', label: dm('services.bus.published'), width: '96px', render: (e) => <RelativeTime iso={e.modified} /> },
          ],
          notice: isKvStream(parent) ? (
            <Notice tone="warning">
              <Say text={KV_READ_ONLY} />
            </Notice>
          ) : undefined,
          emptyTitle: isKvStream(parent) ? dm('services.bus.noRevisions') : dm('services.bus.noMessages'),
          emptyText: isKvStream(parent) ? KV_READ_ONLY : dm('services.bus.noMessagesText'),
        },
  facts: (detail) =>
    detail.entry.kind === 'container'
      ? []
      : [
          { label: dm('services.bus.seq'), value: <span className="data-mono">#{detail.entry.attributes.seq}</span> },
          { label: dm('columns.size'), value: formatBytes(detail.entry.size) },
          { label: dm('services.bus.payload'), value: detail.entry.attributes.payload ?? '—' },
          { label: dm('services.bus.published'), value: <RelativeTime iso={detail.entry.modified} /> },
        ],
  preview: (detail, ctx) => (detail.entry.kind === 'item' ? <MessagePreview detail={detail} ctx={ctx} /> : null),
  deleteWarning: (entry) => {
    const [stream] = entry.id.split('/');
    const seq = entry.attributes.seq ?? entry.id.split('/').pop();
    return dm('services.bus.deleteWarning', { seq: seq ?? '', stream });
  },
};
