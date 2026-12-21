'use client';

/**
 * An instance's own page in the Knowledge graph, laid out as a term's on the Ontology page
 * (`ontology-term-page`): back and close, then its header (its logo or its class's icon, its
 * name, its IRI, its BFO 7 bucket; Save changes and Remove instance), its Type and Graph, its
 * data properties (a property with several values lists them, each editable and removable),
 * its relationships (read only for now) and Explore, the graph's exploration with it at
 * the centre.
 *
 * Edits are a draft until Save changes: the old triples are removed and the new inserted in
 * the instance's graph (`POST /api/graph/nodes/save`, the triple store's remove then insert).
 * Remove instance lists every triple the instance is in, subject or object, and removes them
 * once their count is typed (`/nodes/triples`, `/nodes/delete` with `expected_triples`).
 */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import Link from 'next/link';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import { ArrowDownLeft, ArrowLeft, ArrowRight, ArrowUpRight, Check, ChevronDown, ChevronRight, ImageOff, Pencil, Save, Trash2, X } from 'lucide-react';
import { InstanceHeader } from '@/components/access/instance-header';
import { ImageSquare } from '@/components/image-square';
import { OntologyTopicIcon } from '@/components/ontology/ontology-topic-icon';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Dialog } from '@/components/ui/dialog';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { revalidateGraphReads, useGraphRequest } from '@/hooks/use-graph-request';
import { useTranslations } from 'next-intl';
import { msg, UserError, useText, type Message, type Text } from '@/i18n/message';
import { bfoBucketName, type BfoBucketDef } from '@/lib/bfo-buckets';
import { getApiUrl } from '@/lib/config';
import { explorerRequest, type ExplorerCatalog, type ExplorerClass } from '@/lib/graph-explorer';
import { loadExploration, saveExploration, type ExplorationState } from '@/lib/graph-exploration';
import { classDefinitionHref } from '@/lib/graph-instance-browser';
import { uploadObjectImage } from '@/lib/image-square';
import { browserInstanceImageSrc } from '@/lib/instance-image';
import { curie } from '@/lib/iri-curie';
import { menuClasses } from '@/components/ui/menu';
import { resolveInstanceDisplayTitle, shortenInstanceTitle } from '@/lib/instance-display-title';
import {
  draftLogos,
  draftValues,
  groupProperties,
  isDirty,
  isHasLogoRelation,
  isLogoPathProperty,
  isLogoUrlProperty,
  logoOfLogoInstance,
  logoPredicate,
  type LogoSource,
  type PropertyGroup,
  orderFields,
  RDF_TYPE,
  saveChanges,
  type ValuesDraft,
} from '@/lib/instance-page-draft';
import {
  draftTargets,
  groupRelations,
  relationChanges,
  relationKey,
  type RelatedInstance,
  type RelationDirection as RelationDirectionName,
  type RelationGroup,
  type RelationsDraft,
} from '@/lib/instance-relations';
import { cn } from '@/lib/utils';
import { authFetch } from '@/stores/auth';
import type { InstanceDetail } from '../instance-detail-editor';
import type { ApiDiscoveryInstance } from '../individuals-table';
import { GraphExploreMode } from './graph-explore-mode';
import { NetworkBar, type NetworkBarSlots } from './graph-network-bar';
import './graph-explorer.css';
import '@/components/ontology/ontology-context.css';
import '../instance-browser.css';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import '@/app/organizations/[orgId]/settings/general/general.css';
import '@/app/account/profile/profile.css';
import '@/components/access/instance-header.css';
import '@/components/access/policies/policies.css';
import '@/components/ontology/ontology-detail.css';
import '@/components/ontology/ontology-page.css';
import '@/components/shell/sidebar/ontology-dictionary-entry.css';

