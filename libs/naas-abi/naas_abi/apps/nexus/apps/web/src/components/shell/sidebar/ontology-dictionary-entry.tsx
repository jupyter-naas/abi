'use client';

import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useOntologyDictionaryStore } from '@/stores/ontology-dictionary';
import { useOntologyIconsStore } from '@/stores/ontology-icons';
import { useWorkspaceStore } from '@/stores/workspace';
import { ImageSquare } from '@/components/image-square';
import { OntologyTopicIcon } from '@/components/ontology/ontology-topic-icon';
import { isMaterialIconValue, uploadObjectImage } from '@/lib/image-square';
import { instanceImageValue } from '@/lib/instance-image';
import { iconTarget, iconTargetKey } from '@/lib/ontology-icon-library';
import '@/components/ontology/ontology-detail.css';
import { OntologyTermNetworkBlock } from '@/components/ontology/ontology-term-network-block';
import { OntologyUsedIn } from '@/components/ontology/ontology-used-in';
import { classProperties, classRestrictions } from '@/lib/ontology-class-properties';
import { referencedClasses } from '@/lib/ontology-bfo-groups';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { ontologyBrowser, termRoute, termTabs } from '@/lib/ontology-navigation';
import { termPageRoute } from '@/lib/ontology-page';
import { dictionaryKindLabel } from '@/lib/ontology-dictionary-tree';
import { ArrowLeft, BookOpen, FileCode, RefreshCw } from 'lucide-react';
import { BFO_BUCKET_BY_TYPE, BFO_BUCKET_BY_URI } from '@/lib/bfo-buckets';
import { bfoBucketResolver } from '@/lib/detail-network';
import { cn } from '@/lib/utils';
import { Card } from '@/components/ui/card';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import { InstanceHeader } from '@/components/access/instance-header';
import '@/app/account/profile/profile.css';
import '@/app/organizations/[orgId]/settings/general/general.css';
import '@/components/access/instance-header.css';
import '@/components/access/policies/policies.css';
import './ontology-dictionary-entry.css';

function profileField(id: string, label: string, children: ReactNode, fullWidth = false) {
  return (
    <div className={cn('account-profile-field', fullWidth && 'access-policy-description-field')}>
      <span className="account-profile-field-label" id={`${id}-label`}>{label}</span>
      <div className="ontology-term-field-value text-sm leading-6" id={id} aria-labelledby={`${id}-label`}>{children}</div>
    </div>
  );
}

/** A text field shown as on the profile form, not editable yet. */
function readOnlyText(id: string, label: string, value: string, multiline = false) {
  const shared = {
    id,
    value,
    readOnly: true,
    'aria-readonly': true as const,
    placeholder: 'Not specified',
    className: 'account-profile-field-input account-profile-field-input-readonly',
  };
  return (
    <div className={cn('account-profile-field', multiline && 'access-policy-description-field')}>
      <label className="account-profile-field-label" htmlFor={id}>{label}</label>
      {multiline
        ? <textarea {...shared} rows={3} className={cn(shared.className, 'ontology-term-field-area')} />
        : <input type="text" {...shared} />}
    </div>
  );
}

