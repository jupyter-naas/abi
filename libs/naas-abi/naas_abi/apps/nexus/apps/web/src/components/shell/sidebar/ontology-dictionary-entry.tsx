'use client';

import { Fragment, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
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
import {
  linkOptions,
  TermEditorActions,
  TermLinksField,
  useEditableSource,
  useTermEditor,
} from '@/components/ontology/term-editor';
import { classProperties, classRestrictions } from '@/lib/ontology-class-properties';
import { referencedClasses } from '@/lib/ontology-bfo-groups';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { ontologyBrowser, termRoute } from '@/lib/ontology-navigation';
import { termPageRoute } from '@/lib/ontology-page';
import { isPropertyTerm } from '@/lib/ontology-edit';
import { dictionaryKindLabel } from '@/lib/ontology-dictionary-tree';
import { ArrowLeft, BookOpen, FileCode, RefreshCw } from 'lucide-react';
import { BFO_BUCKET_BY_TYPE, BFO_BUCKET_BY_URI, bfoBucketTag } from '@/lib/bfo-buckets';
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

/** A text field shown as on the profile form, not editable yet; `empty` is its placeholder. */
function readOnlyText(id: string, label: string, value: string, empty: string, multiline = false) {
  const shared = {
    id,
    value,
    readOnly: true,
    'aria-readonly': true as const,
    placeholder: empty,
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

/**
 * A term's header: its picture (changed in place where the workspace may), its name, what kind
 * of term it is, its IRI; `actions` at the right. The entry shows it above its sections; a page
 * with tabs shows it above the tabs (`showHeader={false}` on the entry).
 */
export function OntologyTermHeader({
  term,
  workspaceId,
  ontology = false,
  actions,
}: {
  term: DictionaryTerm;
  workspaceId: string | null;
  /** The term is an ontology's own declaration. */
  ontology?: boolean;
  actions?: ReactNode;
}) {
  const t = useTranslations('shell.sidebar.ontology.entry');
  const text = useText();
  const icons = useOntologyIconsStore();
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
  const kindLabel = text(dictionaryKindLabel(ontology ? 'ontology' : term.type));
  return (
    <InstanceHeader
      name={term.name}
      id={term.id}
      showId
      badge={(
        <>
          <span className="platform-users-badge access-policy-badge">{kindLabel}</span>
          {term.referenced ? <span className="platform-users-badge access-policy-badge">{t('referencedBadge')}</span> : null}
        </>
      )}
      avatar={(
        <div className="account-profile-avatar-wrapper ontology-term-avatar" data-term-avatar="">
          <ImageSquare
            src={imageValue}
            fallback={<OntologyTopicIcon subject={term} />}
            label={term.name}
            currentIcon={override && isMaterialIconValue(override) ? override : null}
            disabled={!workspaceId || !icons.canEdit}
            disabledReason={t('imageDisabled')}
            onCommit={workspaceId && target ? async (value) => { await icons.save(workspaceId, target, value); } : undefined}
            onUpload={workspaceId ? (file) => uploadObjectImage(workspaceId, file) : undefined}
          />
        </div>
      )}
      actions={actions}
    />
  );
}

/** `panel`: sidebar dictionary pane (padded). `page`: the term's own page (flush with the page body). */
export function OntologyDictionaryEntry({
  context,
  layout = 'panel',
  showBack = true,
  showHeader = true,
}: {
  context?: { workspaceId: string; termId: string; basePath: string };
  layout?: 'panel' | 'page';
  /** The page chrome owns the back control when this is false. */
  showBack?: boolean;
  /** The page chrome shows the term's header (`OntologyTermHeader`, above its tabs) when this is false. */
  showHeader?: boolean;
} = {}) {
  const t = useTranslations('shell.sidebar.ontology.entry');
  const text = useText();
  const tDictionary = useTranslations('shell.sidebar.ontology.dictionary');
  const tc = useTranslations('common');
  const router = useRouter();
  const routeParams = useSearchParams();
  const currentWorkspaceId = useWorkspaceStore(state => state.currentWorkspaceId);
  const workspaceId = context?.workspaceId || currentWorkspaceId;
  const loadIcons = useOntologyIconsStore(state => state.load);
  useEffect(() => { if (workspaceId) void loadIcons(workspaceId); }, [workspaceId, loadIcons]);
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
  // A term of an ontology this workspace made or imported is edited on its own page (#2199).
  // Its header carries Save: a page that shows the header itself stays read only.
  const editableIn = useEditableSource(layout === 'page' && showHeader && termType !== 'ontology' ? term : undefined);
  const editor = useTermEditor(term, editableIn);
  const names = useMemo(() => new Map(terms.map((item) => [item.id, item.name])), [terms]);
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
  if (loading || loadedWorkspace !== workspaceId) return <p className={cn(pad, 'text-sm text-muted-foreground')} role="status">{t('loadingDictionary')}</p>;
  if (error) return <p className={cn(pad, 'text-sm text-destructive')} role="alert">{error}</p>;
  if (!term) return <div className={cn('flex flex-1 flex-col items-center justify-center gap-3 text-center', layout === 'panel' ? 'p-8' : 'py-12')}>
    <BookOpen size={28} className="text-workspace-accent" /><h2 className="text-lg font-semibold">{t('selectTerm')}</h2>
    <p className="max-w-md text-sm text-muted-foreground">{params?.get('term') ? t('termUnavailable') : t('selectTermHint')}</p>
    {errors.length > 0 && <p className="text-sm text-destructive">{t('someFilesUnreadable')}</p>}
  </div>;
  const properties = classProperties(term, terms);
  const options = editor ? linkOptions(terms, term.type) : { parents: [], classes: [] };
  const restrictions = classRestrictions(term, terms);
  const fileName = (path: string) => path.split('/').pop();
  const notSpecified = tc('notSpecified');
  const missing = <span className="text-muted-foreground">{notSpecified}</span>;
  const bucket = BFO_BUCKET_BY_URI[resolveBucket(term.id) || ''] || BFO_BUCKET_BY_TYPE.Unknown;
  const refreshBucket = async () => {
    if (!workspaceId) return;
    setRefreshing(true); setRefreshError(null);
    try { await refreshBfoBucket(workspaceId, term.id); }
    catch (err) { setRefreshError(err instanceof Error ? err.message : t('refreshBucketFailed')); }
    finally { setRefreshing(false); }
  };
  const parentLabel = t('parentLabel', { type: term.type });
  const renderLinks = (links: Array<{id: string; name: string}> | undefined, kind?: DictionaryTerm['type']) => links?.length
    ? <div className="flex flex-wrap gap-x-3 gap-y-1">{links.map(link => <span key={link.id}>{linkedTerm(link.id, link.name, kind)}</span>)}</div> : missing;
  const viewKey = params?.get('view') || 'classes';
  const backLabel = t('backTo', { view: viewKey });
  const goBack = () => {
    const next = new URLSearchParams(params?.toString() || '');
    next.delete('term');
    next.delete('termType');
    router.push(`${context?.basePath || ''}?${next}`);
  };
  const bfoField = term.type === 'entity' ? profileField('term-bfo', t('bfoField'), (
    <span className="flex flex-wrap items-center gap-2">
      <span className="h-2.5 w-2.5 shrink-0 rounded-full border" style={{ backgroundColor: bucket.color, borderColor: bucket.border }} aria-hidden />
      <span title={bucket.uri || text(bucket.description)}>{bfoBucketTag(bucket, text)}</span>
      <button type="button" onClick={() => void refreshBucket()} disabled={refreshing || !workspaceId}
        aria-label={t('refreshBucket')} title={t('refreshBucket')}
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
        <section className="access-policy-editor access-policy-editor-sections" aria-label={t('termSection', { name: term.name })}>
          {showHeader && (
            <OntologyTermHeader
              term={term}
              workspaceId={workspaceId}
              ontology={termType === 'ontology'}
              actions={editor ? <TermEditorActions editor={editor} term={term} /> : undefined}
            />
          )}
          <Card>
            <div className="account-profile-form-grid">
              {editor && (
                <div className="account-profile-field">
                  <label className="account-profile-field-label" htmlFor="term-label">{tc('label')}</label>
                  <input
                    id="term-label"
                    type="text"
                    className="account-profile-field-input"
                    value={editor.draft.label}
                    aria-invalid={!editor.draft.label.trim()}
                    onChange={(event) => editor.set({ label: event.target.value })}
                  />
                </div>
              )}
              {bfoField}
              {termType !== 'ontology' && (editor && term.type !== 'individual'
                ? <TermLinksField id="term-parent" label={parentLabel} values={editor.draft.parents} options={options.parents} names={names} exclude={term.id} onChange={(parents) => editor.set({ parents })} />
                : profileField('term-parent', parentLabel, renderLinks(term.parents, term.type === 'individual' ? 'entity' : term.type)))}
              {editor ? (
                <div className="account-profile-field access-policy-description-field">
                  <label className="account-profile-field-label" htmlFor="term-definition">{t('definition')}</label>
                  <textarea
                    id="term-definition"
                    rows={3}
                    className="account-profile-field-input ontology-term-field-area"
                    placeholder={notSpecified}
                    value={editor.draft.definition}
                    onChange={(event) => editor.set({ definition: event.target.value })}
                  />
                </div>
              ) : readOnlyText('term-definition', t('definition'), term.description || '', notSpecified, true)}
              {new Set(term.definitions?.map(def => def.value)).size > 1 && (
                <details className="access-policy-description-field">
                  <summary className="cursor-pointer text-xs text-muted-foreground">{t('definitionsAcross')}</summary>
                  <ul className="mt-2 space-y-3">{term.definitions?.map((def, i) => <li key={i}><p>{def.value}</p><p className="text-xs text-muted-foreground">{def.source_path.split('/').pop()}</p></li>)}</ul>
                </details>
              )}
              {readOnlyText('term-examples', t('examples'), (term.examples || []).join(', '), notSpecified)}
              {readOnlyText('term-aliases', t('aliases'), (term.aliases || []).join(', '), notSpecified)}
              {readOnlyText('term-modified-by', t('lastModifiedBy'), '', notSpecified)}
              {readOnlyText('term-modified-at', t('lastModifiedAt'), '', notSpecified)}
              {editor && isPropertyTerm(term.type) && (['domain', 'range'] as const).map((field) => (
                <TermLinksField key={field} id={`term-${field}`} label={t(field)} values={editor.draft[field]} options={options.classes} names={names} onChange={(values) => editor.set({ [field]: values })} />
              ))}
              {([['domain', term.domain], ['range', term.range], ['inverse', term.inverse]] as const).map(([field, links]) => links?.length && !(editor && field !== 'inverse' && isPropertyTerm(term.type))
                ? <Fragment key={field}>{profileField(`term-${field}`, t(field), renderLinks(links, field === 'inverse' ? 'relationship' : undefined))}</Fragment>
                : null)}
            </div>
          </Card>
          <OntologyTermNetworkBlock key={`network:${term.type}:${term.id}`} term={term} terms={terms} basePath={context?.basePath} />
          {term.type === 'entity' && (['relationship', 'attribute'] as const).map((kind) => {
            const rows = properties.filter(({ property }) => property.type === kind);
            return (
              <Card
                key={kind}
                flush
                title={tDictionary(`types.${kind}`)}
                description={t('propertyCount', { count: rows.length })}
              >
                {rows.length ? (
                  <div className="overflow-x-auto">
                    <table className="access-policy-table ontology-term-table">
                      <thead><tr><th>{tc('property')}</th><th>{t('range')}</th><th>{t('declaredOn')}</th></tr></thead>
                      <tbody>{rows.map(({ property, declaredOn }) => <tr key={property.id}>
                        <td>{linkedTerm(property.id, property.name, property.type)}</td>
                        <td>{renderLinks(property.range)}</td>
                        <td>{renderLinks(declaredOn, 'entity')}</td>
                      </tr>)}</tbody>
                    </table>
                  </div>
                ) : <p className="access-policy-muted p-4">{t('noProperties', { kind })}</p>}
                {!!errors.length && <p role="status" className="access-policy-muted border-t border-border px-4 py-2">{t('propertiesIncomplete', { kind })}</p>}
              </Card>
            );
          })}
          {term.type === 'entity' && (
            <Card flush title={tc('restrictions')} description={t('restrictionsDescription')}>
              {restrictions.length ? (
                <div className="overflow-x-auto">
                  <table className="access-policy-table ontology-term-table">
                    <thead><tr><th>{tc('property')}</th><th>{t('constraint')}</th><th>{t('filler')}</th><th>{t('declaredOn')}</th><th>{t('statedIn')}</th></tr></thead>
                    <tbody>{restrictions.map(item => <tr key={item.key}>
                      <td>{linkedTerm(item.property.id, item.property.name, 'relationship')}</td>
                      <td className="font-mono text-xs text-muted-foreground">{item.constraint || 'some'}</td>
                      <td>{linkedTerm(item.target.id, item.target.name)}</td>
                      <td>{item.declaredOn.id === term.id ? <span className="text-muted-foreground">{t('thisClass')}</span> : linkedTerm(item.declaredOn.id, item.declaredOn.name, 'entity')}</td>
                      <td className="text-xs text-muted-foreground">{item.sources.map(source => <span key={source.path} className="block" title={source.path}>{fileName(source.path)}</span>)}</td>
                    </tr>)}</tbody>
                  </table>
                </div>
              ) : <p className="access-policy-muted p-4">{t('noRestrictions')}</p>}
            </Card>
          )}
          <OntologyUsedIn key={`used-in:${term.type}:${term.id}`} term={term} terms={terms} basePath={context?.basePath} />
          <Card title={t('definedIn', { count: term.sources?.length ?? 0 })}>
            <ul className="m-0 list-none space-y-2 p-0">{term.sources?.map(source => <li key={source.path}>
              <button type="button" title={source.path} className="flex max-w-full items-start gap-2 text-start text-sm text-workspace-accent hover:underline" onClick={() => {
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
