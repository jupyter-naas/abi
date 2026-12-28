'use client';
import { GraphStar } from 'lucide-react';
import { usePathname, useParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { graphMode } from '@/lib/graph-explorer';
import { CollapsibleSection } from './collapsible-section';
import { GraphExplorerSidebar } from '@/components/graph/explorer/explorer-sidebar';
import { GraphComposerSidebar } from '@/components/graph/explorer/composer-sidebar';

export function KnowledgeGraphSection({collapsed, detailOnly}: {collapsed: boolean; detailOnly?: boolean}) {
  const t = useTranslations('shell.sidebar.graph');
  const {workspaceId} = useParams<{workspaceId: string}>();
  const composer = graphMode(usePathname()) === 'composer';
  return <CollapsibleSection id="graph" icon={<GraphStar size={18}/>} label={t('title')}
    description={t('description')} href={`/workspace/${workspaceId}/graph`}
    collapsed={collapsed} detailOnly={detailOnly}>
    {composer ? <GraphComposerSidebar key={workspaceId} workspaceId={workspaceId}/> : <GraphExplorerSidebar key={workspaceId} workspaceId={workspaceId}/>}
  </CollapsibleSection>;
}
