'use client';
import dynamic from 'next/dynamic';
import { useMemo } from 'react';
import { useTranslations } from 'next-intl';
import { Focus, Minus, Plus, RotateCcw } from 'lucide-react';
import { SystemFrame } from '../system-frame';
import { architecture } from './architecture-model';
import { useInfrastructure } from './infrastructure-store';
import { InfrastructureMenu } from './infrastructure-menu';
import { InfrastructureSection } from './infrastructure-section';
import './infrastructure.css';
function SceneLoading() {
  const t = useTranslations('settings.platform.system.infrastructure');
  return <div className="infrastructure-scene-error">{t('loading')}</div>;
}
const ArchitectureScene = dynamic(() => import('./architecture-scene'), { ssr: false, loading: () => <SceneLoading /> });
const ArchitectureGraph = dynamic(() => import('./architecture-graph'), { ssr: false });

/** The System page open: Layers (the 3D planes) or Diagrams (the 2D graph). */
export type InfrastructureView = 'layers' | 'diagrams';

export default function Infrastructure({ view }: { view: InfrastructureView }) {
  const t = useTranslations('settings.platform.system.infrastructure');
  const { layerId, componentId, expanded, dependencies, command, select, reset, move } = useInfrastructure();
  const menu = useMemo(() => <InfrastructureMenu view={view} />, [view]);
  const layer = architecture.layers.find(l => l.id === layerId);
  const diagrams = view === 'diagrams';
  return <SystemFrame
    title={diagrams ? t('diagramsTitle') : t('layersTitle')}
    subtitle={diagrams ? t('diagramsSubtitle') : t('layersSubtitle')}
    actions={menu}
    flush
  ><section className="infrastructure-page" aria-label={t('page')}>
    <div className="infrastructure-mobile-nav"><details><summary>{t('mobileNav')}</summary><InfrastructureSection /></details></div>
    <div className="infrastructure-body">
      <div className="infrastructure-viewport">
        <div className="infrastructure-view-heading"><button onClick={reset}>ABI</button><span>/</span><span>{layer?.label ?? t('entireSystem')}</span>{layer && <button className="infrastructure-exit" onClick={reset}>{t('exitFocus')}</button>}</div>
        <div className="infrastructure-canvas-area">{diagrams ? <ArchitectureGraph /> : <ArchitectureScene layer={layerId} component={componentId} expanded={expanded} dependencies={dependencies} command={command} onSelect={select} />}</div>
        <div className="infrastructure-view-tools"><button onClick={() => move()} title={t('fitView')} aria-label={t('fitView')}><Focus size={16} /></button><button onClick={() => move('in')} title={t('zoomIn')} aria-label={t('zoomIn')}><Plus size={16} /></button><button onClick={() => move('out')} title={t('zoomOut')} aria-label={t('zoomOut')}><Minus size={16} /></button><button onClick={reset} title={t('resetView')} aria-label={t('resetView')}><RotateCcw size={16} /></button></div>
        <footer className="infrastructure-view-footer"><span>{diagrams ? t('diagramsHelp') : t('layersHelp')}</span><span>{t('snapshot', { count: architecture.components.length, dependencies: dependencies || diagrams ? 'true' : 'false' })}</span></footer>
      </div>
      <aside className="infrastructure-aside" aria-label={t('aside')}><InfrastructureSection /></aside>
    </div>
  </section></SystemFrame>;
}
