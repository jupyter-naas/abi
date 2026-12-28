'use client';

import './source-control.css';

import { BookMarked, Building2, GitBranch, Globe, Lock } from 'lucide-react';
import { detectLanguage, formatBytes } from '../data-model';
import type { ResourceDetail, ResourceEntry } from '../data-types';
import { Badge } from '@/components/ui/badge';
import { RelativeTime } from '../data-ui';
import { fileIcon } from './object-storage';
import { MarkdownView } from './source-control-markdown';
import { useTranslations } from 'next-intl';
import { msg } from '@/i18n/message';
import { dm, navLabel, noun, Say } from '../data-text';
import type { ServiceView } from './types';

function depthOf(entry: ResourceEntry): number {
  return entry.id.split('/').length;
}

function isRepository(entry: ResourceEntry): boolean {
  return entry.kind === 'container' && depthOf(entry) === 2;
}

function pathInRepo(id: string): string {
  return id.split('/').slice(2).join('/');
}

function extension(name: string): string {
  return name.includes('.') ? (name.split('.').pop() ?? '').toUpperCase() : '';
}

function RepositoryBadges({ entry }: { entry: ResourceEntry }) {
  const t = useTranslations('settings.platform.system.data.services.sourceControl');
  const a = entry.attributes;
  return (
    <>
      {a.visibility === 'public' ? (
        <Badge variant="info">
          <Globe size={11} aria-hidden="true" /> {t('public')}
        </Badge>
      ) : (
        <Badge>
          <Lock size={11} aria-hidden="true" /> {t('private')}
        </Badge>
      )}
      {a.default_branch && (
        <Badge mono>
          <GitBranch size={11} aria-hidden="true" /> {a.default_branch}
        </Badge>
      )}
      {a.empty === 'yes' && <Badge variant="warning">{t('empty')}</Badge>}
    </>
  );
}

/** Rendered Markdown for README-like files; ``null`` lets the generic preview show code. */
function markdownPreview(detail: ResourceDetail) {
  const content = detail.content;
  if (!content || content.encoding !== 'text') return null;
  if (!/\.(md|markdown)$/i.test(detail.entry.name)) return null;
  return <MarkdownView text={content.text ?? ''} />;
}

export const sourceControlView: ServiceView = {
  name: 'source_control',
  label: navLabel('sourceControl'),
  description: dm('services.sourceControl.description'),
  icon: GitBranch,
  noun: noun('file'),
  entryIcon: (entry) => {
    const depth = depthOf(entry);
    if (depth === 1) return Building2;
    if (depth === 2 && entry.kind === 'container') return BookMarked;
    return fileIcon(entry);
  },
  nounFor: (entry) => {
    const depth = depthOf(entry);
    if (depth === 1) return noun('owner');
    if (isRepository(entry)) return noun('repository');
    return entry.kind === 'container' ? noun('folder') : noun('file');
  },
  canCreate: (depth) => (depth >= 2 ? true : dm('services.sourceControl.openRepository')),
  level: (depth) => {
    if (depth === 0) {
      return {
        noun: noun('owner'),
        layout: 'cards',
        columns: [
          {
            id: 'repositories',
            label: dm('services.sourceControl.repositories'),
            width: '1fr',
            render: (e) => <span className="data-num">{e.attributes.repositories ?? '—'}</span>,
          },
        ],
        emptyTitle: dm('services.sourceControl.ownersEmptyTitle'),
        emptyText: dm('services.sourceControl.ownersEmptyText'),
      };
    }
    if (depth === 1) {
      return {
        noun: noun('repository'),
        layout: 'cards',
        card: (entry) =>
          entry.attributes.description ? (
            <p dir="auto" className="data-scm-description own-direction">{entry.attributes.description}</p>
          ) : (
            <p className="data-scm-description data-muted">
              <Say text={dm('services.sourceControl.noDescription')} />
            </p>
          ),
        columns: [{ id: 'updated', label: msg('common.updated'), width: '1fr', render: (e) => <RelativeTime iso={e.modified} /> }],
        emptyTitle: dm('services.sourceControl.repositoriesEmptyTitle'),
        emptyText: dm('services.sourceControl.repositoriesEmptyText'),
      };
    }
    return {
      noun: noun('item'),
      columns: [
        {
          id: 'kind',
          label: dm('columns.kind'),
          width: '80px',
          render: (e) => (
            <span className="data-muted">
              {e.kind === 'container' ? (
                <Say text={dm('services.objectStorage.folder')} />
              ) : (
                extension(e.name) || <Say text={dm('services.objectStorage.file')} />
              )}
            </span>
          ),
        },
        {
          id: 'size',
          label: dm('columns.size'),
          width: '88px',
          align: 'end',
          render: (e) => <span className="data-num">{e.kind === 'item' ? formatBytes(e.size) : ''}</span>,
        },
      ],
      emptyTitle: dm('services.objectStorage.emptyTitle'),
      emptyText: dm('services.sourceControl.folderEmptyText'),
    };
  },
  badges: (entry) => (isRepository(entry) ? <RepositoryBadges entry={entry} /> : null),
  facts: (detail) => [
    { label: dm('services.sourceControl.repository'), value: <span className="data-mono">{detail.entry.id.split('/').slice(0, 2).join('/')}</span> },
    { label: dm('services.sourceControl.path'), value: <span className="data-mono">{pathInRepo(detail.entry.id)}</span> },
    { label: dm('columns.size'), value: formatBytes(detail.entry.size) },
  ],
  preview: (detail) => markdownPreview(detail),
  createLabel: dm('services.objectStorage.create'),
  acceptsDrops: true,
  editor: {
    language: (id) => detectLanguage(id),
    namePlaceholder: 'docs/notes.md',
    allowUpload: true,
    validateName: (name) =>
      /(^\/)|(\/$)|(^|\/)\.\.?(\/|$)|\\/.test(name.trim()) ? dm('services.sourceControl.relativePath') : null,
  },
  deleteWarning: (entry) =>
    isRepository(entry) ? dm('services.sourceControl.deleteRepository') : dm('services.sourceControl.deleteFile'),
};
