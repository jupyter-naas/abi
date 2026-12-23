'use client';

import { useEffect, useMemo, useState, type MouseEvent } from 'react';
import { createPortal } from 'react-dom';
import {
  BrainCircuit, ChevronRight, Box, LayoutGrid,
  BookOpen, FileCode, Folder,
} from 'lucide-react';
import { useRouter, useSearchParams, usePathname } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { msg, UserError } from '@/i18n/message';
import { OntologyDictionary } from './ontology-dictionary';
import { cn } from '@/lib/utils';
import { useOntologyStore } from '@/stores/ontology';
import { useWorkspaceStore } from '@/stores/workspace';
import { ontologyBrowser } from '@/lib/ontology-navigation';
import { dashboardRoute } from '@/lib/ontology-dashboard';
import { fetchOntologyList } from '@/components/ontology/use-ontology-inventory';
import './search-picker.css';
import { CollapsibleSection } from './collapsible-section';
import { pastInlineEnd } from '../beside';
import { getWorkspacePath } from './utils';
import { useOntologyTreeKeyboard } from '@/hooks/use-ontology-tree-keyboard';

type OntologyFile = {
  name: string;
  path: string;
  moduleName: string;
  submoduleName?: string;
  description?: string;
};

type OntologyFileApiItem = {
  name?: string;
  path?: string;
  module_name?: string;
  moduleName?: string;
  submodule_name?: string | null;
  submoduleName?: string | null;
  description?: string | null;
};

type ModuleSubmoduleGroup = {
  moduleName: string;
  filesWithoutSubmodule: OntologyFile[];
  submodules: Array<[string, OntologyFile[]]>;
};

