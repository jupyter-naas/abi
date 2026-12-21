'use client';

import './cache.css';

import { Binary, Braces, Package, ShieldAlert, Type, Zap, type LucideIcon } from 'lucide-react';
import { formatBytes } from '../data-model';
import type { ResourceDetail, ResourceEntry } from '../data-types';
import { Badge } from '@/components/ui/badge';
import { Notice } from '@/components/ui/notice';
import { RelativeTime, type Tone } from '../data-ui';
import { BinaryView } from '../viewers/binary-view';
import { Preview, type PreviewContext } from '../viewers/preview';
import { PrefixBadge, ValueLine } from './keyvalue-parts';
import { useTranslations } from 'next-intl';
import type { Text } from '@/i18n/message';
import { dm, navLabel, noun } from '../data-text';
import type { ServiceView } from './types';

const TYPES: Record<string, { tone: Tone; icon: LucideIcon }> = {
  json: { tone: 'info', icon: Braces },
  text: { tone: 'neutral', icon: Type },
  binary: { tone: 'warning', icon: Binary },
  pickle: { tone: 'destructive', icon: Package },
};

export function TypeBadge({ type }: { type?: string }) {
  const t = useTranslations('settings.platform.system.data.services.cache');
  if (!type) return null;
  const known = Object.hasOwn(TYPES, type) ? TYPES[type] : null;
  return <Badge variant={known?.tone ?? 'neutral'}>{known ? t('type', { type }) : type}</Badge>;
}

function tierTone(tier: string): Tone {
  if (tier === 'hot') return 'warning';
  if (tier === 'cold') return 'info';
  return 'neutral';
}

/** Every tier holding the entry (``tiers`` on an opened entry, else the first one). */
export function TierBadges({ entry }: { entry: ResourceEntry }) {
  const tiers = (entry.attributes.tiers ?? entry.attributes.tier ?? '')
    .split(',')
    .map((t) => t.trim())
    .filter(Boolean);
  if (!tiers.length) return null;
  return (
    <span className="data-cache-tiers">
      {tiers.map((tier) => (
        <Badge key={tier} variant={tierTone(tier)}>
          {tier}
        </Badge>
      ))}
    </span>
  );
}

function opaqueLabel(type: string | undefined): Text | undefined {
  if (type === 'pickle') return dm('services.cache.pickled');
  if (type === 'binary') return dm('services.keyvalue.binaryValue');
  return undefined;
}

export function CachePreview({ detail, ctx }: { detail: ResourceDetail; ctx: PreviewContext }) {
  const t = useTranslations('settings.platform.system.data.services.cache');
  const entry = detail.entry;
  const type = entry.attributes.data_type;
  const tiers = entry.attributes.tiers ?? entry.attributes.tier;
  return (
    <div className="data-cache-preview">
      <p className="data-cache-origin">
        <Zap size={13} aria-hidden="true" />
        <span>{t.rich('cachedAt', { time: () => <RelativeTime iso={entry.attributes.created_at} /> })}</span>
        {tiers && (
          <>
            <span aria-hidden="true">·</span>
            <span>{t('tiersLead', { many: tiers.includes(',') ? 'true' : 'false' })}</span>
            <TierBadges entry={entry} />
          </>
        )}
      </p>
      {type === 'pickle' ? (
        <>
          <Notice tone="warning" icon={<ShieldAlert size={14} aria-hidden="true" />}>
            {t('pickleNotice')}
          </Notice>
          <BinaryView name={entry.name} size={entry.size} load={ctx.download} />
        </>
      ) : (
        <Preview detail={detail} ctx={ctx} />
      )}
    </div>
  );
}

export const cacheView: ServiceView = {
  name: 'cache',
  label: navLabel('cache'),
  description: dm('services.cache.description'),
  icon: Zap,
  noun: noun('entry'),
  entryIcon: (entry) => TYPES[entry.attributes.data_type ?? '']?.icon ?? Zap,
  badges: (entry) => <PrefixBadge id={entry.id} />,
  summary: (entry) => <ValueLine entry={entry} opaque={opaqueLabel(entry.attributes.data_type)} />,
  level: () => ({
    columns: [
      { id: 'type', label: dm('columns.type'), width: '72px', render: (e) => <TypeBadge type={e.attributes.data_type} /> },
      { id: 'tier', label: dm('services.cache.tier'), width: '96px', render: (e) => <TierBadges entry={e} /> },
      {
        id: 'size',
        label: dm('columns.size'),
        width: '76px',
        align: 'end',
        render: (e) => <span className="data-num">{formatBytes(e.size)}</span>,
      },
      { id: 'age', label: dm('services.cache.cached'), width: '104px', render: (e) => <RelativeTime iso={e.attributes.created_at} /> },
    ],
    emptyTitle: dm('services.cache.emptyTitle'),
    emptyText: dm('services.cache.emptyText'),
  }),
  facts: (detail) => [
    { label: dm('columns.type'), value: <TypeBadge type={detail.entry.attributes.data_type} /> },
    { label: dm('services.cache.tiers'), value: <TierBadges entry={detail.entry} /> },
    { label: dm('columns.size'), value: formatBytes(detail.entry.size) },
    { label: dm('services.cache.cached'), value: <RelativeTime iso={detail.entry.attributes.created_at} /> },
  ],
  preview: (detail, ctx) => <CachePreview detail={detail} ctx={ctx} />,
  createLabel: dm('services.cache.create'),
  editor: {
    language: (_id, entry) => (entry?.attributes.data_type === 'json' ? 'json' : 'plaintext'),
    namePlaceholder: 'lookup:company:acme',
  },
  deleteWarning: () => dm('services.cache.deleteWarning'),
};
