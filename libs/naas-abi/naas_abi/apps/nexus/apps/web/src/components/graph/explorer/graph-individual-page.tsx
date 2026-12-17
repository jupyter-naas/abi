'use client';

/**
 * An instance's own page in the Knowledge graph, laid out as a term's on the Ontology page
 * (`ontology-term-page`): back and close, then its header (its logo or its class's icon, its
 * name, its IRI, its BFO 7 bucket; Save changes and Remove instance), its Type and Graph, its
 * data properties (a property with several values lists them, each editable and removable),
 * its relationships (read only for now) and its network.
 *
 * Edits are a draft until Save changes: the old triples are removed and the new inserted in
 * the instance's graph (`POST /api/graph/nodes/save`, the triple store's remove then insert).
 * Remove instance lists every triple the instance is in, subject or object, and removes them
 * once their count is typed (`/nodes/triples`, `/nodes/delete` with `expected_triples`).
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import dynamic from 'next/dynamic';
import Link from 'next/link';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import { ArrowLeft, ArrowUpRight, Check, ChevronDown, ChevronRight, ImageOff, Pencil, Save, Trash2, X } from 'lucide-react';
import { InstanceHeader } from '@/components/access/instance-header';
import { ImageSquare } from '@/components/image-square';
import { OntologyTopicIcon } from '@/components/ontology/ontology-topic-icon';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Dialog } from '@/components/ui/dialog';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { useGraphRequest } from '@/hooks/use-graph-request';
import { bfoBucketName, type BfoBucketDef } from '@/lib/bfo-buckets';
import { getApiUrl } from '@/lib/config';
import { explorerRequest, type ExplorerCatalog } from '@/lib/graph-explorer';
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
import { cn } from '@/lib/utils';
import { individualsNetwork, type GraphIndividual } from '@/lib/graph-explorer-page';
import { authFetch } from '@/stores/auth';
import type { InstanceDetail } from '../instance-detail-editor';
import { InstanceInspector } from '../instance-inspector';
import { graphNetworkRead, type NetworkRead } from './graph-individuals-network';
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
    throw new Error(typeof payload?.detail === 'string' ? payload.detail : 'The change could not be saved. Please try again.');
  }
  return (await response.json()) as T;
}

const OntologyFileNetworkFlow = dynamic(
  () => import('@/components/ontology/ontology-file-network-flow').then((mod) => mod.OntologyFileNetworkFlow),
  { ssr: false, loading: () => <p className="ontology-context-note">Loading network…</p> },
);

/**
 * The Network block of an individual's page, as a term page's: the individual and those its
 * relationships reach, placed in the BFO 7 buckets. Their classes come from the graph's
 * network read (the Network tab's); one it does not reach sits under Other.
 */