export function OntologySection({ collapsed, detailOnly }: { collapsed: boolean; detailOnly?: boolean }) {
  const t = useTranslations('shell.sidebar.ontology');
  const tc = useTranslations('common');
  const keyboard = useOntologyTreeKeyboard();
  const router = useRouter();
  const searchParams = useSearchParams();
  const routeQuery = searchParams?.toString() || '';
  const pathname = usePathname();
  const dictionaryMode = ontologyBrowser(routeQuery) === 'dictionary';
  const [ontologyFiles, setOntologyFiles] = useState<OntologyFile[]>([]);
  const [expandedOntologyModules, setExpandedOntologyModules] = useState<string[]>([]);
  const [expandedOntologySubmodules, setExpandedOntologySubmodules] = useState<string[]>([]);
  const [loadingOntologyFiles, setLoadingOntologyFiles] = useState(false);
  const [filesWorkspaceId, setFilesWorkspaceId] = useState<string | null>(null);
  // The files' read failed: said in the page's language where it shows.
  const [filesFailed, setFilesFailed] = useState(false);
  const filesError = filesFailed ? t('filesLoadFailed') : null;
  // A file without a module groups under '' and shows as Unknown module.
  const moduleLabel = (name: string) => name || t('unknownModule');
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const {
    graphRefreshTrigger,
    referenceOntologies,
    expandedReferences,
    toggleReference,
    selectedOntologyPath,
    setSelectedOntologyPath,
  } = useOntologyStore();
  const [ontologyTooltip, setOntologyTooltip] = useState<{
    name: string;
    description: string;
    position: { top: number; start: number };
  } | null>(null);

  const showOntologyTooltip = (
    event: MouseEvent<HTMLButtonElement>,
    name: string,
    description: string
  ) => {
    const rect = event.currentTarget.getBoundingClientRect();
    setOntologyTooltip({
      name,
      description,
      position: {
        top: rect.top,
        start: pastInlineEnd(event.currentTarget, 8, rect),
      },
    });
  };

  const groupedOntologyFiles = useMemo(() => {
    const grouped = new Map<string, OntologyFile[]>();
    for (const ontologyFile of ontologyFiles) {
      if (!grouped.has(ontologyFile.moduleName)) {
        grouped.set(ontologyFile.moduleName, []);
      }
      grouped.get(ontologyFile.moduleName)?.push(ontologyFile);
    }
    return Array.from(grouped.entries());
  }, [ontologyFiles]);

  const groupedByModuleAndSubmodule = useMemo<ModuleSubmoduleGroup[]>(() => (
    groupedOntologyFiles.map(([moduleName, moduleFiles]: [string, OntologyFile[]]) => {
      const filesWithoutSubmodule = moduleFiles.filter((file) => !file.submoduleName);
      const submodulesMap = new Map<string, OntologyFile[]>();
      for (const file of moduleFiles) {
        if (!file.submoduleName) {
          continue;
        }
        if (!submodulesMap.has(file.submoduleName)) {
          submodulesMap.set(file.submoduleName, []);
        }
        submodulesMap.get(file.submoduleName)?.push(file);
      }
      const submodules = Array.from(submodulesMap.entries()).sort(([a], [b]) => (
        a.localeCompare(b, undefined, { sensitivity: 'base' })
      ));
      return { moduleName, filesWithoutSubmodule, submodules };
    })
  ), [groupedOntologyFiles]);

  useEffect(() => {
    let cancelled = false;
    const fetchOntologyFiles = async () => {
      setLoadingOntologyFiles(true);
      setFilesFailed(false);
      try {
        if (!currentWorkspaceId) throw new UserError(msg('shell.sidebar.ontology.noWorkspace'));
        const files: OntologyFileApiItem[] = await fetchOntologyList(currentWorkspaceId, graphRefreshTrigger);
        const normalizedFiles: OntologyFile[] = files.reduce((acc: OntologyFile[], file: OntologyFileApiItem) => {
          if (typeof file?.name !== 'string' || typeof file?.path !== 'string') {
            return acc;
          }
          acc.push({
            name: file.name,
            path: file.path,
            moduleName: file.module_name || file.moduleName || '',
            submoduleName: file.submodule_name || file.submoduleName || undefined,
            description: file.description || undefined,
          });
          return acc;
        }, []).sort((a: OntologyFile, b: OntologyFile) =>
            a.moduleName.localeCompare(b.moduleName, undefined, { sensitivity: 'base' })
            || a.name.localeCompare(b.name, undefined, { sensitivity: 'base' })
          );
        if (cancelled) return;
        setOntologyFiles(normalizedFiles);
        setFilesWorkspaceId(currentWorkspaceId);

        setExpandedOntologyModules(
          Array.from(new Set(normalizedFiles.map((file) => file.moduleName)))
        );
        setExpandedOntologySubmodules(
          Array.from(
            new Set(
              normalizedFiles
                .filter((file) => file.submoduleName)
                .map((file) => `${file.moduleName}::${file.submoduleName}`)
            )
          )
        );
      } catch (error) {
        if (cancelled) return;
        setFilesWorkspaceId(currentWorkspaceId);
        setFilesFailed(true);
        console.error('Failed to fetch ontology files:', error);
        setOntologyFiles([]);
        setExpandedOntologyModules([]);
        setExpandedOntologySubmodules([]);
      } finally {
        if (!cancelled) setLoadingOntologyFiles(false);
      }
    };

    fetchOntologyFiles();
    return () => { cancelled = true; };
  }, [currentWorkspaceId, graphRefreshTrigger]);

  useEffect(() => {
    if (pathname !== getWorkspacePath(currentWorkspaceId, '/ontology')) return;
    if (filesWorkspaceId !== currentWorkspaceId || loadingOntologyFiles || filesFailed) return;
    const route = new URLSearchParams(routeQuery);
    const selected = route.get('ontology');
    const valid = ontologyFiles.some(file => file.path === selected);
    setSelectedOntologyPath(valid ? selected : null);
    if (!dictionaryMode && !selected && ontologyFiles.length) {
      route.set('browser', 'files');
      route.set('ontology', ontologyFiles[0].path);
      router.replace(`?${route}`, { scroll: false });
    }
  }, [currentWorkspaceId, dictionaryMode, filesFailed, filesWorkspaceId, loadingOntologyFiles, ontologyFiles, pathname, routeQuery, router, setSelectedOntologyPath]);

  function openFile(path: string) {
    const params = new URLSearchParams(routeQuery);
    params.set('browser', 'files');
    params.set('view', 'network');
    params.set('ontology', path);
    params.delete('term'); params.delete('termType');
    router.push(getWorkspacePath(currentWorkspaceId, `/ontology?${params}`), { scroll: false });
  }

  return (
    <CollapsibleSection
      id="ontology"
      icon={<BrainCircuit size={18} />}
      label={tc('ontology')}
      description={t('description')}
      href={getWorkspacePath(currentWorkspaceId, '/ontology')}
      collapsed={collapsed}
      detailOnly={detailOnly}
    >
      <button type="button" className="shell-sidebar-home" aria-current={searchParams?.get('view') === 'overview' ? 'page' : undefined}
        onClick={() => router.push(getWorkspacePath(currentWorkspaceId, `/ontology?${dashboardRoute(routeQuery)}`), {scroll: false})}>
        <LayoutGrid size={14} aria-hidden="true" /><span>{t('dashboard')}</span>
      </button>
      {!dictionaryMode && <h2 className="px-2 pb-2 pt-2 text-[13px] font-medium">{tc('files')}</h2>}
      {ontologyTooltip && typeof document !== 'undefined' && createPortal(
        <div
          className="fixed z-[100] whitespace-nowrap rounded-md border border-border bg-popover px-3 py-2 text-sm shadow-lg animate-in fade-in-0 zoom-in-95 duration-100"
          style={{
            top: ontologyTooltip.position.top,
            insetInlineStart: ontologyTooltip.position.start,
          }}
        >
          <p className="font-medium">{ontologyTooltip.name}</p>
          <p className="text-xs text-muted-foreground">{ontologyTooltip.description}</p>
        </div>,
        document.body
      )}

      {dictionaryMode ? <OntologyDictionary files={filesWorkspaceId === currentWorkspaceId ? ontologyFiles : []} filesLoading={loadingOntologyFiles || filesWorkspaceId !== currentWorkspaceId} filesError={filesWorkspaceId === currentWorkspaceId ? filesError : null} /> : <>
      {/* Ontologies by module */}
      <nav {...keyboard} aria-label={t('filesTree')} className="space-y-0.5">
        {groupedByModuleAndSubmodule.map((group: ModuleSubmoduleGroup) => {
          const { moduleName, filesWithoutSubmodule, submodules } = group;
          const moduleExpanded = expandedOntologyModules.includes(moduleName);
          return (
            <div key={moduleName} data-ontology-tree-row className="space-y-0.5">
              <button data-ontology-tree-item={`module:${moduleName}`} data-ontology-tree-toggle aria-expanded={moduleExpanded}
                onClick={() => setExpandedOntologyModules((prev: string[]) => (
                  prev.includes(moduleName)
                    ? prev.filter((value: string) => value !== moduleName)
                    : [...prev, moduleName]
                ))}
                className="flex w-full items-center gap-1 rounded-md px-2 py-1 text-start text-xs font-medium text-muted-foreground transition-colors hover:bg-workspace-accent-10 hover:text-foreground"
              >
                <ChevronRight
                  size={10}
                  className={cn('flex-shrink-0 transition-transform', moduleExpanded && 'rotate-90')}
                />
                <Folder size={12} className="shrink-0" /><span className="flex-1 truncate">{moduleLabel(moduleName)}</span>
                <span className="text-xs text-muted-foreground">
                  {filesWithoutSubmodule.length + submodules.reduce(
                    (acc: number, entry: [string, OntologyFile[]]) => acc + entry[1].length,
                    0
                  )}
                </span>
              </button>
              {moduleExpanded && (
                <div className="ms-4 space-y-0.5">
                  {filesWithoutSubmodule.map((ontologyFile: OntologyFile) => (
                    (() => {
                      const isSelected = selectedOntologyPath === ontologyFile.path;
                      const ontologyDescription = ontologyFile.description
                        || t('fileDescription', { module: moduleLabel(ontologyFile.moduleName), path: ontologyFile.path });
                      return (
                        <button
                          key={`${moduleName}:${ontologyFile.path}`}
                          data-ontology-tree-row data-ontology-tree-item={ontologyFile.path} data-ontology-tree-select
                          onClick={() => openFile(ontologyFile.path)}
                          className={cn(
                            "flex w-full items-center gap-2 rounded-md px-2 py-1 text-start text-xs leading-[18px] transition-colors hover:bg-workspace-accent-10",
                            isSelected && "bg-workspace-accent-10 text-workspace-accent"
                          )}
                          onMouseEnter={(event) => showOntologyTooltip(
                            event,
                            ontologyFile.name,
                            ontologyDescription
                          )}
                          onMouseLeave={() => setOntologyTooltip(null)}
                          aria-current={isSelected ? 'page' : undefined}
                        >
                          <FileCode size={12} className="flex-shrink-0 text-workspace-accent" />
                          <span className="min-w-0 flex-1"><span className="block truncate font-mono text-xs leading-[18px]">{ontologyFile.path.split(/[\\/]/).pop()}</span><span className="block truncate text-xs text-muted-foreground">{ontologyFile.name}</span></span>
                        </button>
                      );
                    })()
                  ))}
                  {submodules.map((entry: [string, OntologyFile[]]) => {
                    const [submoduleName, submoduleFiles] = entry;
                    const submoduleKey = `${moduleName}::${submoduleName}`;
                    const submoduleExpanded = expandedOntologySubmodules.includes(submoduleKey);
                    return (
                      <div key={submoduleKey} data-ontology-tree-row className="space-y-0.5">
                        <button data-ontology-tree-item={`module:${submoduleKey}`} data-ontology-tree-toggle aria-expanded={submoduleExpanded}
                          onClick={() => setExpandedOntologySubmodules((prev: string[]) => (
                            prev.includes(submoduleKey)
                              ? prev.filter((value: string) => value !== submoduleKey)
                              : [...prev, submoduleKey]
                          ))}
                          className="flex w-full items-center gap-1 rounded-md px-2 py-1 text-start text-xs text-muted-foreground transition-colors hover:bg-workspace-accent-10 hover:text-foreground"
                        >
                          <ChevronRight
                            size={10}
                            className={cn('flex-shrink-0 transition-transform', submoduleExpanded && 'rotate-90')}
                          />
                          <Folder size={12} className="shrink-0" /><span className="flex-1 truncate">{submoduleName}</span>
                          <span className="text-xs text-muted-foreground">{submoduleFiles.length}</span>
                        </button>
                        {submoduleExpanded && (
                          <div className="ms-4 space-y-0.5">
                            {submoduleFiles.map((ontologyFile: OntologyFile) => (
                              (() => {
                                const isSelected = selectedOntologyPath === ontologyFile.path;
                                const ontologyDescription = ontologyFile.description
                                  || t('submoduleFileDescription', { module: moduleLabel(ontologyFile.moduleName), submodule: submoduleName, path: ontologyFile.path });
                                return (
                                  <button
                                    key={`${submoduleKey}:${ontologyFile.path}`}
                                    data-ontology-tree-row data-ontology-tree-item={ontologyFile.path} data-ontology-tree-select
                                    onClick={() => openFile(ontologyFile.path)}
                                    className={cn(
                                      "flex w-full items-center gap-2 rounded-md px-2 py-1 text-start text-xs leading-[18px] transition-colors hover:bg-workspace-accent-10",
                                      isSelected && "bg-workspace-accent-10 text-workspace-accent"
                                    )}
                                    onMouseEnter={(event) => showOntologyTooltip(
                                      event,
                                      ontologyFile.name,
                                      ontologyDescription
                                    )}
                                    onMouseLeave={() => setOntologyTooltip(null)}
                                    aria-current={isSelected ? 'page' : undefined}
                                  >
                                    <FileCode size={12} className="flex-shrink-0 text-workspace-accent" />
                                    <span className="min-w-0 flex-1"><span className="block truncate font-mono text-xs leading-[18px]">{ontologyFile.path.split(/[\\/]/).pop()}</span><span className="block truncate text-xs text-muted-foreground">{ontologyFile.name}</span></span>
                                  </button>
                                );
                              })()
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
        {!loadingOntologyFiles && !filesError && filesWorkspaceId === currentWorkspaceId && ontologyFiles.length === 0 && (
          <p className="px-2 py-1 text-xs text-muted-foreground">{t('noFiles')}</p>
        )}
        {filesError && <p role="alert" className="px-2 py-1 text-xs text-destructive">{filesError}</p>}
        {loadingOntologyFiles && (
          <p className="px-2 py-1 text-xs text-muted-foreground">{t('loadingOntologies')}</p>
        )}
      </nav>

      {/* Reference Ontologies */}
      {referenceOntologies.length > 0 && (
        <div className="space-y-0.5 border-t border-border/50 pt-2 mt-2">
          <p className="px-2 py-1 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
            {t('references', { count: referenceOntologies.length })}
          </p>
          {referenceOntologies.map((ref) => {
            const isExpanded = expandedReferences.includes(ref.id);
            return (
              <div key={ref.id} className="space-y-0.5">
                <button
                  onClick={() => toggleReference(ref.id)}
                  className="group flex w-full items-center gap-1 rounded-md px-2 py-1 text-start text-xs leading-[18px] transition-colors hover:bg-workspace-accent-10"
                >
                  <ChevronRight
                    size={10}
                    className={cn('flex-shrink-0 transition-transform', isExpanded && 'rotate-90')}
                  />
                  <BookOpen size={12} className="flex-shrink-0 text-amber-500" />
                  <span className="flex-1 truncate font-medium">{ref.name}</span>
                  <span className="text-xs text-muted-foreground">
                    {t('referenceCounts', { classes: ref.classes.length, properties: ref.properties.length })}
                  </span>
                </button>
                {isExpanded && (
                  <div className="ms-4 space-y-0.5 text-xs">
                    {ref.classes.slice(0, 10).map((cls) => (
                      <button
                        key={cls.iri}
                        onClick={() => {
                          const params = new URLSearchParams({
                            view: 'create-entity',
                            baseClass: cls.iri,
                          });
                          router.push(getWorkspacePath(currentWorkspaceId, `/ontology?${params.toString()}`));
                        }}
                        className="flex w-full items-center gap-2 rounded-md px-2 py-0.5 text-start transition-colors hover:bg-workspace-accent-10"
                        title={cls.definition || cls.iri}
                      >
                        <Box size={10} className="flex-shrink-0 text-blue-400" />
                        <span className="flex-1 truncate">{cls.label}</span>
                      </button>
                    ))}
                    {ref.classes.length > 10 && (
                      <p className="px-2 py-0.5 text-xs text-muted-foreground">
                        {t('moreClasses', { count: ref.classes.length - 10 })}
                      </p>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      </>}
    </CollapsibleSection>
  );
}