/** `panel`: sidebar dictionary pane (padded). `page`: the term's own page (flush with the page body). */
export function OntologyDictionaryEntry({
  context,
  layout = 'panel',
  showBack = true,
}: {
  context?: { workspaceId: string; termId: string; basePath: string };
  layout?: 'panel' | 'page';
  /** The page chrome owns the back control when this is false. */
  showBack?: boolean;
} = {}) {
  const router = useRouter();
  const routeParams = useSearchParams();
  const currentWorkspaceId = useWorkspaceStore(state => state.currentWorkspaceId);
  const workspaceId = context?.workspaceId || currentWorkspaceId;
  const icons = useOntologyIconsStore();
  useEffect(() => { if (workspaceId) void icons.load(workspaceId); }, [workspaceId, icons.load]);
  const params = context ? new URLSearchParams({ browser: 'dictionary', view: 'classes', term: context.termId, termType: 'entity' }) : routeParams;
  const { terms, ontologies, loading, error, workspaceId: loadedWorkspace, errors, refreshBfoBucket } = useOntologyDictionaryStore();
  const resolveBucket = useMemo(() => bfoBucketResolver(terms, { entityFallback: true }), [terms]);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const scope = ontologyBrowser(params?.toString() || '') === 'dictionary' ? null : params?.get('ontology');
  const termId = params?.get('term');
  const termType = params?.get('termType');
  const fileScope = params?.get('dashboardFile') || params?.get('dictionaryFile') || scope;
  const term = useMemo(() => {
    if (loadedWorkspace !== workspaceId) return undefined;
    if (termType === 'ontology' && termId) {
      const declaration = ontologies.find((item) => item.id === termId && (!fileScope || item.sources?.some((source) => source.path === fileScope)));
      return declaration as DictionaryTerm | undefined;
    }
    const declared = terms.find(item => item.id === termId && item.type === termType && (!scope || item.sources?.some(source => source.path === scope)));
    if (declared || !scope || termType !== 'entity') return declared;
    // A class the file only points at through a restriction (abi:GeospatialRegion in PeopleOntology).
    return referencedClasses(terms.filter(item => item.sources?.some(source => source.path === scope)), terms, [scope]).find(item => item.id === termId);
  }, [loadedWorkspace, workspaceId, terms, ontologies, termId, termType, scope, fileScope]);
  const linkedTerm = (id: string, name: string, kind?: DictionaryTerm['type']) => {
    const target = terms.find(item => item.id === id && (!kind || item.type === kind));
    if (!target) return <span title={id}>{name}</span>;
    return <button type="button" className="text-workspace-accent hover:underline" onClick={() => {
      const current = params?.toString() || '';
      const onTermPage = new URLSearchParams(current).get('view') === 'term' || new URLSearchParams(current).has('dashboardFile');
      const next = onTermPage ? termPageRoute(current, target) : termRoute(current, target);
      if (scope && !target.sources?.some(source => source.path === scope)) next.set('browser', 'dictionary');
      router.push(`${context?.basePath || ""}?${next}`);
    }}>{name}</button>;
  };
  const pad = layout === 'panel' ? 'p-6' : '';
  if (loading || loadedWorkspace !== workspaceId) return <p className={cn(pad, 'text-sm text-muted-foreground')} role="status">Loading the workspace dictionary…</p>;
  if (error) return <p className={cn(pad, 'text-sm text-destructive')} role="alert">{error}</p>;
  if (!term) return <div className={cn('flex flex-1 flex-col items-center justify-center gap-3 text-center', layout === 'panel' ? 'p-8' : 'py-12')}>
    <BookOpen size={28} className="text-workspace-accent" /><h2 className="text-lg font-semibold">Select a term</h2>
    <p className="max-w-md text-sm text-muted-foreground">{params?.get('term') ? 'This term is not available in the current selection.' : 'Select a term from the sidebar to read its definition and see where it is defined.'}</p>
    {errors.length > 0 && <p className="text-sm text-destructive">Some ontology files could not be read. See the sidebar for details.</p>}
  </div>;
  const properties = classProperties(term, terms);
  const restrictions = classRestrictions(term, terms);
  const fileName = (path: string) => path.split('/').pop();
  const owlImage = instanceImageValue({
    relations: (term.relations || []).map(relation => ({
      predicate_uri: relation.property.id,
      predicate_label: relation.property.name,
      other_uri: relation.target.id,
    })),
  });
  const target = iconTarget(term);
  const override = target && icons.workspaceId === workspaceId ? icons.icons[iconTargetKey(target)] : undefined;
  const imageValue = !override ? owlImage : isMaterialIconValue(override) ? undefined : override;
  const missing = <span className="text-muted-foreground">Not specified</span>;
  const bucket = BFO_BUCKET_BY_URI[resolveBucket(term.id) || ''] || BFO_BUCKET_BY_TYPE.Unknown;
  const refreshBucket = async () => {
    if (!workspaceId) return;
    setRefreshing(true); setRefreshError(null);
    try { await refreshBfoBucket(workspaceId, term.id); }
    catch (err) { setRefreshError(err instanceof Error ? err.message : 'Could not refresh the BFO bucket.'); }
    finally { setRefreshing(false); }
  };
  const parentLabel = term.type === 'entity' ? 'Subclass of' : term.type === 'individual' ? 'Instance of' : 'Subproperty of';
  const renderLinks = (links: Array<{id: string; name: string}> | undefined, kind?: DictionaryTerm['type']) => links?.length
    ? <div className="flex flex-wrap gap-x-3 gap-y-1">{links.map(link => <span key={link.id}>{linkedTerm(link.id, link.name, kind)}</span>)}</div> : missing;
  const kindLabel = termType === 'ontology' ? dictionaryKindLabel('ontology') : dictionaryKindLabel(term.type);
  const viewKey = params?.get('view') || 'classes';
  const backLabel = termTabs.find(([id]) => id === viewKey)?.[1] ?? 'Dictionary';
  const goBack = () => {
    const next = new URLSearchParams(params?.toString() || '');
    next.delete('term');
    next.delete('termType');
    router.push(`${context?.basePath || ''}?${next}`);
  };
  const termAvatar = (
    <div className="account-profile-avatar-wrapper ontology-term-avatar" data-term-avatar="">
      <ImageSquare
        src={imageValue}
        fallback={<OntologyTopicIcon subject={term} />}
        label={term.name}
        currentIcon={override && isMaterialIconValue(override) ? override : null}
        disabled={!workspaceId || !icons.canEdit}
        disabledReason="Your workspace role cannot change this image"
        onCommit={workspaceId && target ? async (value) => { await icons.save(workspaceId, target, value); } : undefined}
        onUpload={workspaceId ? (file) => uploadObjectImage(workspaceId, file) : undefined}
      />
    </div>
  );
  const bfoField = term.type === 'entity' ? profileField('term-bfo', 'BFO 7 buckets', (
    <span className="flex flex-wrap items-center gap-2">
      <span className="h-2.5 w-2.5 shrink-0 rounded-full border" style={{ backgroundColor: bucket.color, borderColor: bucket.border }} aria-hidden />
      <span title={bucket.uri || bucket.description}>{bucket.type === 'Unknown' || bucket.type === 'Entity' ? bucket.type : `${bucket.label} · ${bucket.type}`}</span>
      <button type="button" onClick={() => void refreshBucket()} disabled={refreshing || !workspaceId}
        aria-label="Clear the cached BFO bucket and resolve it again" title="Clear the cached BFO bucket and resolve it again"
        className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-50">
        <RefreshCw size={13} className={cn(refreshing && 'animate-spin')} />
      </button>
      {refreshError && <span role="alert" className="text-xs text-destructive">{refreshError}</span>}
    </span>
  )) : null;
  const shellClass = cn('access-policy-page access-instance-page ontology-term-page', layout === 'panel' && 'ontology-term-page-panel');
  return (
    <article className={cn('min-w-0 flex-1', layout === 'panel' && 'overflow-y-auto')} aria-label={term.name}>
      <div className={shellClass} data-term-page={`${term.type}:${term.id}`}>
        {showBack && <button type="button" className="access-policy-back" data-action="back" onClick={goBack}>
          <ArrowLeft size={14} aria-hidden /> {backLabel}
        </button>}
        <section className="access-policy-editor access-policy-editor-sections" aria-label={`Term ${term.name}`}>
          <InstanceHeader
            name={term.name}
            id={term.id}
            showId
            badge={(
              <>
                <span className="platform-users-badge access-policy-badge">{kindLabel}</span>
                {term.referenced ? <span className="platform-users-badge access-policy-badge">Referenced</span> : null}
              </>
            )}
            avatar={termAvatar}
            actions={layout === 'page' ? (
              <button
                type="button"
                className="org-settings-primary-button"
                data-action="save-term"
                disabled
                title="Saving this term is not available yet"
              >
                Save
              </button>
            ) : undefined}
          />
          <Card>
            <div className="account-profile-form-grid">
              {bfoField}
              {termType !== 'ontology' && profileField('term-parent', parentLabel, renderLinks(term.parents, term.type === 'individual' ? 'entity' : term.type))}
              {readOnlyText('term-definition', 'Definition', term.description || '', true)}
              {new Set(term.definitions?.map(def => def.value)).size > 1 && (
                <details className="access-policy-description-field">
                  <summary className="cursor-pointer text-xs text-muted-foreground">Definitions across source files</summary>
                  <ul className="mt-2 space-y-3">{term.definitions?.map((def, i) => <li key={i}><p>{def.value}</p><p className="text-xs text-muted-foreground">{def.source_path.split('/').pop()}</p></li>)}</ul>
                </details>
              )}
              {readOnlyText('term-examples', 'Examples', (term.examples || []).join(', '))}
              {readOnlyText('term-aliases', 'Aliases', (term.aliases || []).join(', '))}
              {readOnlyText('term-modified-by', 'Last Modified by', '')}
              {readOnlyText('term-modified-at', 'Last Modified At', '')}
              {([['Domain', term.domain], ['Range', term.range], ['Inverse', term.inverse]] as const).map(([label, links]) => links?.length
                ? profileField(`term-${label.toLowerCase()}`, label, renderLinks(links, label === 'Inverse' ? 'relationship' : undefined))
                : null)}
            </div>
          </Card>
          <OntologyTermNetworkBlock key={`${term.type}:${term.id}`} term={term} terms={terms} basePath={context?.basePath} />
          {term.type === 'entity' && ([['relationship', 'Object Properties'], ['attribute', 'Data Properties']] as const).map(([kind, title]) => {
            const rows = properties.filter(({ property }) => property.type === kind);
            return (
              <Card
                key={kind}
                flush
                title={title}
                description={`${rows.length} with a declared domain on this class or its parents.`}
              >
                {rows.length ? (
                  <div className="overflow-x-auto">
                    <table className="access-policy-table ontology-term-table">
                      <thead><tr><th>Property</th><th>Range</th><th>Declared on</th></tr></thead>
                      <tbody>{rows.map(({ property, declaredOn }) => <tr key={property.id}>
                        <td>{linkedTerm(property.id, property.name, property.type)}</td>
                        <td>{renderLinks(property.range)}</td>
                        <td>{renderLinks(declaredOn, 'entity')}</td>
                      </tr>)}</tbody>
                    </table>
                  </div>
                ) : <p className="access-policy-muted p-4">No {title.toLowerCase()} with a named domain on this class or its parents.</p>}
                {!!errors.length && <p role="status" className="access-policy-muted border-t border-border px-4 py-2">Some workspace files could not be read. {title} may be incomplete.</p>}
              </Card>
            );
          })}
          {term.type === 'entity' && (
            <Card flush title="Restrictions" description="owl:Restriction statements on this class or its parents.">
              {restrictions.length ? (
                <div className="overflow-x-auto">
                  <table className="access-policy-table ontology-term-table">
                    <thead><tr><th>Property</th><th>Constraint</th><th>Filler</th><th>Declared on</th><th>Stated in</th></tr></thead>
                    <tbody>{restrictions.map(item => <tr key={item.key}>
                      <td>{linkedTerm(item.property.id, item.property.name, 'relationship')}</td>
                      <td className="font-mono text-xs text-muted-foreground">{item.constraint || 'some'}</td>
                      <td>{linkedTerm(item.target.id, item.target.name)}</td>
                      <td>{item.declaredOn.id === term.id ? <span className="text-muted-foreground">This class</span> : linkedTerm(item.declaredOn.id, item.declaredOn.name, 'entity')}</td>
                      <td className="text-xs text-muted-foreground">{item.sources.map(source => <span key={source.path} className="block" title={source.path}>{fileName(source.path)}</span>)}</td>
                    </tr>)}</tbody>
                  </table>
                </div>
              ) : <p className="access-policy-muted p-4">No restrictions on this class or its parents.</p>}
            </Card>
          )}
          <OntologyUsedIn key={`${term.type}:${term.id}`} term={term} terms={terms} basePath={context?.basePath} />
          <Card title={`Defined in ${term.sources?.length ?? 0} source ${term.sources?.length === 1 ? 'file' : 'files'}`}>
            <ul className="m-0 list-none space-y-2 p-0">{term.sources?.map(source => <li key={source.path}>
              <button type="button" title={source.path} className="flex max-w-full items-start gap-2 text-left text-sm text-workspace-accent hover:underline" onClick={() => {
                const next = new URLSearchParams({ browser: 'files', view: params?.get('view') || 'classes', ontology: source.path, term: term.id, termType: term.type });
                router.push(`${context?.basePath || ''}?${next}`);
              }}>
                <FileCode size={16} className="mt-0.5 shrink-0 text-workspace-accent" aria-hidden />
                <span className="min-w-0">
                  <span className="block break-words">{source.path.split('/').pop()}</span>
                  <span className="text-xs text-muted-foreground">{source.moduleName} · {source.name}</span>
                </span>
              </button>
            </li>)}</ul>
          </Card>
        </section>
      </div>
    </article>
  );
}