function IndividualNetworkBlock({
  workspaceId,
  graphUri,
  graphLabel,
  detail,
  title,
  bucketOf,
  onOpenIndividual,
}: {
  workspaceId: string;
  graphUri: string;
  graphLabel?: string;
  detail: InstanceDetail;
  title: string;
  bucketOf: (classUri: string) => BfoBucketDef;
  onOpenIndividual: (uri: string) => void;
}) {
  const read = graphNetworkRead({ scope: 'workspace', workspaceId }, graphUri);
  const known = useGraphRequest<NetworkRead>(read.endpoint, read.body);
  const [zones, setZones] = useState(true);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [focusRequestKey, setFocusRequestKey] = useState(0);
  const graph = useMemo(() => {
    const classes = new Map<string, GraphIndividual>();
    for (const item of [...(known.data?.items ?? []), ...(known.data?.neighbors ?? [])]) if (item.class_uri) classes.set(item.uri, item);
    const relations = detail.relations ?? [];
    const others = [...new Map(relations.map((relation) => [relation.other_uri, relation])).values()];
    const items: GraphIndividual[] = [
      { uri: detail.uri, label: title, class_uri: detail.class_uri, class_label: detail.class_label },
      ...others.map((relation) => ({
        uri: relation.other_uri,
        label: relation.other_label || localName(relation.other_uri),
        class_uri: classes.get(relation.other_uri)?.class_uri ?? '',
        class_label: classes.get(relation.other_uri)?.class_label ?? '',
      })),
    ];
    return individualsNetwork(
      {
        items,
        relations: relations.map((relation) => ({
          source: relation.role === 'domain' ? detail.uri : relation.other_uri,
          target: relation.role === 'domain' ? relation.other_uri : detail.uri,
          predicate: relation.predicate_uri,
          label: relation.predicate_label || localName(relation.predicate_uri),
        })),
      },
      bucketOf,
      { relations: true },
    );
  }, [known.data, detail, title, bucketOf]);
  const selected = graph.nodes.find((node) => node.id === selectedId && node.id !== detail.uri) ?? null;
  const badge = 'inline-flex shrink-0 items-center bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary';
  return (
    <section className="ontology-context-network" aria-label={`Network for ${title}`}>
      <div className="ontology-context-network-head">
        <div className="min-w-0">
          <div className="flex min-w-0 items-center gap-2">
            <h2>Network</h2>
            <span className={badge}>
              {graph.nodes.length.toLocaleString()} {graph.nodes.length === 1 ? 'instance' : 'instances'}
            </span>
            <span className={badge}>
              {graph.edges.length.toLocaleString()} {graph.edges.length === 1 ? 'relationship' : 'relationships'}
            </span>
          </div>
          <p className="mt-0.5 text-sm text-muted-foreground">This instance and the instances its relationships connect it to, placed in the BFO 7 buckets.</p>
        </div>
        {graph.edges.length > 0 && (
          <button type="button" className="ontology-quick-filter" aria-pressed={zones} onClick={() => setZones((on) => !on)}>
            Zone
          </button>
        )}
      </div>
      {graph.edges.length ? (
        <>
          <div className="ontology-context-network-stage">
            <div className="ontology-context-network-canvas">
              <OntologyFileNetworkFlow
                key={detail.uri}
                nodes={graph.nodes}
                edges={graph.edges}
                zones={zones}
                selectedNodeId={selectedId}
                focusRequestKey={focusRequestKey}
                onSelect={setSelectedId}
              />
            </div>
          </div>
          {selected ? (
            <div className="graph-individual-network-inspector">
              <InstanceInspector
                key={selected.id}
                instance={{
                  uri: selected.id,
                  label: selected.label,
                  class_uri: String(selected.properties.class_uri || ''),
                  class_label: String(selected.properties.class_label || ''),
                }}
                graphUri={graphUri}
                graphLabel={graphLabel}
                workspaceId={workspaceId}
                onClose={() => setSelectedId(null)}
                onSelectInstance={(instance) => {
                  if (graph.nodes.some((node) => node.id === instance.uri)) {
                    setSelectedId(instance.uri);
                    setFocusRequestKey((value) => value + 1);
                  } else onOpenIndividual(instance.uri);
                }}
                onOpenPage={() => onOpenIndividual(selected.id)}
              />
            </div>
          ) : null}
        </>
      ) : (
        <p className="ontology-context-note">No relationships to display.</p>
      )}
    </section>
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
  const shared = {
    id,
    value,
    title,
    'aria-label': label,
    placeholder: 'Not specified',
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
          <span className="min-w-0 flex-1 truncate text-left">{current ? current.label : value ? localName(value) : 'Not typed'}</span>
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
              placeholder="Filter classes"
              aria-label="Filter classes"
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
            {!shown.length ? <p className={menuClasses.note}>No class matches “{query}”.</p> : null}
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
  definition,
  open,
  onToggle,
}: {
  id?: string;
  htmlFor?: string;
  label: string;
  iri: string;
  count?: number;
  definition?: string;
  open: boolean;
  onToggle: () => void;
}) {
  const after = (
    <>
      {' '}
      <FieldCurie iri={iri} />
      {count && count > 1 ? <span className="text-xs font-normal text-muted-foreground"> · {count} values</span> : null}
    </>
  );
  if (!definition) {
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
      <button type="button" className="graph-individual-field-name" aria-expanded={open} title={open ? 'Hide its definition' : 'Show its definition'} data-action="toggle-definition" onClick={onToggle}>
        <ChevronRight size={14} aria-hidden className={cn('transition-transform', open && 'rotate-90')} />
        {label}
      </button>
      {after}
    </span>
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
  onChange: (values: string[]) => void;
}) {
  const [editing, setEditing] = useState<number | null>(null);
  const [defined, setDefined] = useState(false);
  const name = (labelId?: string, count?: number) => (
    <FieldName id={labelId} htmlFor={labelId ? undefined : id} count={count} label={group.label} iri={group.uri} definition={definition} open={defined} onToggle={() => setDefined((old) => !old)} />
  );
  const definitionText = definition && defined ? <p className="graph-individual-field-definition" data-field-definition={group.uri}>{definition}</p> : null;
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
                label={`${group.label} ${at + 1}`}
                onChange={(next) => onChange(values.map((old, i) => (i === at ? next : old)))}
              />
            ) : (
              <span className="graph-individual-value-text" title={value}>
                {value || <span className="text-muted-foreground">Empty</span>}
              </span>
            )}
            {editable ? (
              <span className="graph-individual-value-actions">
                <button
                  type="button"
                  className="graph-individual-value-action"
                  aria-label={editing === at ? `Done editing ${group.label} ${at + 1}` : `Edit ${group.label} ${at + 1}`}
                  aria-pressed={editing === at}
                  data-action="edit-value"
                  onClick={() => setEditing(editing === at ? null : at)}
                >
                  <Pencil size={14} aria-hidden />
                </button>
                <button
                  type="button"
                  className="graph-individual-value-action"
                  aria-label={`Remove ${group.label} ${at + 1}`}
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
        {!values.length ? <li className="graph-individual-value text-muted-foreground">All values removed: saving deletes them.</li> : null}
      </ul>
    </div>
  );
}