const localName = (uri: string) => uri.split(/[#/]/).filter(Boolean).pop() || uri;

async function graphPost<T>(path: string, body: object): Promise<T> {
  const response = await authFetch(`${getApiUrl()}/api/graph/${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    // What the API says is shown as received; without it, our own message.
    if (typeof payload?.detail === 'string') throw new Error(payload.detail);
    throw new UserError(msg('graph.individualPage.saveFailed'));
  }
  return (await response.json()) as T;
}

/** What a failed write shows: our own message, else what the API said, else `fallback`. */
function failureText(failure: unknown, fallback: Message): Text {
  if (failure instanceof UserError) return failure.text;
  return failure instanceof Error && failure.message ? failure.message : fallback;
}

/**
 * The Explore view of the graph (Network › Explore) with this instance at its centre: its
 * neighbours drawn around it, expanded one step at a time. Its canvas is kept per instance
 * in the browser tab, so the way back finds it as it was left.
 */
function InstanceExplore({
  workspaceId,
  graphUri,
  graphLabel,
  uri,
  classes,
  bucketOf,
  onOpenIndividual,
}: {
  workspaceId: string;
  graphUri: string;
  graphLabel: string;
  uri: string;
  classes: ExplorerClass[];
  bucketOf: (classUri: string) => BfoBucketDef;
  onOpenIndividual: (uri: string) => void;
}) {
  const key = `instance|${workspaceId}|${graphUri}|${uri}`;
  const [state, setState] = useState<ExplorationState>(() => loadExploration(key, graphUri));
  useEffect(() => saveExploration(key, state), [key, state]);
  const graphBuckets = useMemo(() => {
    const found = new Map<string, { bucket: BfoBucketDef; count: number }>();
    for (const item of classes) {
      if (item.count <= 0) continue;
      const bucket = bucketOf(item.uri);
      const entry = found.get(bucket.type) ?? { bucket, count: 0 };
      entry.count += item.count;
      found.set(bucket.type, entry);
    }
    return [...found.values()].sort((a, b) => b.count - a.count);
  }, [classes, bucketOf]);
  const bucketClasses = useCallback(
    (bucketType: string) => classes.filter((item) => item.count > 0 && bucketOf(item.uri).type === bucketType).map((item) => item.uri),
    [classes, bucketOf],
  );
  const t = useTranslations('graph.individualPage');
  return (
    <Card flush title={t('exploreTitle')} description={t('exploreDescription')}>
      <div className="graph-network-workspace graph-individual-explore" data-mode="explore" data-instance-explore>
        <GraphExploreMode
          bar={(slots: NetworkBarSlots = {}) => <NetworkBar mode="explore" onMode={() => undefined} modes={false} {...slots} />}
          target={{ scope: 'workspace', workspaceId }}
          graphUri={graphUri}
          graphLabel={graphLabel}
          bucketOf={bucketOf}
          state={state}
          setState={setState}
          seed={`individual:${uri}`}
          bucketClasses={bucketClasses}
          graphBuckets={graphBuckets}
          onOpenIndividual={onOpenIndividual}
          filtersOpen={false}
          ctrlWheelZoom
        />
      </div>
    </Card>
  );
}

function field(id: string, label: string, children: ReactNode, fullWidth = false, iri?: string) {
  return (
    <div className={cn('account-profile-field', fullWidth && 'access-policy-description-field')} key={id}>
      <span className="account-profile-field-label" id={`${id}-label`} title={iri}>
        {label}
        {iri ? <> <FieldCurie iri={iri} /></> : null}
      </span>
      <div className="ontology-term-field-value text-sm leading-6" id={id} aria-labelledby={`${id}-label`}>
        {children}
      </div>
    </div>
  );
}

const isLong = (value: string) => value.length > 80 || value.includes('\n');
const INPUT = 'account-profile-field-input';
/** A long value's rows, all of it shown (field-sizing grows it where the browser can). */
const rowsFor = (value: string) => value.split('\n').reduce((total, line) => total + Math.max(1, Math.ceil(line.length / 140)), 0);
const READ_ONLY = 'account-profile-field-input account-profile-field-input-readonly';

/** One value's box: an input, or a text area for a long one; read only without `onChange`. */
function ValueBox({ id, value, label, title, onChange }: { id: string; value: string; label: string; title?: string; onChange?: (value: string) => void }) {
  const t = useTranslations('graph.individualPage');
  const tCommon = useTranslations('common');
  const shared = {
    id,
    value,
    title,
    'aria-label': label,
    placeholder: tCommon('notSpecified'),
    readOnly: !onChange,
    onChange: onChange ? (event: { target: { value: string } }) => onChange(event.target.value) : undefined,
    className: onChange ? INPUT : READ_ONLY,
  };
  return isLong(value) ? (
    <textarea {...shared} rows={rowsFor(value)} className={cn(shared.className, 'ontology-term-field-area graph-individual-value-area')} />
  ) : (
    <input type="text" {...shared} />
  );
}

type TypeOption = { uri: string; label: string; description?: string };

/**
 * An instance's Type: its graph's classes, each with its description (from the schema
 * graph, when it has one) and its IRI; the list filters as one types.
 */
function TypePicker({ id, value, options, onChange }: { id: string; value: string; options: TypeOption[]; onChange: (uri: string) => void }) {
  const t = useTranslations('graph.individualPage');
  const [query, setQuery] = useState('');
  const current = options.find((item) => item.uri === value);
  const needle = query.trim().toLowerCase();
  const shown = needle
    ? options.filter((item) => [item.label, item.uri, item.description ?? ''].some((text) => text.toLowerCase().includes(needle)))
    : options;
  return (
    <DropdownMenu.Root onOpenChange={(open) => !open && setQuery('')}>
      <DropdownMenu.Trigger asChild>
        <button type="button" id={id} className={cn(INPUT, 'graph-individual-type-trigger')} data-field="type" title={value || undefined}>
          <span className="min-w-0 flex-1 truncate text-left">{current ? current.label : value ? localName(value) : t('notTyped')}</span>
          {value ? <span className="graph-individual-type-trigger-uri">{curie(value)}</span> : null}
          <ChevronDown size={16} aria-hidden className="shrink-0 text-muted-foreground" />
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content align="start" sideOffset={4} className={cn(menuClasses.surface, 'graph-individual-type-menu')} data-type-menu>
          {options.length > 6 ? (
            <input
              type="search"
              className={cn(INPUT, 'mb-1')}
              placeholder={t('filterClasses')}
              aria-label={t('filterClasses')}
              value={query}
              autoFocus
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key !== 'ArrowDown' && event.key !== 'Escape') event.stopPropagation();
              }}
            />
          ) : null}
          <DropdownMenu.RadioGroup value={value} onValueChange={onChange}>
            {shown.map((item) => (
              <DropdownMenu.RadioItem
                key={item.uri}
                value={item.uri}
                textValue={item.label}
                className={cn(menuClasses.row, 'graph-individual-type-option')}
                data-type-option={item.uri}
              >
                <span className="graph-individual-type-option-tick">{item.uri === value ? <Check size={14} aria-hidden /> : null}</span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium text-foreground">{item.label}</span>
                  {item.description ? <span className="graph-individual-type-option-description">{item.description}</span> : null}
                  <span className="block truncate font-mono text-micro text-muted-foreground" title={item.uri}>
                    {item.uri}
                  </span>
                </span>
              </DropdownMenu.RadioItem>
            ))}
            {!shown.length ? <p className={menuClasses.note}>{t('noClassMatches', { query })}</p> : null}
          </DropdownMenu.RadioGroup>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

/**
 * A field's name, then its property as namespace:id (and its count of values). With a
 * definition, clicking the name opens it below, collapsed at first.
 */
function FieldName({
  id,
  htmlFor,
  label,
  iri,
  count,
  expandable,
  open,
  onToggle,
}: {
  id?: string;
  htmlFor?: string;
  label: string;
  iri: string;
  count?: number;
  /** It has a definition or examples: clicking its name opens them. */
  expandable?: boolean;
  open: boolean;
  onToggle: () => void;
}) {
  const t = useTranslations('graph.individualPage');
  const after = (
    <>
      {' '}
      <FieldCurie iri={iri} />
      {count && count > 1 ? <span className="text-xs font-normal text-muted-foreground"> · {t('valuesCount', { count })}</span> : null}
    </>
  );
  if (!expandable) {
    return htmlFor ? (
      <label className="account-profile-field-label" htmlFor={htmlFor} title={iri}>
        {label}
        {after}
      </label>
    ) : (
      <span className="account-profile-field-label" id={id} title={iri}>
        {label}
        {after}
      </span>
    );
  }
  return (
    <span className="account-profile-field-label" id={id}>
      <button type="button" className="graph-individual-field-name" aria-expanded={open} title={open ? t('hideDefinition') : t('showDefinition')} data-action="toggle-definition" onClick={onToggle}>
        <ChevronRight size={14} aria-hidden className={cn('transition-transform', open && 'rotate-90')} />
        {label}
      </button>
      {after}
    </span>
  );
}

/** A property's definition and examples in the schema graph, once its name is clicked. */
function FieldNotes({ iri, definition, examples }: { iri: string; definition?: string; examples?: string[] }) {
  const t = useTranslations('graph.individualPage');
  if (!definition && !examples?.length) return null;
  return (
    <div className="graph-individual-field-definition" data-field-definition={iri}>
      {definition ? <p>{definition}</p> : null}
      {examples?.length ? (
        <ul className="graph-individual-field-examples" data-field-examples={examples.length}>
          {examples.map((example) => (
            <li key={example}>
              <span className="graph-individual-field-example-label">{t('example')}</span> {example}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

/** A field's property as namespace:id, after its name. */
function FieldCurie({ iri }: { iri: string }) {
  return (
    <span className="ml-1 font-mono text-xs font-normal text-muted-foreground" data-field-curie>
      {curie(iri)}
    </span>
  );
}

/** Another instance of the graph, found by its name: a relationship's new end. */
function InstancePicker({
  workspaceId,
  graphUri,
  exclude,
  onPick,
  onCancel,
}: {
  workspaceId: string;
  graphUri: string;
  /** Instances already linked: not offered again. */
  exclude: string[];
  onPick: (item: RelatedInstance) => void;
  onCancel: () => void;
}) {
  const t = useTranslations('graph.individualPage');
  const tc = useTranslations('common');
  const [text, setText] = useState('');
  const [search, setSearch] = useState('');
  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(text.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [text]);
  const read = explorerRequest({ scope: 'workspace', workspaceId }, 'instances', {
    graph_uris: [graphUri],
    class_uris: [],
    search,
    offset: 0,
    limit: 12,
  });
  const found = useGraphRequest<{ items: ApiDiscoveryInstance[] }>(read.endpoint, read.body, search.length > 0);
  const items = (found.data?.items ?? []).filter((item) => !exclude.includes(item.uri));
  return (
    <div className="graph-individual-instance-picker" data-instance-picker>
      <div className="flex items-center gap-2">
        <input
          className={INPUT}
          autoFocus
          value={text}
          placeholder={t('searchInstancePlaceholder')}
          aria-label={t('searchInstance')}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Escape') onCancel();
          }}
        />
        <button type="button" className="graph-individual-value-action" aria-label={tc('cancel')} data-action="cancel-pick" onClick={onCancel}>
          <X size={14} aria-hidden />
        </button>
      </div>
      {search ? (
        <ul className="graph-individual-instance-options" role="listbox" aria-label={tc('instances')}>
          {found.loading ? <li className="text-xs text-muted-foreground">{tc('searching')}</li> : null}
          {!found.loading && !items.length ? <li className="text-xs text-muted-foreground">{t('noInstanceNamed')}</li> : null}
          {items.map((item) => (
            <li key={item.uri}>
              <button
                type="button"
                role="option"
                aria-selected={false}
                className="graph-individual-instance-option"
                title={item.uri}
                data-instance-option={item.uri}
                onClick={() => onPick({ uri: item.uri, label: item.label || localName(item.uri) })}
              >
                <span className="truncate">{item.label || localName(item.uri)}</span>
                {item.class_label ? <span className="text-xs text-muted-foreground">{item.class_label}</span> : null}
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-xs text-muted-foreground">{t('typeToFind')}</p>
      )}
    </div>
  );
}

/**
 * A relationship's property, as a data property's field: its name and namespace:id (its
 * definition and examples on click), then the instances it links, one per row, each a link to
 * its page, with Edit (another instance) and Remove at its end.
 */
function RelationField({
  group,
  targets,
  labelOf,
  editable,
  workspaceId,
  graphUri,
  definition,
  examples,
  individualHref,
  onOpenIndividual,
  onChange,
  onPicked,
}: {
  group: RelationGroup;
  /** Its instances as the draft has them. */
  targets: string[];
  labelOf: (uri: string) => string;
  editable: boolean;
  workspaceId: string;
  graphUri: string;
  definition?: string;
  examples?: string[];
  individualHref?: (uri: string) => string;
  onOpenIndividual: (uri: string) => void;
  onChange: (targets: string[]) => void;
  onPicked: (item: RelatedInstance) => void;
}) {
  const t = useTranslations('graph.individualPage');
  const [defined, setDefined] = useState(false);
  const [editing, setEditing] = useState<number | null>(null);
  const labelId = `relation-${group.uri}`;
  return (
    <div className="account-profile-field access-policy-description-field" data-relation-property={group.uri}>
      <FieldName
        id={labelId}
        count={targets.length}
        label={group.label}
        iri={group.uri}
        expandable={Boolean(definition || examples?.length)}
        open={defined}
        onToggle={() => setDefined((old) => !old)}
      />
      {defined ? <FieldNotes iri={group.uri} definition={definition} examples={examples} /> : null}
      <ul className="graph-individual-values" aria-labelledby={labelId}>
        {targets.map((target, at) => (
          <li key={`${target}-${at}`} className="graph-individual-value" data-relation-value={target}>
            {editing === at && editable ? (
              <InstancePicker
                workspaceId={workspaceId}
                graphUri={graphUri}
                exclude={targets}
                onCancel={() => setEditing(null)}
                onPick={(item) => {
                  onPicked(item);
                  onChange(targets.map((old, i) => (i === at ? item.uri : old)));
                  setEditing(null);
                }}
              />
            ) : (
              <a
                className="graph-individual-value-text graph-individual-relation-link"
                href={individualHref?.(target) ?? '#'}
                title={target}
                data-related-instance={target}
                onClick={(event) => {
                  // A plain click opens it here; with a modifier, the browser opens the link.
                  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
                  event.preventDefault();
                  onOpenIndividual(target);
                }}
              >
                {labelOf(target)}
                <ArrowUpRight size={12} aria-hidden />
              </a>
            )}
            {editable && editing !== at ? (
              <span className="graph-individual-value-actions">
                <button
                  type="button"
                  className="graph-individual-value-action"
                  aria-label={t('relinkLabel', { name: labelOf(target) })}
                  title={t('relinkTitle')}
                  data-action="edit-relation"
                  onClick={() => setEditing(at)}
                >
                  <Pencil size={14} aria-hidden />
                </button>
                <button
                  type="button"
                  className="graph-individual-value-action"
                  aria-label={t('unlinkLabel', { name: labelOf(target) })}
                  title={t('unlinkTitle')}
                  data-action="remove-relation"
                  onClick={() => {
                    setEditing(null);
                    onChange(targets.filter((_, i) => i !== at));
                  }}
                >
                  <X size={14} aria-hidden />
                </button>
              </span>
            ) : null}
          </li>
        ))}
        {!targets.length ? <li className="graph-individual-value text-muted-foreground">{t('allLinksRemoved')}</li> : null}
      </ul>
    </div>
  );
}

/** Outgoing or incoming relationships: its direction drawn (this instance → property → instance, or the reverse), then its properties. */
function RelationDirection({
  direction,
  title,
  groups,
  draft,
  labelOf,
  editable,
  workspaceId,
  graphUri,
  definitions,
  examples,
  individualHref,
  onOpenIndividual,
  onChange,
  onPicked,
}: {
  direction: RelationDirectionName;
  title: string;
  groups: RelationGroup[];
  draft: RelationsDraft;
  labelOf: (uri: string) => string;
  editable: boolean;
  workspaceId: string;
  graphUri: string;
  definitions: Record<string, string>;
  examples: Record<string, string[]>;
  individualHref?: (uri: string) => string;
  onOpenIndividual: (uri: string) => void;
  onChange: (predicate: string, targets: string[]) => void;
  onPicked: (item: RelatedInstance) => void;
}) {
  const t = useTranslations('graph.individualPage');
  const links = groups.reduce((sum, group) => sum + draftTargets(group, direction, draft).length, 0);
  const self = <strong className="graph-individual-relation-self" title={title}>{shortenInstanceTitle(title, 40)}</strong>;
  const flow =
    direction === 'outgoing' ? (
      <>
        {self}
        <ArrowRight size={14} aria-hidden />
        <span>{t('flowProperty')}</span>
        <ArrowRight size={14} aria-hidden />
        <span>{t('flowInstance')}</span>
      </>
    ) : (
      <>
        <span>{t('flowInstance')}</span>
        <ArrowRight size={14} aria-hidden />
        <span>{t('flowProperty')}</span>
        <ArrowRight size={14} aria-hidden />
        {self}
      </>
    );
  return (
    <section className="graph-individual-relations" data-relations={direction} aria-label={t('relationsLabel', { direction })}>
      <header className="graph-individual-relations-head">
        <h3 className="graph-individual-relations-title">
          {direction === 'outgoing' ? <ArrowUpRight size={16} aria-hidden /> : <ArrowDownLeft size={16} aria-hidden />}
          {t('directionTitle', { direction })}
          <span className="text-xs font-normal text-muted-foreground">
            {' '}· {t('directionCounts', { properties: groups.length, links })}
          </span>
        </h3>
        <p className="graph-individual-relations-flow" data-relations-flow>
          {flow}
        </p>
      </header>
      {groups.length ? (
        <div className="account-profile-form-grid graph-individual-fields">
          {groups.map((group) => (
            <RelationField
              key={group.uri}
              group={group}
              targets={draftTargets(group, direction, draft)}
              labelOf={labelOf}
              editable={editable}
              workspaceId={workspaceId}
              graphUri={graphUri}
              definition={definitions[group.uri]}
              examples={examples[group.uri]}
              individualHref={individualHref}
              onOpenIndividual={onOpenIndividual}
              onChange={(next) => onChange(group.uri, next)}
              onPicked={onPicked}
            />
          ))}
        </div>
      ) : (
        <p className="access-policy-muted">{direction === 'outgoing' ? t('noOutgoing') : t('noIncoming')}</p>
      )}
    </section>
  );
}

/**
 * A data property's field: one value, as a box; several, listed under its name, each with
 * Edit and Remove at its end.
 */
function PropertyField({
  index,
  group,
  values,
  editable,
  preview,
  workspaceId,
  holder,
  definition,
  examples,
  onChange,
}: {
  index: number;
  group: PropertyGroup;
  values: string[];
  editable: boolean;
  /** A logo's property: each value shown as its image beside it. */
  preview?: 'url' | 'path';
  workspaceId: string;
  holder?: { graphUri: string; uri: string; revision?: number };
  /** Its definition in the schema graph: shown under its name once that is clicked. */
  definition?: string;
  examples?: string[];
  onChange: (values: string[]) => void;
}) {
  const t = useTranslations('graph.individualPage');
  const [editing, setEditing] = useState<number | null>(null);
  const [defined, setDefined] = useState(false);
  const name = (labelId?: string, count?: number) => (
    <FieldName id={labelId} htmlFor={labelId ? undefined : id} count={count} label={group.label} iri={group.uri} expandable={Boolean(definition || examples?.length)} open={defined} onToggle={() => setDefined((old) => !old)} />
  );
  const definitionText = defined ? <FieldNotes iri={group.uri} definition={definition} examples={examples} /> : null;
  const id = `individual-property-${index}`;
  const thumb = (value: string) =>
    preview && value.trim() ? <LogoThumb key={holder?.revision ?? 0} workspaceId={workspaceId} source={{ kind: preview, value: value.trim() }} holder={holder} /> : null;
  if (group.values.length <= 1 && values.length <= 1) {
    const value = values[0] ?? '';
    const box = <ValueBox id={id} value={value} label={group.label} title={group.uri} onChange={editable ? (next) => onChange([next]) : undefined} />;
    return (
      <div className={cn('account-profile-field', (isLong(value) || preview) && 'access-policy-description-field')} key={id}>
        {name()}
        {definitionText}
        {preview ? (
          <div className="graph-individual-value-with-thumb">
            {thumb(value)}
            {box}
          </div>
        ) : (
          box
        )}
      </div>
    );
  }
  return (
    <div className="account-profile-field access-policy-description-field" key={id} data-property-values={group.uri}>
      {name(`${id}-label`, values.length)}
      {definitionText}
      <ul className="graph-individual-values" aria-labelledby={`${id}-label`}>
        {values.map((value, at) => (
          <li key={at} className="graph-individual-value">
            {thumb(value)}
            {editing === at && editable ? (
              <ValueBox
                id={`${id}-${at}`}
                value={value}
                label={t('valueLabel', { name: group.label, index: at + 1 })}
                onChange={(next) => onChange(values.map((old, i) => (i === at ? next : old)))}
              />
            ) : (
              <span className="graph-individual-value-text" title={value}>
                {value || <span className="text-muted-foreground">{t('empty')}</span>}
              </span>
            )}
            {editable ? (
              <span className="graph-individual-value-actions">
                <button
                  type="button"
                  className="graph-individual-value-action"
                  aria-label={editing === at ? t('doneEditingValue', { name: group.label, index: at + 1 }) : t('editValue', { name: group.label, index: at + 1 })}
                  aria-pressed={editing === at}
                  data-action="edit-value"
                  onClick={() => setEditing(editing === at ? null : at)}
                >
                  <Pencil size={14} aria-hidden />
                </button>
                <button
                  type="button"
                  className="graph-individual-value-action"
                  aria-label={t('removeValue', { name: group.label, index: at + 1 })}
                  data-action="remove-value"
                  onClick={() => {
                    setEditing(null);
                    onChange(values.filter((_, i) => i !== at));
                  }}
                >
                  <X size={14} aria-hidden />
                </button>
              </span>
            ) : null}
          </li>
        ))}
        {!values.length ? <li className="graph-individual-value text-muted-foreground">{t('allValuesRemoved')}</li> : null}
      </ul>
    </div>
  );
}

/** A logo value's image, small, beside it in its field; a broken one says it does not load. */
function LogoThumb({ workspaceId, source, holder }: { workspaceId: string; source: LogoSource; holder?: { graphUri: string; uri: string; revision?: number } }) {
  const t = useTranslations('graph.individualPage');
  const [failed, setFailed] = useState<string | null>(null);
  const src = useLogoSrc(workspaceId, source, (value) => setFailed(value), holder);
  const resolved = src ? browserInstanceImageSrc(src) : undefined;
  const broken = failed === source.value;
  return (
    <span
      className="graph-individual-value-thumb"
      data-logo-preview={broken ? 'broken' : resolved ? 'image' : 'loading'}
      title={
        broken
          ? source.kind === 'path'
            ? t('noImageAtPath')
            : t('imageDead')
          : source.value
      }
    >
      {broken ? (
        <ImageOff size={16} aria-label={t('imageBroken')} />
      ) : resolved ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img key={resolved} src={resolved} alt="" onError={() => setFailed(source.value)} />
      ) : null}
    </span>
  );
}

/** The image of a logo: a URL as it is; a storage path read from the workspace's files. */
function useLogoSrc(
  workspaceId: string,
  logo: LogoSource | null,
  onFail: (value: string) => void,
  /** The instance holding the path (its own, or its hasLogo instance), in its graph. */
  holder?: { graphUri: string; uri: string; revision?: number },
): string | null {
  const [blob, setBlob] = useState<{ path: string; url: string } | null>(null);
  const onFailRef = useRef(onFail);
  onFailRef.current = onFail;
  const path = logo?.kind === 'path' ? logo.value : null;
  useEffect(() => {
    if (!path) return;
    let url = '';
    let active = true;
    const encoded = path.split('/').map(encodeURIComponent).join('/');
    // The storage key the instance holds (served for it by the graph); a key it does not hold
    // yet (an unsaved edit) from the workspace's files, else the platform's.
    const graphUri = holder?.graphUri;
    const holderUri = holder?.uri;
    const read = async () => {
      if (graphUri && holderUri) {
        const params = new URLSearchParams({ workspace_id: workspaceId, graph_uri: graphUri, individual_uri: holderUri, path });
        const response = await authFetch(`${getApiUrl()}/api/graph/nodes/image?${params}`);
        if (response.ok) return response;
        // Refused as Files decides: the files routes would refuse it as well.
        if (response.status === 403) return null;
      }
      for (const scope of ['workspace', 'platform_drive']) {
        const response = await authFetch(`${getApiUrl()}/api/files/raw/${encoded}?${new URLSearchParams({ workspace_id: workspaceId, scope })}`);
        if (response.ok) return response;
      }
      return null;
    };
    void read()
      .then(async (response) => {
        if (!active) return;
        const type = response?.headers.get('content-type') || '';
        if (!response || !type.startsWith('image/')) {
          onFailRef.current(path);
          return;
        }
        url = URL.createObjectURL(await response.blob());
        if (active) setBlob({ path, url });
      })
      .catch(() => active && onFailRef.current(path));
    return () => {
      active = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [workspaceId, path, holder?.graphUri, holder?.uri, holder?.revision]);
  if (!logo) return null;
  if (logo.kind === 'url') return logo.value;
  return blob?.path === logo.value ? blob.url : null;
}

type TriplesRead = { count: number; triples: Array<{ subject: string; predicate: string; object: string; object_kind: 'literal' | 'iri' }> };

/** Remove instance: every triple it is in, subject or object, removed once their count is typed. */
function RemoveInstanceDialog({
  workspaceId,
  graphUri,
  uri,
  title,
  onClose,
  onRemoved,
}: {
  workspaceId: string;
  graphUri: string;
  uri: string;
  title: string;
  onClose: () => void;
  onRemoved: () => void;
}) {
  const t = useTranslations('graph.individualPage');
  const tc = useTranslations('common');
  const text = useText();
  const [read, setRead] = useState<TriplesRead | null>(null);
  const [error, setError] = useState<Text | null>(null);
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    setRead(null);
    graphPost<TriplesRead>('nodes/triples', { workspace_id: workspaceId, graph_uri: graphUri, individual_uri: uri })
      .then((data) => active && setRead(data))
      .catch((failure: unknown) => active && setError(failureText(failure, msg('graph.individualPage.readTriplesFailed'))));
    return () => {
      active = false;
    };
  }, [workspaceId, graphUri, uri, attempt]);
  const confirmed = read !== null && typed.trim() === String(read.count);
  const remove = async () => {
    if (!read || !confirmed) return;
    setBusy(true);
    setError(null);
    try {
      await graphPost('nodes/delete', { workspace_id: workspaceId, graph_uri: graphUri, individual_uri: uri, expected_triples: read.count });
      onRemoved();
    } catch (failure) {
      setError(failureText(failure, msg('graph.individualPage.removeFailed')));
      setTyped('');
      setAttempt((value) => value + 1);
    } finally {
      setBusy(false);
    }
  };
  const term = (value: string, kind: 'literal' | 'iri') =>
    kind === 'iri' ? (
      <span title={value} className={value === uri ? 'font-medium' : undefined}>
        {value === uri ? title : localName(value)}
      </span>
    ) : (
      <span title={value}>“{shortenInstanceTitle(value, 60)}”</span>
    );
  return (
    <Dialog
      title={t('removeTitle', { name: shortenInstanceTitle(title, 60) })}
      description={t('removeDescription')}
      tone="danger"
      size="lg"
      dismissible={!busy}
      onClose={onClose}
      onSubmit={() => void remove()}
      footer={
        <>
          <Button variant="ghost" disabled={busy} onClick={onClose}>
            {tc('cancel')}
          </Button>
          <Button variant="destructive" data-action="confirm-remove-instance" disabled={!confirmed || busy} onClick={() => void remove()}>
            <Trash2 size={16} aria-hidden />
            {busy ? t('removing') : t('removeTriples', { count: read?.count ?? 0 })}
          </Button>
        </>
      }
    >
      {error ? <Notice tone="error">{text(error)}</Notice> : null}
      {!read ? (
        error ? null : <Loading label={t('readingTriples')} />
      ) : (
        <div className="space-y-3">
          <div className="graph-individual-remove-triples" data-remove-triples={read.count}>
            <table className="access-policy-table ontology-term-table">
              <thead>
                <tr>
                  <th>{t('subject')}</th>
                  <th>{t('predicate')}</th>
                  <th>{t('object')}</th>
                </tr>
              </thead>
              <tbody>
                {read.triples.map((triple, index) => (
                  <tr key={index}>
                    <td>{term(triple.subject, 'iri')}</td>
                    <td title={triple.predicate}>{localName(triple.predicate)}</td>
                    <td>{term(triple.object, triple.object_kind)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <label className="account-profile-field">
            <span className="account-profile-field-label">
              {t.rich('typeCount', { count: read.count, strong: (chunks) => <strong>{chunks}</strong> })}
            </span>
            <input className={INPUT} inputMode="numeric" value={typed} data-autofocus aria-label={t('triplesCount')} onChange={(event) => setTyped(event.target.value)} />
          </label>
        </div>
      )}
    </Dialog>
  );
}

export function GraphIndividualPage({
  workspaceId,
  graphUri,
  graphLabel,
  uri,
  bucketOf,
  canWrite,
  backLabel,
  onBack,
  onClose,
  onOpenIndividual,
  individualHref,
}: {
  workspaceId: string;
  graphUri: string;
  graphLabel?: string;
  uri: string;
  bucketOf: (classUri: string) => BfoBucketDef;
  canWrite: boolean;
  backLabel: string;
  onBack: () => void;
  onClose: () => void;
  onOpenIndividual: (uri: string) => void;
  /** The address of an instance's page: its relationships link there (a new tab on Ctrl/Cmd-click). */
  individualHref?: (uri: string) => string;
}) {
  const t = useTranslations('graph.individualPage');
  const tc = useTranslations('common');
  const text = useText();
  const detail = useGraphRequest<InstanceDetail>('discovery/instance-detail', {
    workspace_id: workspaceId,
    graph_uri: graphUri,
    instance_uri: uri,
  });
  const data = detail.data;
  // The classes of the instance's graph, for its Type.
  const catalogRead = explorerRequest({ scope: 'workspace', workspaceId }, 'catalog', { graph_uris: [graphUri] });
  const catalog = useGraphRequest<ExplorerCatalog>(catalogRead.endpoint, catalogRead.body);
  const title = data ? resolveInstanceDisplayTitle({ uri, label: data.label, dataProperties: data.data_properties }) : localName(uri);
  const classUri = data?.class_uri || '';
  const classLabel = data?.class_label || (classUri ? localName(classUri) : '');
  const groups = useMemo(() => groupProperties(data?.data_properties ?? []), [data]);
  const fields = useMemo(() => orderFields(groups), [groups]);
  const relations = useMemo(() => data?.relations ?? [], [data]);
  const relationGroups = useMemo(() => groupRelations(relations), [relations]);
  // The schema graph's definitions and examples of its properties (data and object), shown under a field's name on demand.
  const termIris = useMemo(
    () => [...new Set([...groups.map((group) => group.uri), ...relations.map((relation) => relation.predicate_uri).filter(Boolean)])].sort(),
    [groups, relations],
  );
  const definitionsRead = useGraphRequest<{ definitions: Record<string, string>; examples?: Record<string, string[]> }>(
    'nodes/definitions',
    { workspace_id: workspaceId, graph_uri: graphUri, iris: termIris },
    termIris.length > 0,
  );
  const definitions = definitionsRead.data?.definitions ?? {};
  const examples = definitionsRead.data?.examples ?? {};
  const setField = (predicate: string) => (next: string[]) => setValues((old) => ({ ...old, [predicate]: next }));

  const [values, setValues] = useState<ValuesDraft>({});
  // Relationships as edited, and the names of the instances picked for them.
  const [relationsDraft, setRelationsDraft] = useState<RelationsDraft>({});
  const [pickedLabels, setPickedLabels] = useState<Record<string, string>>({});
  const [type, setType] = useState('');
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saveError, setSaveError] = useState<Text | null>(null);
  const [removing, setRemoving] = useState(false);
  // A new read of the instance (after Save, or another) starts a new draft.
  useEffect(() => {
    setValues({});
    setRelationsDraft({});
    setType(data?.class_uri || '');
  }, [data]);

  const typeChange = { from: classUri, to: type || classUri };
  const relationEdits = relationChanges(relationGroups, relationsDraft);
  const dirty = canWrite && (isDirty(groups, values, typeChange) || relationEdits.remove.length + relationEdits.add.length > 0);
  const relatedLabels = useMemo(() => new Map(relations.map((relation) => [relation.other_uri, relation.other_label || localName(relation.other_uri)])), [relations]);
  const labelOf = (target: string) => pickedLabels[target] || relatedLabels.get(target) || localName(target);
  const bucket = bucketOf(typeChange.to);
  // The classes of the graph's instances (not their BFO ancestors); two of one label told apart.
  const classes = useMemo(() => {
    const listed = (catalog.data?.classes ?? [])
      .filter((item) => item.count > 0 || item.uri === classUri)
      .map((item): TypeOption => ({ uri: item.uri, label: item.label || localName(item.uri), description: item.description }));
    if (classUri && !listed.some((item) => item.uri === classUri)) listed.push({ uri: classUri, label: classLabel });
    const seen = new Map<string, number>();
    for (const item of listed) seen.set(item.label.toLowerCase(), (seen.get(item.label.toLowerCase()) ?? 0) + 1);
    return listed
      .map((item) => ((seen.get(item.label.toLowerCase()) ?? 0) > 1 ? { ...item, label: `${item.label} (${item.uri.replace(/^https?:\/\//, '')})` } : item))
      .sort((a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }));
  }, [catalog.data, classUri, classLabel]);

  // Its logo: a logo property's, else a hasLogo instance's.
  const hasLogo = relations.find((relation) => relation.role === 'domain' && isHasLogoRelation(relation.predicate_uri, relation.predicate_label));
  const logoInstance = useGraphRequest<InstanceDetail>(
    'discovery/instance-detail',
    { workspace_id: workspaceId, graph_uri: graphUri, instance_uri: hasLogo?.other_uri ?? '' },
    Boolean(hasLogo),
  );
  const logos = useMemo(() => {
    const own = draftLogos(groups, values);
    const linked = logoInstance.data ? logoOfLogoInstance(logoInstance.data.data_properties ?? []) : null;
    return linked ? [...own, linked] : own;
  }, [groups, values, logoInstance.data]);
  // One that does not load (a private asset, a dead link) gives way to the next.
  const [failedLogos, setFailedLogos] = useState<string[]>([]);
  // Saved changes read the logo again: a storage path is served once the instance holds it.
  const [revision, setRevision] = useState(0);
  const logo = logos.find((item) => !failedLogos.includes(item.value)) ?? null;
  const ownLogo = logo ? draftLogos(groups, values).some((item) => item.value === logo.value) : true;
  const logoSrc = useLogoSrc(
    workspaceId,
    logo,
    (value) => setFailedLogos((old) => [...old, value]),
    { graphUri, uri: ownLogo || !hasLogo ? uri : hasLogo.other_uri, revision },
  );
  const setLogo = (kind: 'url' | 'path' | null, value = '') => {
    const next = { ...values };
    for (const group of groups) {
      if (isLogoUrlProperty(group.uri, group.label) || isLogoPathProperty(group.uri, group.label)) {
        if (kind === null) next[group.uri] = [];
      }
    }
    if (kind) {
      const predicate = logoPredicate(groups, kind);
      const current = groups.find((group) => group.uri === predicate);
      const others = (predicate in next ? next[predicate] : current?.values ?? []).filter((old) => old !== value);
      // A new URL leads the logo's values; a path replaces the path.
      next[predicate] = kind === 'url' ? [value, ...others] : [value];
    }
    setValues(next);
  };

  const save = async () => {
    if (!dirty) return;
    setSaving(true);
    setSaveError(null);
    try {
      const { remove, add } = saveChanges(groups, values, typeChange);
      await graphPost('nodes/save', {
        workspace_id: workspaceId,
        graph_uri: graphUri,
        individual_uri: uri,
        remove: [...remove, ...relationEdits.remove],
        add: [...add, ...relationEdits.add],
      });
      setSaved(true);
      setFailedLogos([]);
      setRevision((old) => old + 1);
      window.setTimeout(() => setSaved(false), 2000);
      // Read again in the background: the page stays as it is until the saved instance lands.
      revalidateGraphReads();
      detail.refresh();
    } catch (failure) {
      setSaveError(failureText(failure, msg('graph.individualPage.saveFailed')));
    } finally {
      setSaving(false);
    }
  };
  const discard = () => {
    setValues({});
    setRelationsDraft({});
    setType(classUri);
    setSaveError(null);
  };

  let body: ReactNode;
  if (detail.loading && !data) body = <Loading label={t('loadingInstance')} />;
  else if (detail.error || !data)
    body = (
      <Notice tone="error">
        {detail.error || t('unreadable')}{' '}
        <button type="button" className="underline" onClick={detail.retry}>
          {tc('retry')}
        </button>
      </Notice>
    );
  else
    body = (
      <article className="min-w-0 flex-1" aria-label={title}>
        <div className="access-policy-page access-instance-page ontology-term-page" data-individual-page={uri}>
          <section className="access-policy-editor access-policy-editor-sections" aria-label={t('instanceSection', { name: title })}>
            <InstanceHeader
              name={<span title={shortenInstanceTitle(title) === title ? undefined : title}>{shortenInstanceTitle(title)}</span>}
              id={uri}
              showId
              badge={
                <>
                  <span className="platform-users-badge access-policy-badge">{tc('instance')}</span>
                  {canWrite ? null : (
                    <span
                      className="platform-users-badge access-policy-badge"
                      data-read-only=""
                      title={t('readOnlyTitle')}
                    >
                      {tc('readOnly')}
                    </span>
                  )}
                </>
              }
              meta={
                <span className="flex flex-wrap items-center gap-2" data-instance-bucket="">
                  <span className="h-2.5 w-2.5 shrink-0 rounded-full border" style={{ backgroundColor: bucket.color, borderColor: bucket.border }} aria-hidden />
                  <span title={bucket.uri || text(bucket.description)}>{bfoBucketName(bucket, text)}</span>
                </span>
              }
              avatar={
                <div className="account-profile-avatar-wrapper ontology-term-avatar">
                  <ImageSquare
                    src={logoSrc}
                    alt={t('logoAlt', { name: title })}
                    label={title}
                    fallback={<OntologyTopicIcon subject={{ id: typeChange.to, name: classLabel || title, type: 'entity' }} />}
                    currentPath={logo?.kind === 'path' ? logo.value : null}
                    sources={['upload', 'url', 'path']}
                    description={t('logoDescription')}
                    disabled={!canWrite}
                    disabledReason={t('logoDisabled')}
                    onCommit={canWrite ? async (value) => setLogo(value ? 'url' : null, value ?? '') : undefined}
                    onCommitPath={canWrite ? async (path) => setLogo('path', path) : undefined}
                    onUpload={canWrite ? (file) => uploadObjectImage(workspaceId, file) : undefined}
                    onImageError={() => logo && setFailedLogos((old) => [...old, logo.value])}
                  />
                </div>
              }
              actions={
                canWrite ? (
                  <>
                    <button type="button" className="org-member-detail-remove-button" data-action="remove-individual" onClick={() => setRemoving(true)}>
                      <Trash2 size={16} aria-hidden />
                      {t('removeInstance')}
                    </button>
                    <button
                      type="button"
                      onClick={() => void save()}
                      disabled={!dirty || saving}
                      data-action="save-individual"
                      className={saved ? 'org-settings-primary-button org-settings-primary-button-saved' : 'org-settings-primary-button'}
                    >
                      <Save size={16} aria-hidden />
                      {saved ? tc('savedBang') : saving ? tc('saving') : tc('saveChanges')}
                    </button>
                  </>
                ) : undefined
              }
            />
            {saveError ? <Notice tone="error">{text(saveError)}</Notice> : null}
            {dirty ? (
              <div className="org-settings-general-draft" role="status">
                <p className="org-settings-general-draft-text">{tc('unsavedChanges')}</p>
                <button type="button" onClick={discard} className="org-settings-general-draft-discard">
                  {tc('discardChanges')}
                </button>
              </div>
            ) : null}
            <Card>
              <div className="account-profile-form-grid graph-individual-fields">
                <div className="account-profile-field">
                  <label className="account-profile-field-label" htmlFor="individual-graph" title={graphUri}>
                    {tc('graph')}
                  </label>
                  <ValueBox id="individual-graph" value={graphLabel || localName(graphUri)} label={tc('graph')} title={graphUri} />
                </div>
                {fields.label ? (
                  <PropertyField
                    key={fields.label.uri}
                    index={0}
                    group={fields.label}
                    values={draftValues(fields.label, values)}
                    editable={canWrite}
                    workspaceId={workspaceId}
                    holder={{ graphUri, uri, revision }}
                    definition={definitions[fields.label.uri]}
                    examples={examples[fields.label.uri]}
                    onChange={setField(fields.label.uri)}
                  />
                ) : null}
                {canWrite ? (
                  <div className="account-profile-field">
                    <label className="account-profile-field-label" htmlFor="individual-type" title={RDF_TYPE}>
                      {tc('type')} <FieldCurie iri={RDF_TYPE} />
                    </label>
                    <TypePicker id="individual-type" value={typeChange.to} options={classes} onChange={setType} />
                  </div>
                ) : (
                  field(
                    'individual-type',
                    tc('type'),
                    classUri ? (
                      <Link className="text-workspace-accent hover:underline" href={classDefinitionHref(workspaceId, classUri)} title={classUri}>
                        {classLabel}
                      </Link>
                    ) : (
                      <span className="text-muted-foreground">{t('notTyped')}</span>
                    ),
                    false,
                    RDF_TYPE,
                  )
                )}
                {fields.altLabel ? (
                  <PropertyField
                    key={fields.altLabel.uri}
                    index={1}
                    group={fields.altLabel}
                    values={draftValues(fields.altLabel, values)}
                    editable={canWrite}
                    workspaceId={workspaceId}
                    holder={{ graphUri, uri, revision }}
                    definition={definitions[fields.altLabel.uri]}
                    examples={examples[fields.altLabel.uri]}
                    onChange={setField(fields.altLabel.uri)}
                  />
                ) : null}
              </div>
            </Card>
            <Card
              title={tc('dataProperties')}
              description={t('dataPropertiesDescription', { count: fields.rest.length })}
            >
              {fields.rest.length ? (
                <div className="account-profile-form-grid graph-individual-fields" data-data-properties>
                {fields.rest.map((group, index) => (
                  <PropertyField
                    key={group.uri}
                    index={index + 2}
                    group={group}
                    values={draftValues(group, values)}
                    editable={canWrite}
                    workspaceId={workspaceId}
                    holder={{ graphUri, uri, revision }}
                    definition={definitions[group.uri]}
                    examples={examples[group.uri]}
                    preview={isLogoUrlProperty(group.uri, group.label) ? 'url' : isLogoPathProperty(group.uri, group.label) ? 'path' : undefined}
                    onChange={setField(group.uri)}
                  />
                ))}
                </div>
              ) : (
                <p className="access-policy-muted">{t('noDataProperty')}</p>
              )}
            </Card>
            <Card
              title={t('relationships')}
              description={relations.length ? t('relationshipsDescription') : t('noRelationships')}
            >
              {relations.length ? (
                <div className="graph-individual-relations-groups" data-relationships>
                  <RelationDirection
                    direction="outgoing"
                    title={title}
                    groups={relationGroups.outgoing}
                    draft={relationsDraft}
                    labelOf={labelOf}
                    editable={canWrite}
                    workspaceId={workspaceId}
                    graphUri={graphUri}
                    onChange={(predicate, next) => setRelationsDraft((old) => ({ ...old, [relationKey('outgoing', predicate)]: next }))}
                    onPicked={(item) => setPickedLabels((old) => ({ ...old, [item.uri]: item.label }))}
                    definitions={definitions}
                    examples={examples}
                    individualHref={individualHref}
                    onOpenIndividual={onOpenIndividual}
                  />
                  <RelationDirection
                    direction="incoming"
                    title={title}
                    groups={relationGroups.incoming}
                    draft={relationsDraft}
                    labelOf={labelOf}
                    editable={canWrite}
                    workspaceId={workspaceId}
                    graphUri={graphUri}
                    onChange={(predicate, next) => setRelationsDraft((old) => ({ ...old, [relationKey('incoming', predicate)]: next }))}
                    onPicked={(item) => setPickedLabels((old) => ({ ...old, [item.uri]: item.label }))}
                    definitions={definitions}
                    examples={examples}
                    individualHref={individualHref}
                    onOpenIndividual={onOpenIndividual}
                  />
                </div>
              ) : null}
            </Card>
            <InstanceExplore
              workspaceId={workspaceId}
              graphUri={graphUri}
              graphLabel={graphLabel || localName(graphUri)}
              uri={uri}
              classes={catalog.data?.classes ?? []}
              bucketOf={bucketOf}
              onOpenIndividual={onOpenIndividual}
            />
          </section>
        </div>
        {removing ? (
          <RemoveInstanceDialog
            workspaceId={workspaceId}
            graphUri={graphUri}
            uri={uri}
            title={title}
            onClose={() => setRemoving(false)}
            onRemoved={() => {
              setRemoving(false);
              window.dispatchEvent(new Event('graph-cache-refresh'));
              onClose();
            }}
          />
        ) : null}
      </article>
    );

  return (
    <div className="ontology-page ontology-page--detail graph-individual-page">
      <div className="ontology-detail-chrome">
        <div className="ontology-detail-toolbar">
          <button type="button" className="access-policy-back shrink-0" data-action="back" onClick={onBack}>
            <ArrowLeft size={14} aria-hidden /> {backLabel}
          </button>
          <button type="button" className="ontology-page-close shrink-0" aria-label={tc('close')} onClick={onClose}>
            <X size={18} aria-hidden />
          </button>
        </div>
      </div>
      <main className="ontology-page-body ontology-page-body--detail">
        <div className="ontology-page-entry">{body}</div>
      </main>
    </div>
  );
}
