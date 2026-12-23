'use client';

import './document.css';

import { Braces, ChevronRight, FileJson, FolderTree, History, Package, PenLine } from 'lucide-react';
import { formatCount } from '../data-model';
import type { ResourceDetail, ResourceEntry } from '../data-types';
import { Badge } from '@/components/ui/badge';
import { Notice } from '@/components/ui/notice';
import { RelativeTime } from '../data-ui';
import { JsonTree } from '../viewers/json-tree';
import {
  DOCUMENT_TEMPLATE,
  checkpointKind,
  checkpointTitle,
  collectionPurpose,
  collectionSpec,
  deriveColumnKeys,
  describeSpec,
  documentFields,
  documentLevel,
  namespaceKind,
  namespaceLabel,
  threadLabel,
  threadName,
  validateDocument,
  validateDocumentId,
  type FieldValue,
} from './document-model';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { dm, navLabel, noun, Say } from '../data-text';
import type { Column, Level, ServiceView } from './types';

function count(value: string | undefined): number | null {
  const n = Number(value);
  return value !== undefined && value !== '' && Number.isFinite(n) ? n : null;
}

/** A count from an attribute, or a dash when the API did not report it. */
/** The fields a collection declares (types, indexes, uniqueness) on one line. */
function DeclaredFields({ entry }: { entry: ResourceEntry }) {
  const t = useTranslations('settings.platform.system.data.services.document');
  const text = useText();
  const spec = collectionSpec(entry);
  if (!spec || (!spec.fields.length && !spec.unique_together.length)) {
    return <span className="data-muted">{t('noneDeclared')}</span>;
  }
  return (
    <span className="data-mono data-document-fields" title={describeSpec(spec).map(text).join('\n')}>
      {spec.fields.map((f) => f.name).join(', ') || t('uniqueGroups', { count: spec.unique_together.length })}
    </span>
  );
}

function Count({ value }: { value: string | undefined }) {
  const n = count(value);
  return <span className="data-num">{n === null ? '—' : formatCount(n)}</span>;
}

function FieldCell({ value }: { value: FieldValue | undefined }) {
  if (value === undefined || value === null || value === '') return <span className="data-document-null">—</span>;
  if (typeof value === 'boolean') return <Badge variant={value ? 'success' : 'neutral'}>{String(value)}</Badge>;
  if (typeof value === 'number') return <span className="data-num">{formatCount(value)}</span>;
  return (
    <span dir="auto" className="data-document-cell own-direction" title={value}>
      {value}
    </span>
  );
}

/** The first few values of a document as key/value chips, the telling ones first. */
function FieldChips({ entry }: { entry: ResourceEntry }) {
  const fields = documentFields(entry);
  const keys = Object.keys(fields);
  if (!keys.length) return entry.attributes.summary ? <>{entry.attributes.summary}</> : null;
  const preferred = ['title', 'name', 'label', 'status', 'state', 'type', 'kind'];
  const ordered = [
    ...preferred.filter((k) => k in fields),
    ...keys.filter((k) => !preferred.includes(k) && fields[k] !== null && fields[k] !== ''),
  ].slice(0, 3);
  return (
    <span className="data-document-chips">
      {ordered.map((key) => (
        <span key={key} className="data-document-chip">
          <span className="data-document-chip-key">{key}</span>
          <span dir="auto" className="data-document-chip-value own-direction">{String(fields[key])}</span>
        </span>
      ))}
      {keys.length > ordered.length && <span className="data-document-chip-more">+{keys.length - ordered.length}</span>}
    </span>
  );
}

function NamespaceCard({ entry }: { entry: ResourceEntry }) {
  const { lead, context } = namespaceLabel(entry.name);
  return (
    <span className="data-document-ns">
      <span className="data-document-ns-lead">{lead}</span>
      {context && <span className="data-document-ns-context">{context}</span>}
    </span>
  );
}

const versionColumn: Column = {
  id: 'version',
  label: dm('services.document.version'),
  width: '76px',
  align: 'end',
  render: (e) => (e.attributes.version ? <Badge mono>v{e.attributes.version}</Badge> : null),
};

const updatedColumn: Column = {
  id: 'updated',
  label: dm('services.document.updated'),
  width: '112px',
  render: (e) => <RelativeTime iso={e.modified} />,
};