/** A logo value's image, small, beside it in its field; a broken one says it does not load. */
function LogoThumb({ workspaceId, source, holder }: { workspaceId: string; source: LogoSource; holder?: { graphUri: string; uri: string; revision?: number } }) {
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
            ? 'No image at this path in the storage (a new path shows once saved).'
            : 'This image does not load (the link is dead or refuses this site).'
          : source.value
      }
    >
      {broken ? (
        <ImageOff size={16} aria-label="Image does not load" />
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
    // The storage key the instance holds (served for it by the graph), else the workspace's
    // files, else the platform's (for platform admins).
    const graphUri = holder?.graphUri;
    const holderUri = holder?.uri;
    const read = async () => {
      if (graphUri && holderUri) {
        const params = new URLSearchParams({ workspace_id: workspaceId, graph_uri: graphUri, individual_uri: holderUri, path });
        const response = await authFetch(`${getApiUrl()}/api/graph/nodes/image?${params}`);
        if (response.ok) return response;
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
  const [read, setRead] = useState<TriplesRead | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    setRead(null);
    graphPost<TriplesRead>('nodes/triples', { workspace_id: workspaceId, graph_uri: graphUri, individual_uri: uri })
      .then((data) => active && setRead(data))
      .catch((failure: unknown) => active && setError(failure instanceof Error ? failure.message : 'Could not read its triples.'));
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
      setError(failure instanceof Error ? failure.message : 'Could not remove the instance.');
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
      title={`Remove ${shortenInstanceTitle(title, 60)}`}
      description="Removes every triple of this graph the instance is in: its own, and those that mention it as their object."
      tone="danger"
      size="lg"
      dismissible={!busy}
      onClose={onClose}
      onSubmit={() => void remove()}
      footer={
        <>
          <Button variant="ghost" disabled={busy} onClick={onClose}>
            Cancel
          </Button>
          <Button variant="destructive" data-action="confirm-remove-instance" disabled={!confirmed || busy} onClick={() => void remove()}>
            <Trash2 size={16} aria-hidden />
            {busy ? 'Removing…' : `Remove ${read?.count ?? ''} triples`}
          </Button>
        </>
      }
    >
      {error ? <Notice tone="error">{error}</Notice> : null}
      {!read ? (
        error ? null : <Loading label="Reading its triples…" />
      ) : (
        <div className="space-y-3">
          <div className="graph-individual-remove-triples" data-remove-triples={read.count}>
            <table className="access-policy-table ontology-term-table">
              <thead>
                <tr>
                  <th>Subject</th>
                  <th>Predicate</th>
                  <th>Object</th>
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
              Type <strong>{read.count}</strong>, the number of triples, to remove them
            </span>
            <input className={INPUT} inputMode="numeric" value={typed} data-autofocus aria-label="Number of triples" onChange={(event) => setTyped(event.target.value)} />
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
}) {
  const detail = useGraphRequest<InstanceDetail>('discovery/instance-detail', {
    workspace_id: workspaceId,
    graph_uri: graphUri,
    instance_uri: uri,
  });
  const data = detail.data;
  // The classes of the instance's graph, for its Type.
  const catalogRead = explorerRequest({ scope: 'workspace', workspaceId }, 'catalog', { graph_uris: [graphUri] });
  const catalog = useGraphRequest<ExplorerCatalog>(catalogRead.endpoint, catalogRead.body, canWrite);
  const title = data ? resolveInstanceDisplayTitle({ uri, label: data.label, dataProperties: data.data_properties }) : localName(uri);
  const classUri = data?.class_uri || '';
  const classLabel = data?.class_label || (classUri ? localName(classUri) : '');
  const groups = useMemo(() => groupProperties(data?.data_properties ?? []), [data]);
  const fields = useMemo(() => orderFields(groups), [groups]);
  // The schema graph's definitions of its properties, shown under a field's name on demand.
  const definitionsRead = useGraphRequest<{ definitions: Record<string, string> }>(
    'nodes/definitions',
    { workspace_id: workspaceId, graph_uri: graphUri, iris: groups.map((group) => group.uri) },
    groups.length > 0,
  );
  const definitions = definitionsRead.data?.definitions ?? {};
  const setField = (predicate: string) => (next: string[]) => setValues((old) => ({ ...old, [predicate]: next }));
  const relations = data?.relations ?? [];

  const [values, setValues] = useState<ValuesDraft>({});
  const [type, setType] = useState('');
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [removing, setRemoving] = useState(false);
  // A new read of the instance (after Save, or another) starts a new draft.
  useEffect(() => {
    setValues({});
    setType(data?.class_uri || '');
  }, [data]);

  const typeChange = { from: classUri, to: type || classUri };
  const dirty = canWrite && isDirty(groups, values, typeChange);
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
      await graphPost('nodes/save', { workspace_id: workspaceId, graph_uri: graphUri, individual_uri: uri, remove, add });
      setSaved(true);
      setFailedLogos([]);
      setRevision((old) => old + 1);
      window.setTimeout(() => setSaved(false), 2000);
      window.dispatchEvent(new Event('graph-cache-refresh'));
      detail.refresh();
    } catch (failure) {
      setSaveError(failure instanceof Error ? failure.message : 'The change could not be saved. Please try again.');
    } finally {
      setSaving(false);
    }
  };
  const discard = () => {
    setValues({});
    setType(classUri);
    setSaveError(null);
  };

  let body: ReactNode;
  if (detail.loading && !data) body = <Loading label="Loading instance…" />;
  else if (detail.error || !data)
    body = (
      <Notice tone="error">
        {detail.error || 'This instance could not be read.'}{' '}
        <button type="button" className="underline" onClick={detail.retry}>
          Retry
        </button>
      </Notice>
    );
  else
    body = (
      <article className="min-w-0 flex-1" aria-label={title}>
        <div className="access-policy-page access-instance-page ontology-term-page" data-individual-page={uri}>
          <section className="access-policy-editor access-policy-editor-sections" aria-label={`Instance ${title}`}>
            <InstanceHeader
              name={<span title={shortenInstanceTitle(title) === title ? undefined : title}>{shortenInstanceTitle(title)}</span>}
              id={uri}
              badge={
                <>
                  <span className="platform-users-badge access-policy-badge">Instance</span>
                  {canWrite ? null : (
                    <span
                      className="platform-users-badge access-policy-badge"
                      data-read-only=""
                      title="This workspace reads this graph but does not write it: its graph settings list the graphs it writes."
                    >
                      Read only
                    </span>
                  )}
                </>
              }
              meta={
                <span className="flex flex-wrap items-center gap-2" data-instance-bucket="">
                  <span className="h-2.5 w-2.5 shrink-0 rounded-full border" style={{ backgroundColor: bucket.color, borderColor: bucket.border }} aria-hidden />
                  <span title={bucket.uri || bucket.description}>{bfoBucketName(bucket)}</span>
                </span>
              }
              avatar={
                <div className="account-profile-avatar-wrapper ontology-term-avatar">
                  <ImageSquare
                    src={logoSrc}
                    alt={`${title} logo`}
                    label={title}
                    fallback={<OntologyTopicIcon subject={{ id: typeChange.to, name: classLabel || title, type: 'entity' }} />}
                    currentPath={logo?.kind === 'path' ? logo.value : null}
                    sources={['upload', 'url', 'path']}
                    description="Saved in this instance's logo (a URL) or logo_path (a file path), with Save changes."
                    disabled={!canWrite}
                    disabledReason="Your role in this graph cannot change this instance"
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
                    <button
                      type="button"
                      onClick={() => void save()}
                      disabled={!dirty || saving}
                      data-action="save-individual"
                      className={saved ? 'org-settings-primary-button org-settings-primary-button-saved' : 'org-settings-primary-button'}
                    >
                      <Save size={16} aria-hidden />
                      {saved ? 'Saved!' : saving ? 'Saving...' : 'Save changes'}
                    </button>
                    <button type="button" className="org-member-detail-remove-button" data-action="remove-individual" onClick={() => setRemoving(true)}>
                      <Trash2 size={16} aria-hidden />
                      Remove instance
                    </button>
                  </>
                ) : undefined
              }
            />
            {saveError ? <Notice tone="error">{saveError}</Notice> : null}
            {dirty ? (
              <div className="org-settings-general-draft" role="status">
                <p className="org-settings-general-draft-text">Unsaved changes.</p>
                <button type="button" onClick={discard} className="org-settings-general-draft-discard">
                  Discard changes
                </button>
              </div>
            ) : null}
            <Card>
              <div className="account-profile-form-grid graph-individual-fields">
                <div className="account-profile-field">
                  <label className="account-profile-field-label" htmlFor="individual-graph" title={graphUri}>
                    Graph
                  </label>
                  <ValueBox id="individual-graph" value={graphLabel || localName(graphUri)} label="Graph" title={graphUri} />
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
                    onChange={setField(fields.label.uri)}
                  />
                ) : null}
                {canWrite ? (
                  <div className="account-profile-field">
                    <label className="account-profile-field-label" htmlFor="individual-type" title={RDF_TYPE}>
                      Type <FieldCurie iri={RDF_TYPE} />
                    </label>
                    <TypePicker id="individual-type" value={typeChange.to} options={classes} onChange={setType} />
                  </div>
                ) : (
                  field(
                    'individual-type',
                    'Type',
                    classUri ? (
                      <Link className="text-workspace-accent hover:underline" href={classDefinitionHref(workspaceId, classUri)} title={classUri}>
                        {classLabel}
                      </Link>
                    ) : (
                      <span className="text-muted-foreground">Not typed</span>
                    ),
                    false,
                    RDF_TYPE,
                  )
                )}
                {fields.rest.map((group, index) => (
                  <PropertyField
                    key={group.uri}
                    index={index + 1}
                    group={group}
                    values={draftValues(group, values)}
                    editable={canWrite}
                    workspaceId={workspaceId}
                    holder={{ graphUri, uri, revision }}
                    definition={definitions[group.uri]}
                    preview={isLogoUrlProperty(group.uri, group.label) ? 'url' : isLogoPathProperty(group.uri, group.label) ? 'path' : undefined}
                    onChange={setField(group.uri)}
                  />
                ))}
              </div>
            </Card>
            <Card flush title="Relationships" description={`${relations.length} ${relations.length === 1 ? 'link' : 'links'} to other instances of this graph.`}>
              {relations.length ? (
                <div className="overflow-x-auto">
                  <table className="access-policy-table ontology-term-table">
                    <thead>
                      <tr>
                        <th>Direction</th>
                        <th>Property</th>
                        <th>Instance</th>
                      </tr>
                    </thead>
                    <tbody>
                      {relations.map((relation, index) => (
                        <tr key={`${relation.role}:${relation.predicate_uri}:${relation.other_uri}:${index}`}>
                          <td className="text-xs text-muted-foreground">{relation.role === 'domain' ? 'Outgoing' : 'Incoming'}</td>
                          <td title={relation.predicate_uri}>{relation.predicate_label || localName(relation.predicate_uri)}</td>
                          <td>
                            <button
                              type="button"
                              className="inline-flex items-center gap-1 text-workspace-accent hover:underline"
                              title={relation.other_uri}
                              onClick={() => onOpenIndividual(relation.other_uri)}
                            >
                              {relation.other_label || localName(relation.other_uri)}
                              <ArrowUpRight size={12} aria-hidden />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="access-policy-muted p-4">No relationships recorded for this instance.</p>
              )}
            </Card>
            <IndividualNetworkBlock
              workspaceId={workspaceId}
              graphUri={graphUri}
              graphLabel={graphLabel}
              detail={data}
              title={title}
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
          <button type="button" className="ontology-page-close shrink-0" aria-label="Close" onClick={onClose}>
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
