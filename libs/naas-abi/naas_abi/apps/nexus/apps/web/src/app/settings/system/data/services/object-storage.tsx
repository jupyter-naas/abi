'use client';

import {
  File,
  FileArchive,
  FileCode,
  FileImage,
  FileJson,
  FileSpreadsheet,
  FileText,
  Folder,
  HardDrive,
  type LucideIcon,
} from 'lucide-react';
import { detectLanguage, formatBytes, isImage } from '../data-model';
import type { ResourceEntry } from '../data-types';
import { RelativeTime } from '../data-ui';
import { dm, navLabel, noun, Say } from '../data-text';
import type { Text } from '@/i18n/message';
import type { ServiceView } from './types';

const CODE = /\.(py|ts|tsx|js|jsx|mjs|go|rs|java|sh|sql|yaml|yml|toml|ini|html|css|xml)$/i;

export function fileIcon(entry: ResourceEntry): LucideIcon {
  if (entry.kind === 'container') return Folder;
  const name = entry.name.toLowerCase();
  const type = entry.attributes.media_type ?? '';
  if (isImage(name, type)) return FileImage;
  if (name.endsWith('.json') || name.endsWith('.jsonl') || type.includes('json')) return FileJson;
  if (/\.(csv|tsv|xlsx?|parquet)$/.test(name)) return FileSpreadsheet;
  if (/\.(zip|gz|tgz|tar|bz2|7z)$/.test(name)) return FileArchive;
  if (CODE.test(name)) return FileCode;
  if (/\.(md|txt|log|ttl|nt|rdf|pdf|docx?)$/.test(name) || type.startsWith('text/')) return FileText;
  return File;
}

function kindLabel(entry: ResourceEntry): Text {
  if (entry.kind === 'container') return dm('services.objectStorage.folder');
  const ext = entry.name.includes('.') ? entry.name.split('.').pop() : '';
  return ext ? ext.toUpperCase() : (entry.attributes.media_type ?? dm('services.objectStorage.file'));
}

export const objectStorageView: ServiceView = {
  name: 'object_storage',
  label: navLabel('objectStorage'),
  description: dm('services.objectStorage.description'),
  icon: HardDrive,
  noun: noun('file'),
  entryIcon: fileIcon,
  nounFor: (entry) => (entry.kind === 'container' ? noun('folder') : noun('file')),
  level: () => ({
    noun: noun('item'),
    columns: [
      {
        id: 'kind',
        label: dm('columns.kind'),
        width: '88px',
        render: (e) => (
          <span className="data-muted">
            <Say text={kindLabel(e)} />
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
      { id: 'modified', label: dm('columns.modified'), width: '120px', render: (e) => <RelativeTime iso={e.modified} /> },
    ],
    emptyTitle: dm('services.objectStorage.emptyTitle'),
    emptyText: dm('services.objectStorage.emptyText'),
  }),
  facts: (detail) => [
    { label: dm('columns.size'), value: formatBytes(detail.entry.size) },
    { label: dm('columns.type'), value: detail.entry.attributes.media_type ?? <Say text={kindLabel(detail.entry)} /> },
    { label: dm('columns.modified'), value: <RelativeTime iso={detail.entry.modified} /> },
  ],
  createLabel: dm('services.objectStorage.create'),
  acceptsDrops: true,
  editor: {
    language: (id) => detectLanguage(id),
    namePlaceholder: 'notes.md',
    allowUpload: true,
  },
  deleteWarning: () => dm('services.objectStorage.deleteWarning'),
};
