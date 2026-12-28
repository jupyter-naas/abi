'use client';

import './vector-store.css';

import { Quote, ScatterChart } from 'lucide-react';
import { formatCount } from '../data-model';
import type { ResourceDetail, ResourceEntry } from '../data-types';
import { CopyButton } from '@/components/ui/copy-button';
import { VectorBars, VectorView } from '../viewers/vector-view';
import { useTranslations } from 'next-intl';
import { formatter } from '@/i18n/format';
import { dm, navLabel, noun } from '../data-text';
import type { Level, ServiceView } from './types';
import { VECTOR_TEMPLATE, parseSample, textExcerpt, validateVectorDocument } from './vector-store-model';
import { VectorsIcon } from '@/components/vectors/vectors-icon';

const EXCERPT_LIMIT = 1200;

function CollectionCard({ entry }: { entry: ResourceEntry }) {
  const t = useTranslations('settings.platform.system.data.services.vectorStore');
  const sample = parseSample(entry.attributes.sample);
  if (sample.length) {
    return (
      <span className="data-vector-card">
        <span className="data-vector-spark" title={t('sparkTitle')}>
          <VectorBars components={sample} />
        </span>
      </span>
    );
  }
  // Only claim emptiness when the API says so; otherwise there is just no sample.
  if (entry.attributes.documents !== '0') return null;
  return (
    <span className="data-vector-card">
      <span className="data-vector-spark data-vector-spark-empty">{t('noVectorsYet')}</span>
    </span>
  );
}

function level(depth: number): Level {
  if (depth === 0) {
    return {
      noun: noun('collection'),
      layout: 'cards',
      card: (e) => <CollectionCard entry={e} />,
      columns: [
        {
          id: 'documents',
          label: navLabel('vectors'),
          width: '1fr',
          render: (e) =>
            e.attributes.documents ? (
              <span className="data-num">{formatCount(Number(e.attributes.documents))}</span>
            ) : (
              <span className="data-num">—</span>
            ),
        },
        {
          id: 'dimension',
          label: dm('services.vectorStore.dimension'),
          width: '1fr',
          render: (e) => <span className="data-num">{e.attributes.dimension ?? '—'}</span>,
        },
        { id: 'distance', label: dm('services.vectorStore.distance'), width: '1fr', render: (e) => e.attributes.distance ?? '—' },
      ],
      emptyTitle: dm('services.vectorStore.collectionsEmptyTitle'),
      emptyText: dm('services.vectorStore.collectionsEmptyText'),
    };
  }
  return {
    noun: noun('vector'),
    columns: [
      {
        id: 'fields',
        label: dm('services.document.fields'),
        width: 'minmax(120px, 0.45fr)',
        render: (e) =>
          e.attributes.fields ? (
            <span className="data-vector-fields" title={e.attributes.fields}>
              {e.attributes.fields}
            </span>
          ) : (
            <span className="data-muted">—</span>
          ),
      },
    ],
    emptyTitle: dm('services.vectorStore.vectorsEmptyTitle'),
    emptyText: dm('services.vectorStore.vectorsEmptyText'),
  };
}

function VectorPreview({ detail }: { detail: ResourceDetail }) {
  const t = useTranslations('settings.platform.system.data.services.vectorStore');
  const view = detail.view as {
    type: 'vector';
    dimension: number;
    components: number[];
    norm?: number | null;
    metadata?: unknown;
  };
  const excerpt = textExcerpt(view.metadata);
  const clipped = excerpt && excerpt.text.length > EXCERPT_LIMIT;
  return (
    <div className="data-vector-preview">
      {excerpt && (
        <figure className="data-vector-excerpt">
          <figcaption className="data-vector-excerpt-head">
            <Quote size={13} aria-hidden="true" />
            <span>{t('embeds', { field: excerpt.field })}</span>
            <span className="data-spacer" />
            <CopyButton value={excerpt.text} label={t('copyText')} />
          </figcaption>
          <blockquote className="data-vector-excerpt-text">
            {clipped ? `${excerpt.text.slice(0, EXCERPT_LIMIT)}…` : excerpt.text}
          </blockquote>
        </figure>
      )}
      <VectorView
        dimension={view.dimension}
        components={view.components}
        norm={view.norm}
        metadata={view.metadata}
      />
    </div>
  );
}

export const vectorStoreView: ServiceView = {
  name: 'vector_store',
  label: navLabel('vectorStore'),
  description: dm('services.vectorStore.description'),
  icon: VectorsIcon,
  noun: noun('vector'),
  entryIcon: (e) => (e.kind === 'container' ? VectorsIcon : ScatterChart),
  nounFor: (e) => (e.kind === 'container' ? noun('collection') : noun('vector')),
  level,
  canCreate: (depth) => (depth >= 1 ? true : dm('services.vectorStore.openCollection')),
  facts: (detail) => {
    const view = detail.view as { type?: string; dimension?: number; norm?: number | null } | null | undefined;
    if (view?.type !== 'vector') return [];
    return [
      { label: dm('services.vectorStore.dimension'), value: formatCount(view.dimension ?? 0) },
      {
        label: dm('services.vectorStore.norm'),
        value: view.norm === null || view.norm === undefined ? '—' : formatter().number(view.norm, { maximumFractionDigits: 3, minimumFractionDigits: 3 }),
      },
      { label: dm('services.document.fields'), value: detail.entry.attributes.fields ?? '—' },
    ];
  },
  preview: (detail) => (detail.view?.type === 'vector' ? <VectorPreview detail={detail} /> : null),
  createLabel: dm('services.vectorStore.create'),
  editor: {
    language: () => 'json',
    template: () => VECTOR_TEMPLATE,
    validate: validateVectorDocument,
    namePlaceholder: 'document-id',
  },
  deleteWarning: (e) => {
    if (e.kind === 'container') {
      const n = Number(e.attributes.documents);
      return Number.isFinite(n)
        ? dm('services.vectorStore.deleteCollection', { name: e.name, count: n })
        : dm('services.vectorStore.deleteCollectionAll', { name: e.name });
    }
    return dm('services.vectorStore.deleteVector', { name: e.name });
  },
};
