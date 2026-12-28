'use client';

import { useTranslations } from 'next-intl';
import type { DictionaryFile } from '@/lib/ontology-file-filter';
import { SearchPicker } from './search-picker';

/** The search row: the ontology's name, and under it the module and the file. */
export function ontologyFileOption(file: DictionaryFile) {
  const filename = file.path.split('/').pop() || file.path;
  const name = file.name || filename;
  const detail = `${file.moduleName} · ${filename}`;
  return { value: file.path, label: name, detail, title: `${name}\n${detail}` };
}

export function OntologyFilePicker({ files, value, ...props }: {
  files: DictionaryFile[];
  value: string[];
  onToggle: (path: string) => void;
  onClear: () => void;
  loading: boolean;
  error: string | null;
}) {
  const t = useTranslations('shell.sidebar.ontology.filePicker');
  const selected = value.length === 1 ? files.find(file => file.path === value[0]) : undefined;
  const label = !value.length ? t('all') : value.length === 1 ? ontologyFileOption(selected || { path: value[0], name: '', moduleName: '' }).label : t('selected', { count: value.length });
  return <SearchPicker {...props} value={value} label={label} noun={t('noun')} allLabel={t('all')}
    items={files.map(ontologyFileOption)} />;
}
