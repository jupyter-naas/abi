'use client';

/**
 * The namespace card's module badge (#1688): a neutral badge with the readable name of the
 * module that publishes the namespace. A click doesn't open the namespace: it goes to the
 * module's jobs in Orchestrations (`?view=jobs&module=`). `useModuleBadges` adds it to the
 * dashboard's other namespace badges (freshness, `useFreshnessBadges`).
 */
import { useCallback, type KeyboardEvent, type MouseEvent, type ReactNode } from 'react';
import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { badgeVariants } from '@/components/ui/badge';
import { cn } from '@/lib/utils';
import { orchestrationsModuleHref, readableModule, type NamespaceLineage } from './dataset-lineage-model';
import type { DatasetInfo, DatasetsScope } from './datasets-types';
import './dataset-lineage.css';

export function ModuleBadge({ moduleId, href, onNavigate }: { moduleId: string; href: string; onNavigate?: (href: string) => void }) {
  const t = useTranslations('datasets.lineage');
  const { label, full } = readableModule(moduleId);
  return (
    <a
      className={cn(badgeVariants({ variant: 'neutral' }), 'dataset-module-badge')}
      href={href}
      data-module-badge={moduleId}
      title={t('moduleBadgeHint', { module: full ?? moduleId })}
      // Inside the card (a button): the badge goes to Orchestrations, not to the namespace.
      onClick={(event: MouseEvent<HTMLAnchorElement>) => {
        event.stopPropagation();
        if (!onNavigate || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
        event.preventDefault();
        onNavigate(href);
      }}
      onKeyDown={(event: KeyboardEvent<HTMLAnchorElement>) => event.stopPropagation()}
    >
      {label}
    </a>
  );
}

type NamespaceBadges = (namespace: string, tables: DatasetInfo[]) => ReactNode;

/** `base` (the freshness badges) with each namespace's module badge after it; no module, no badge. */
export function useModuleBadges(
  base: NamespaceBadges | undefined,
  lineageFor: (namespace: string) => NamespaceLineage,
  { scope, workspaceId = null }: { scope: DatasetsScope; workspaceId?: string | null },
): NamespaceBadges {
  const router = useRouter();
  const navigate = useCallback((href: string) => router.push(href), [router]);
  return useCallback(
    (namespace: string, tables: DatasetInfo[]) => {
      const before = base?.(namespace, tables) ?? null;
      const moduleId = lineageFor(namespace).moduleId;
      if (!moduleId) return before;
      return (
        <>
          {before}
          <ModuleBadge moduleId={moduleId} href={orchestrationsModuleHref(scope, workspaceId, moduleId)} onNavigate={navigate} />
        </>
      );
    },
    [base, lineageFor, scope, workspaceId, navigate],
  );
}
