'use client';
import { useMemo, type CSSProperties } from 'react';
import { ArrowDownLeft, ArrowUpRight, Layers } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { SearchBox } from '@/components/ui/search-box';
import { Tabs } from '@/components/ui/tabs';
import { architecture } from './architecture-model';
import { useInfrastructure } from './infrastructure-store';
import './infrastructure.css';
export function InfrastructureSection() {
  const t = useTranslations('settings.platform.system.infrastructure');
  const tc = useTranslations('common');
  const format = useFormatter();
  const number = (n: number) => format.number(n);
  const { layerId, componentId, search, tab, select, reset, setSearch, setTab, setComponentId } = useInfrastructure();
  const layer = architecture.layers.find(l => l.id === layerId);
  const component = architecture.components.find(c => c.id === componentId);
  const componentMap = useMemo(() => new Map(architecture.components.map(c => [c.id, c])), []);
  const filtered = architecture.components.filter(c => (!layerId || c.layer === layerId) && `${c.label} ${c.id}`.toLowerCase().includes(search.toLowerCase()));
  const selectedComponents = component ? [component] : architecture.components.filter(c => !layerId || c.layer === layerId);
  const sum = (key: 'files' | 'lines' | 'classes' | 'functions' | 'tests') => selectedComponents.reduce((n, c) => n + c[key], 0);
  const outbound = architecture.edges.filter(e => e.source === componentId);
  const inbound = architecture.edges.filter(e => e.target === componentId);
  return <div className="infrastructure-sidebar">
    <Tabs label={t('sidebar')} className="mb-3" value={tab} onChange={setTab} items={[{ id: 'layers', label: t('tabArchitecture') }, { id: 'inspector', label: tc('inspector') }]} />
    {tab === 'layers' ? <>
      <button className={`infrastructure-tree-row ${!layerId ? 'is-active' : ''}`} onClick={reset}><Layers size={14} /><span>{t('entireSystem')}</span><small>{architecture.components.length}</small></button>
      {architecture.layers.map((item) => <button key={item.id} className={`infrastructure-tree-row ${layerId === item.id ? 'is-active' : ''}`} aria-pressed={layerId === item.id} onClick={() => select(item.id)}><span className="infrastructure-layer-dot" style={{ '--layer-color': item.color } as CSSProperties} /><span>{item.label}</span><small>{architecture.components.filter(c => c.layer === item.id).length}</small></button>)}
      <SearchBox size="sm" className="mx-1 mb-1.5 mt-4" label={t('searchComponents')} placeholder={t('findComponent')} value={search} onChange={setSearch} />
      <div className="infrastructure-component-list">{filtered.map(c => <button key={c.id} onClick={() => select(c.layer, c.id)}><span><strong>{c.label}</strong><small>{t('files', { count: c.files })}</small></span><ArrowUpRight size={13} /></button>)}{!filtered.length && <p>{t('noMatching')}</p>}</div>
    </> : <div className="infrastructure-inspector">        <div className="infrastructure-inspector-title" aria-live="polite"><div className="infrastructure-eyebrow">{component ? t('eyebrowComponent') : layer ? t('eyebrowLayer') : t('eyebrowSystem')}</div><h2>{component?.label ?? layer?.label ?? t('systemTitle')}</h2><p dir="auto" className="infrastructure-own-direction">{component ? component.id : layer?.description ?? t('systemDescription')}</p></div>
        <div className="infrastructure-metrics">{([['files', sum('files')], ['lines', sum('lines')], ['classes', sum('classes')], ['functions', sum('functions')], ['tests', sum('tests')], ['components', selectedComponents.length]] as const).map(([id, value]) => <div key={id}><span>{t(`metrics.${id}`)}</span><strong>{number(value)}</strong></div>)}</div>
        <p className="infrastructure-metric-note">{t('metricNote')}</p>
        {component ? <>
          <button className="infrastructure-back" onClick={() => setComponentId(null)}>{t('backToLayer')}</button>
          <div className="infrastructure-dependencies"><h3><ArrowUpRight size={14} /> {t('dependsOn')} <span>{outbound.length}</span></h3>{outbound.length ? outbound.map(edge => <button key={edge.target} onClick={() => select(componentMap.get(edge.target)!.layer, edge.target)}><span>{componentMap.get(edge.target)!.label}<small>{Object.entries(edge.relations).map(([relation, count]) => `${relation.replaceAll('_', ' ')}: ${count}`).join(' · ')}</small></span><ArrowUpRight size={14} /></button>) : <p>{t('noOutbound')}</p>}
          <h3><ArrowDownLeft size={14} /> {t('usedBy')} <span>{inbound.length}</span></h3>{inbound.length ? inbound.map(edge => <button key={edge.source} onClick={() => select(componentMap.get(edge.source)!.layer, edge.source)}><span>{componentMap.get(edge.source)!.label}<small>{t('relationships', { count: edge.count })}</small></span><ArrowUpRight size={14} /></button>) : <p>{t('noInbound')}</p>}</div>
          <details className="infrastructure-files"><summary>{t('sourceFiles', { count: component.sourcePaths.length })}</summary>{component.sourcePaths.map(path => <code key={path}>{path}</code>)}</details>
        </> : <>
          <SearchBox size="sm" className="mx-1 mb-1.5 mt-4" label={t('searchComponents')} placeholder={t('findComponent')} value={search} onChange={setSearch} />
          <div className="infrastructure-component-list">{filtered.map(c => <button key={c.id} onClick={() => select(c.layer, c.id)}><span><strong>{c.label}</strong><small>{t('filesFunctions', { files: c.files, functions: c.functions })}</small></span><ArrowUpRight size={14} /></button>)}{!filtered.length && <p>{t('noMatch', { search })}</p>}</div>
        </>}</div>}
    <details className="infrastructure-about"><summary>{t('about')}</summary><p>{architecture.extractor} · {architecture.revision}</p><p dir="auto" className="infrastructure-own-direction">{architecture.scope}</p><p>{t('aboutEdges', { count: architecture.edges.length })}</p></details>
  </div>;
}