/** Columns for the keys most documents of the page share (a table-editor feel). */
export function derivedColumns(entries: ResourceEntry[]): Column[] {
  return deriveColumnKeys(entries).map((key) => ({
    id: `field:${key}`,
    label: key,
    width: 'minmax(96px, 0.45fr)',
    render: (e) => <FieldCell value={documentFields(e)[key]} />,
  }));
}

/** LangGraph saver collections: one row per step (or write), newest first, grouped by thread. */
function checkpointLevel(kind: 'checkpoint' | 'write'): Level {
  if (kind === 'write') {
    return {
      noun: noun('write'),
      columns: [
        {
          id: 'task',
          label: dm('services.document.task'),
          width: 'minmax(120px, 0.6fr)',
          render: (e) => <span className="data-document-cell data-mono">{e.attributes.task || '—'}</span>,
        },
        updatedColumn,
      ],
      groupBy: threadLabel,
      notice: (
        <Notice tone="info">
          <Say text={dm('services.document.writesNotice')} />
        </Notice>
      ),
      emptyTitle: dm('services.document.writesEmptyTitle'),
      emptyText: dm('services.document.writesEmptyText'),
    };
  }
  return {
    noun: noun('checkpoint'),
    columns: [
      {
        id: 'messages',
        label: dm('services.document.messages'),
        width: '92px',
        align: 'end',
        render: (e) => <Count value={e.attributes.messages} />,
      },
      {
        id: 'saved',
        label: dm('services.document.saved'),
        width: '112px',
        render: (e) => <RelativeTime iso={e.attributes.checkpoint_at ?? e.modified} />,
      },
    ],
    groupBy: threadLabel,
    notice: (
      <Notice tone="info">
        <Say text={dm('services.document.checkpointsNotice')} />
      </Notice>
    ),
    emptyTitle: dm('services.document.checkpointsEmptyTitle'),
    emptyText: dm('services.document.checkpointsEmptyText'),
  };
}

function level(depth: number, parent: string, entries?: ResourceEntry[]): Level {
  const checkpoints = depth === 2 ? checkpointKind(parent) : null;
  if (checkpoints) return checkpointLevel(checkpoints);
  if (depth === 0) {
    return {
      noun: noun('namespace'),
      layout: 'cards',
      card: (e) => <NamespaceCard entry={e} />,
      columns: [
        {
          id: 'collections',
          label: dm('services.document.collections'),
          width: '1fr',
          render: (e) => <Count value={e.attributes.collections} />,
        },
        { id: 'kind', label: dm('services.document.origin'), width: '1fr', render: (e) => <Say text={namespaceKind(e.name)} /> },
      ],
      emptyTitle: dm('services.document.namespacesEmptyTitle'),
      emptyText: dm('services.document.namespacesEmptyText'),
    };
  }
  if (depth === 1) {
    return {
      noun: noun('collection'),
      columns: [
        {
          id: 'documents',
          label: navLabel('documents'),
          width: '104px',
          align: 'end',
          render: (e) => <Count value={e.attributes.documents} />,
        },
        {
          id: 'fields',
          label: dm('services.document.declaredFields'),
          width: 'minmax(160px, 1fr)',
          render: (e) => <DeclaredFields entry={e} />,
        },
      ],
      emptyTitle: dm('services.document.collectionsEmptyTitle'),
      emptyText: dm('services.document.collectionsEmptyText'),
    };
  }
  return {
    noun: noun('document'),
    columns: [...(entries ? derivedColumns(entries) : []), versionColumn, updatedColumn],
    emptyTitle: dm('services.document.documentsEmptyTitle'),
    emptyText: dm('services.document.documentsEmptyText'),
  };
}

