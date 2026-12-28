'use client';

import './keyvalue.css';

import { Binary, Braces, Fingerprint, Hash, KeyRound, ListOrdered, Lock, Timer, type LucideIcon } from 'lucide-react';
import { absoluteTime, detectLanguage, formatBytes } from '../data-model';
import type { ResourceDetail, ResourceEntry } from '../data-types';
import { Notice } from '@/components/ui/notice';
import { Preview, type PreviewContext } from '../viewers/preview';
import { EncodingBadge, PrefixBadge, TtlBadge, ValueLine, keyFamily, keyPrefix } from './keyvalue-parts';
import { useTranslations } from 'next-intl';
import type { Text } from '@/i18n/message';
import { dm, navLabel, noun } from '../data-text';
import type { ServiceView } from './types';

export function keyIcon(entry: ResourceEntry): LucideIcon {
  const family = keyFamily(entry.id);
  if (family === 'lock') return Lock;
  if (family === 'session') return Fingerprint;
  if (family === 'job') return ListOrdered;
  if (entry.attributes.encoding === 'json') return Braces;
  if (entry.attributes.encoding === 'binary') return Binary;
  return KeyRound;
}

export function KeyValuePreview({ detail, ctx }: { detail: ResourceDetail; ctx: PreviewContext }) {
  const t = useTranslations('settings.platform.system.data.services.keyvalue');
  const expiresAt = detail.entry.attributes.expires_at;
  const family = keyFamily(detail.entry.id);
  return (
    <div className="data-keyvalue-preview">
      {expiresAt && (
        <Notice tone="info">
          <Timer size={14} aria-hidden="true" />
          <span>
            {t.rich('expires', { badge: () => <TtlBadge expiresAt={expiresAt} />, at: absoluteTime(expiresAt) })}
          </span>
        </Notice>
      )}
      {family && family !== 'other' && <Notice tone="warning">{t(`familyNotes.${family}`)}</Notice>}
      <Preview detail={detail} ctx={ctx} />
    </div>
  );
}

export function keyDeleteWarning(entry: ResourceEntry): Text {
  const family = keyFamily(entry.id);
  if (family === 'lock') return dm('services.keyvalue.deleteWarnings.lock');
  if (family === 'session') return dm('services.keyvalue.deleteWarnings.session');
  if (family === 'job') return dm('services.keyvalue.deleteWarnings.job');
  return dm('services.keyvalue.deleteWarnings.other');
}

export const keyValueView: ServiceView = {
  name: 'keyvalue',
  label: navLabel('keyValue'),
  description: dm('services.keyvalue.description'),
  icon: Hash,
  noun: noun('key'),
  entryIcon: keyIcon,
  badges: (entry) => <PrefixBadge id={entry.id} />,
  summary: (entry) => <ValueLine entry={entry} opaque={entry.attributes.encoding === 'binary' ? dm('services.keyvalue.binaryValue') : undefined} />,
  level: () => ({
    columns: [
      {
        id: 'encoding',
        label: dm('columns.value'),
        width: '72px',
        render: (e) => <EncodingBadge encoding={e.attributes.encoding} />,
      },
      {
        id: 'size',
        label: dm('columns.size'),
        width: '76px',
        align: 'end',
        render: (e) => <span className="data-num">{formatBytes(e.size)}</span>,
      },
      {
        id: 'expiry',
        label: dm('columns.expiry'),
        width: '150px',
        render: (e) => <TtlBadge expiresAt={e.attributes.expires_at} />,
      },
    ],
    emptyTitle: dm('services.keyvalue.emptyTitle'),
    emptyText: dm('services.keyvalue.emptyText'),
  }),
  facts: (detail) => {
    const prefix = keyPrefix(detail.entry.id);
    return [
      { label: dm('columns.size'), value: formatBytes(detail.entry.size) },
      { label: dm('columns.expiry'), value: <TtlBadge expiresAt={detail.entry.attributes.expires_at} /> },
      { label: dm('columns.value'), value: <EncodingBadge encoding={detail.entry.attributes.encoding} /> },
      ...(prefix ? [{ label: dm('services.keyvalue.familyLabel'), value: <span className="data-mono">{prefix}</span> }] : []),
    ];
  },
  preview: (detail, ctx) => <KeyValuePreview detail={detail} ctx={ctx} />,
  createLabel: dm('services.keyvalue.create'),
  editor: {
    language: (id, entry) => (entry?.attributes.encoding === 'json' ? 'json' : detectLanguage(id)),
    // Short text values edit in a single field; JSON and long values get Monaco.
    compact: (entry) =>
      entry !== undefined && entry.attributes.encoding === 'text' && (entry.size ?? 0) <= 512,
    namePlaceholder: 'feature:flags',
    allowUpload: true,
  },
  deleteWarning: keyDeleteWarning,
};
