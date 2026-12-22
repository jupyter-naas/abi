'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { ArrowUpRight, X } from 'lucide-react';
import { OntologyTopicIcon } from '@/components/ontology/ontology-topic-icon';
import { useGraphRequest } from '@/hooks/use-graph-request';
import { useOntologyIconsStore } from '@/stores/ontology-icons';
import { classDefinitionHref, individualHref } from '@/lib/graph-instance-browser';
import { resolveInstanceDisplayTitle } from '@/lib/instance-display-title';
import { sortInstanceProperties } from '@/lib/instance-property-order';
import './instance-browser.css';

export interface DiscoveryInstance {
  uri: string;
  label: string;
  class_uri: string;
  class_label: string;
}

interface InstanceDetail extends DiscoveryInstance {
  data_properties: Array<{ predicate_uri: string; predicate_label: string; value: string }>;
  relations: Array<{ role: 'domain' | 'range'; predicate_uri: string; predicate_label: string; other_uri: string; other_label: string }>;
}

function compactUri(uri: string): string {
  return uri.split(/[#/]/).filter(Boolean).pop() || uri;
}

export function InstanceInspector({ instance, graphUri, graphLabel, workspaceId, onClose, onSelectInstance, onOpenPage, headless = false }: {
  instance: DiscoveryInstance;
  graphUri: string;
  graphLabel?: string;
  workspaceId: string;
  onClose: () => void;
  onSelectInstance?: (instance: DiscoveryInstance) => void;
  /** The Knowledge graph opens the individual's own page there; elsewhere the full page is the editor. */
  onOpenPage?: () => void;
  /** Without its own heading (name, IRI, class): a panel that already shows them. */
  headless?: boolean;
}) {
  const t = useTranslations('graph.instanceInspector');
  const tc = useTranslations('common');
  const text = useText();
  const [roleFilter, setRoleFilter] = useState<'domain' | 'range'>('domain');
  const loadIcons = useOntologyIconsStore(state => state.load);
  useEffect(() => { void loadIcons(workspaceId); }, [workspaceId, loadIcons]);
  const { data: detail, loading, error, retry } = useGraphRequest<InstanceDetail>('discovery/instance-detail', {
    workspace_id: workspaceId, graph_uri: graphUri, instance_uri: instance.uri,
  });
  const label = resolveInstanceDisplayTitle({
    uri: instance.uri,
    label: detail?.label || instance.label,
    dataProperties: detail?.data_properties,
  });
  const classUri = detail?.class_uri || instance.class_uri;
  const classLabel = detail?.class_label || instance.class_label || compactUri(classUri);
  const relations = (detail?.relations ?? []).filter(relation => relation.role === roleFilter);

  return <section className="graph-instance-inspector" aria-label={t('label')}>
    {headless ? null : <header className="graph-browser-heading">
      <div><OntologyTopicIcon subject={{ id: classUri, name: classLabel || label, type: 'entity' }} /><h2>{label}</h2>
        {instance.uri ? <p className="graph-inspector-uri">{instance.uri}</p> : null}
        {classUri && <Link className="graph-browser-class-link" href={classDefinitionHref(workspaceId, classUri)}>{classLabel}<ArrowUpRight size={13} /></Link>}
      </div>
      <button className="graph-browser-icon-button" type="button" aria-label={tc('closeInspector')} onClick={onClose}><X size={16} /></button>
    </header>}
    <div className="graph-inspector-content">
      <section className="graph-inspector-section graph-inspector-graph"><h3>{tc('graph')}</h3>
        <dl className="graph-inspector-properties">
          <div><dt>label</dt><dd>{graphLabel || compactUri(graphUri)}</dd></div>
          <div><dt>uri</dt><dd className="graph-inspector-graph-uri">{graphUri}</dd></div>
        </dl>
      </section>
      {loading ? <p className="graph-browser-message" role="status">{t('loading')}</p> : error ? <p className="graph-browser-message" role="alert">{text(error)} <button type="button" onClick={retry}>{tc('retry')}</button></p> : detail && <>
        <section className="graph-inspector-section"><h3>{t('properties')} <small>{detail.data_properties.length}</small></h3>
          {detail.data_properties.length ? <dl className="graph-inspector-properties">{sortInstanceProperties(detail.data_properties).map((property, index) => <div key={`${property.predicate_uri}:${index}`}><dt title={property.predicate_uri}>{property.predicate_label || compactUri(property.predicate_uri)}</dt><dd>{property.value}</dd></div>)}</dl> : <p className="graph-browser-muted">{t('noProperties')}</p>}
        </section>
        <section className="graph-inspector-section"><h3>{t('relationships')} <small>{detail.relations.length}</small></h3>
          <div className="graph-inspector-directions" aria-label={t('direction')}>{(['domain', 'range'] as const).map(role => <button type="button" key={role} aria-pressed={roleFilter === role} onClick={() => setRoleFilter(role)}>{t('role', { role })} <span>{detail.relations.filter(relation => relation.role === role).length}</span></button>)}</div>
          {relations.length ? <ul className="graph-inspector-relations">{relations.map((relation, index) => <li key={`${relation.predicate_uri}:${relation.other_uri}:${index}`}>
            <span title={relation.predicate_uri}>{relation.predicate_label || compactUri(relation.predicate_uri)}</span>
            {onSelectInstance ? <button type="button" title={relation.other_uri} onClick={() => onSelectInstance({ uri: relation.other_uri, label: relation.other_label, class_uri: '', class_label: '' })}>{relation.other_label || compactUri(relation.other_uri)}<ArrowUpRight size={13} /></button> : <Link title={relation.other_uri} href={individualHref(workspaceId, graphUri, '', relation.other_uri)}>{relation.other_label || compactUri(relation.other_uri)}<ArrowUpRight size={13} /></Link>}
          </li>)}</ul> : <p className="graph-browser-muted">{t('noRelationships', { role: roleFilter })}</p>}
        </section>
      </>}
      <details className="graph-inspector-identifiers"><summary>{t('identifiers')}</summary><dl>{classUri && <><dt>{tc('class')}</dt><dd>{classUri}</dd></>}<dt>{tc('graph')}</dt><dd>{graphUri}</dd></dl></details>
    </div>
    {!headless && <footer className="graph-inspector-footer">{onOpenPage
      ? <button type="button" onClick={onOpenPage}>{t('openPage')} <ArrowUpRight size={14} /></button>
      : <Link href={individualHref(workspaceId, graphUri, classUri, instance.uri)}>{t('openFullPage')} <ArrowUpRight size={14} /></Link>}</footer>}
  </section>;
}
