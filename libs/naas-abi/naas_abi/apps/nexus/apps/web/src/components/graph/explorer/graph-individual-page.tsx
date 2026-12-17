'use client';

/**
 * An individual's own page in the Knowledge graph, laid out as a term's on the Ontology page
 * (`ontology-term-page`): back to where it was opened and close, then its header (its class's
 * icon, its name, Individual, its IRI), its fields (BFO 7 buckets, class, graph, data
 * properties), its network and its relationships. Editing stays on the graph's editor page.
 */
import { useMemo, useState, type ReactNode } from 'react';
import dynamic from 'next/dynamic';
import Link from 'next/link';
import { ArrowLeft, ArrowUpRight, X } from 'lucide-react';
import { InstanceHeader } from '@/components/access/instance-header';
import { OntologyTopicIcon } from '@/components/ontology/ontology-topic-icon';
import { Card } from '@/components/ui/card';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { useGraphRequest } from '@/hooks/use-graph-request';
import { bfoBucketName, type BfoBucketDef } from '@/lib/bfo-buckets';
import { classDefinitionHref, individualHref } from '@/lib/graph-instance-browser';
import { resolveInstanceDisplayTitle, shortenInstanceTitle } from '@/lib/instance-display-title';
import { sortInstanceProperties } from '@/lib/instance-property-order';
import { cn } from '@/lib/utils';
import { individualsNetwork, type GraphIndividual } from '@/lib/graph-explorer-page';
import type { InstanceDetail } from '../instance-detail-editor';
import { InstanceInspector } from '../instance-inspector';
import { graphNetworkRead, type NetworkRead } from './graph-individuals-network';
import '@/components/ontology/ontology-context.css';
import '../instance-browser.css';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import '@/app/account/profile/profile.css';
import '@/components/access/instance-header.css';
import '@/components/access/policies/policies.css';
import '@/components/ontology/ontology-detail.css';
import '@/components/ontology/ontology-page.css';
import '@/components/shell/sidebar/ontology-dictionary-entry.css';

const localName = (uri: string) => uri.split(/[#/]/).filter(Boolean).pop() || uri;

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

function field(id: string, label: string, children: ReactNode, fullWidth = false) {
  return (
    <div className={cn('account-profile-field', fullWidth && 'access-policy-description-field')} key={id}>
      <span className="account-profile-field-label" id={`${id}-label`}>
        {label}
      </span>
      <div className="ontology-term-field-value text-sm leading-6" id={id} aria-labelledby={`${id}-label`}>
        {children}
      </div>
    </div>
  );
}

function readOnlyText(id: string, label: string, value: string, title?: string) {
  const multiline = value.length > 80 || value.includes('\n');
  const shared = {
    id,
    value,
    title,
    readOnly: true,
    'aria-readonly': true as const,
    placeholder: 'Not specified',
    className: 'account-profile-field-input account-profile-field-input-readonly',
  };
  return (
    <div className={cn('account-profile-field', multiline && 'access-policy-description-field')} key={id}>
      <label className="account-profile-field-label" htmlFor={id} title={title}>
        {label}
      </label>
      {multiline ? <textarea {...shared} rows={3} className={cn(shared.className, 'ontology-term-field-area')} /> : <input type="text" {...shared} />}
    </div>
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
  const title = data ? resolveInstanceDisplayTitle({ uri, label: data.label, dataProperties: data.data_properties }) : localName(uri);
  const classUri = data?.class_uri || '';
  const classLabel = data?.class_label || (classUri ? localName(classUri) : '');
  const bucket = bucketOf(classUri);
  const properties = data ? sortInstanceProperties(data.data_properties ?? []) : [];
  const relations = data?.relations ?? [];

  let body: ReactNode;
  if (detail.loading) body = <Loading label="Loading instance…" />;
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
              badge={<span className="platform-users-badge access-policy-badge">Instance</span>}
              avatar={
                <div className="account-profile-avatar-wrapper ontology-term-avatar">
                  <OntologyTopicIcon subject={{ id: classUri, name: classLabel || title, type: 'entity' }} />
                </div>
              }
              actions={
                canWrite ? (
                  <Link className="org-settings-primary-button" data-action="edit-individual" href={individualHref(workspaceId, graphUri, classUri, uri)}>
                    Edit
                  </Link>
                ) : undefined
              }
            />
            <Card>
              <div className="account-profile-form-grid">
                {field(
                  'individual-bfo',
                  'BFO 7 buckets',
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="h-2.5 w-2.5 shrink-0 rounded-full border" style={{ backgroundColor: bucket.color, borderColor: bucket.border }} aria-hidden />
                    <span title={bucket.uri || bucket.description}>
                      {bfoBucketName(bucket)}
                    </span>
                  </span>,
                )}
                {field(
                  'individual-class',
                  'Instance of',
                  classUri ? (
                    <Link className="text-workspace-accent hover:underline" href={classDefinitionHref(workspaceId, classUri)} title={classUri}>
                      {classLabel}
                    </Link>
                  ) : (
                    <span className="text-muted-foreground">Not typed</span>
                  ),
                )}
                {readOnlyText('individual-graph', 'Graph', graphLabel || localName(graphUri), graphUri)}
                {properties.map((property, index) =>
                  readOnlyText(
                    `individual-property-${index}`,
                    property.predicate_label || localName(property.predicate_uri),
                    property.value,
                    property.predicate_uri,
                  ),
                )}
              </div>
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
          </section>
        </div>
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