function DocumentPreview({ detail }: { detail: ResourceDetail }) {
  const t = useTranslations('settings.platform.system.data.services.document');
  const tc = useTranslations('common');
  const text = useText();
  const view = detail.view;
  if (!view || view.type !== 'json') return null;
  const [namespace, collection] = detail.entry.id.split('/').map((s) => decodeURIComponent(s));
  const keys = view.value && typeof view.value === 'object' ? Object.keys(view.value as object).length : 0;
  return (
    <div className="data-document-preview">
      <div className="data-document-path" aria-label={t('location')}>
        <Package size={13} aria-hidden="true" />
        <span>{namespace}</span>
        <ChevronRight size={12} aria-hidden="true" />
        <FolderTree size={13} aria-hidden="true" />
        <span>{collection}</span>
        {collectionPurpose(collection) && <Badge variant="info">{text(collectionPurpose(collection))}</Badge>}
      </div>
      <dl className="data-document-meta">
        <div>
          <dt>{tc('version')}</dt>
          <dd>v{detail.entry.attributes.version ?? '—'}</dd>
        </div>
        <div>
          <dt>{t('fields')}</dt>
          <dd>{formatCount(keys)}</dd>
        </div>
        <div>
          <dt>{tc('created')}</dt>
          <dd>
            <RelativeTime iso={detail.entry.attributes.created_at} />
          </dd>
        </div>
        <div>
          <dt>{tc('updated')}</dt>
          <dd>
            <RelativeTime iso={detail.entry.modified} />
          </dd>
        </div>
      </dl>
      <JsonTree value={(view as { value: unknown }).value} depth={2} />
    </div>
  );
}

export const documentView: ServiceView = {
  name: 'document',
  label: navLabel('documents'),
  description: dm('services.document.description'),
  icon: Braces,
  noun: noun('document'),
  entryIcon: (e) => {
    const at = documentLevel(e.id);
    if (at === 'document' && checkpointKind(e.id)) return checkpointKind(e.id) === 'write' ? PenLine : History;
    return at === 'namespace' ? Package : at === 'collection' ? FolderTree : FileJson;
  },
  nounFor: (e) => {
    const at = documentLevel(e.id);
    if (at === 'namespace') return noun('namespace');
    if (at === 'collection') return noun('collection');
    if (checkpointKind(e.id) === 'checkpoint') return noun('checkpoint');
    if (checkpointKind(e.id) === 'write') return noun('write');
    return noun('document');
  },
  level,
  canCreate: (depth, parent) => {
    if (depth !== 2) return dm('services.document.openCollection');
    return checkpointKind(parent) ? dm('services.document.agentsWrite') : true;
  },
  title: (e) => (documentLevel(e.id) === 'document' && checkpointKind(e.id) ? checkpointTitle(e) : null),
  summary: (e) => {
    if (documentLevel(e.id) !== 'document') return e.attributes.summary;
    const kind = checkpointKind(e.id);
    if (kind === 'checkpoint') {
      return (
        <Say
          text={dm('services.document.checkpointSummary', {
            count: Number(e.attributes.messages ?? 0),
            last: e.attributes.last ?? '',
            hasLast: e.attributes.last ? 'true' : 'false',
          })}
        />
      );
    }
    if (kind === 'write') return e.attributes.summary;
    return <FieldChips entry={e} />;
  },
  badges: (e) => {
    if (documentLevel(e.id) === 'namespace') {
      return (
        <Badge>
          <Say text={namespaceKind(e.name)} />
        </Badge>
      );
    }
    const purpose = documentLevel(e.id) === 'collection' ? collectionPurpose(e.name) : null;
    return purpose ? (
      <Badge variant="info">
        <Say text={purpose} />
      </Badge>
    ) : null;
  },
  facts: (detail) =>
    detail.view?.type === 'checkpoint'
      ? [
          { label: dm('services.document.thread'), value: <Say text={threadName(detail.entry)} /> },
          {
            label: dm('services.document.saved'),
            value: <RelativeTime iso={detail.entry.attributes.checkpoint_at ?? detail.entry.modified} />,
          },
        ]
      : [
          { label: dm('services.document.version'), value: `v${detail.entry.attributes.version ?? '—'}` },
          { label: dm('services.document.fields'), value: detail.entry.attributes.keys ?? '—' },
          { label: dm('services.document.updated'), value: <RelativeTime iso={detail.entry.modified} /> },
        ],
  // Too large for a structured view: the generic preview shows the text.
  preview: (detail) => (detail.view?.type === 'json' ? <DocumentPreview detail={detail} /> : null),
  createLabel: dm('services.document.create'),
  editor: {
    language: () => 'json',
    template: () => DOCUMENT_TEMPLATE,
    validate: validateDocument,
    namePlaceholder: 'document-id',
    validateName: validateDocumentId,
  },
  deleteWarning: (e) => {
    if (documentLevel(e.id) === 'collection') {
      const n = count(e.attributes.documents);
      return n === null
        ? dm('services.document.dropCollectionAll', { name: e.name })
        : dm('services.document.dropCollection', { name: e.name, count: n });
    }
    return dm('services.document.removeDocument', { name: e.name });
  },
};
