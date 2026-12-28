'use client';

import { Store, Bot, AppWindow, FileText, Network, Workflow, GitBranch } from 'lucide-react';
import { cn } from '@/lib/utils';
import { useWorkspaceStore } from '@/stores/workspace';
import { CollapsibleSection } from './collapsible-section';
import { getWorkspacePath } from './utils';
import Link from 'next/link';
import { usePathname, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';

const TYPE_LINKS = [
  { type: 'all', icon: <Store size={14} /> },
  { type: 'agents', icon: <Bot size={14} /> },
  { type: 'applications', icon: <AppWindow size={14} /> },
  { type: 'tools', icon: <FileText size={14} /> },
  { type: 'ontologies', icon: <Network size={14} /> },
  { type: 'workflows', icon: <Workflow size={14} /> },
  { type: 'pipelines', icon: <GitBranch size={14} /> },
] as const;

export function MarketplaceSection({ collapsed, detailOnly }: { collapsed: boolean; detailOnly?: boolean }) {
  const t = useTranslations('shell.sidebar.marketplace');
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const pathname = usePathname();
  const searchParams = useSearchParams();

  const basePath = getWorkspacePath(currentWorkspaceId, '/marketplace');
  const isOnAppsPage = pathname?.includes('/marketplace');
  const activeType = isOnAppsPage ? (searchParams?.get('type') ?? 'all') : null;

  return (
    <CollapsibleSection
      id="marketplace"
      icon={<Store size={18} />}
      label={t('label')}
      description={t('description')}
      href={basePath}
      collapsed={collapsed}
      detailOnly={detailOnly}
    >
      {TYPE_LINKS.map(({ type, icon }) => (
        <Link
          key={type}
          href={type === 'all' ? basePath : `${basePath}?type=${type}`}
          className={cn(
            'flex w-full items-center gap-1 rounded-md px-2 py-1.5 marketplace-sidebar-list-row transition-colors',
            activeType === type
              ? 'bg-muted text-foreground font-medium'
              : 'text-muted-foreground hover:bg-muted hover:text-foreground',
          )}
        >
          {icon}
          <span>{t(`types.${type}`)}</span>
        </Link>
      ))}
    </CollapsibleSection>
  );
}
