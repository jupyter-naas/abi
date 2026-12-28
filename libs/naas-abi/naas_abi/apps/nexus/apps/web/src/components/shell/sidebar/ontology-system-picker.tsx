'use client';

import { useMemo, useRef, useEffect } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useOntologyDictionaryStore } from '@/stores/ontology-dictionary';
import { useWorkspaceStore } from '@/stores/workspace';
import { buildOntologySystems } from '@/lib/ontology-system-graph';
import { selectedSystems, systemFilterRoute } from '@/lib/ontology-system-filter';
import { SearchPicker } from './search-picker';
import { getWorkspacePath } from './utils';

/** The same full-width checkbox picker as ontology files. Checking All systems stays on the current page. */
export function OntologySystemPicker() {
  const t = useTranslations('shell.sidebar.ontology.systemPicker');
  const router = useRouter();
  const params = useSearchParams();
  const query = params?.toString() || '';
  const workspaceId = useWorkspaceStore(state => state.currentWorkspaceId);
  const dictionary = useOntologyDictionaryStore();
  const ready = dictionary.workspaceId === workspaceId;
  const systems = useMemo(() => ready ? buildOntologySystems(dictionary.terms) : [], [ready, dictionary.terms]);
  const value = selectedSystems(query);
  const latestQuery = useRef(query);
  useEffect(() => { latestQuery.current = query; }, [query]);
  function toggle(id?: string) {
    const current = selectedSystems(latestQuery.current);
    const next = !id ? [] : current.includes(id) ? current.filter(value => value !== id) : [...current, id];
    const route = systemFilterRoute(latestQuery.current, next);
    latestQuery.current = route.toString();
    router.push(getWorkspacePath(workspaceId, `/ontology?${route}`), {scroll: false});
  }
  const label = !value.length ? t('all') : value.length === 1 ? systems.find(system => system.term.id === value[0])?.term.name || t('selectedOne') : t('selected', { count: value.length });
  return <SearchPicker key={workspaceId} items={systems.map(system => ({value: system.term.id, label: system.term.name, detail: t('processes', { count: system.processes.length })}))}
      value={value} onToggle={toggle} onClear={() => toggle()} loading={!ready || dictionary.loading} error={ready ? dictionary.error : null}
      label={label} noun={t('noun')} allLabel={t('all')} />;
}
