'use client';

import Link from 'next/link';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { moduleRowHref } from '@/app/workspace/[workspaceId]/settings/modules/modules-model';
import { usePolicyHref } from '@/components/settings/use-policy-href';

/**
 * A module named on a page under Features (Agents, Apps, Workflows): a link to its row in Access ›
 * Modules, where the workspace offers it whole or item by item. A click on it does not open the
 * row it sits in.
 */
export function ModuleLink({ workspaceId, module, className }: { workspaceId: string; module: string; className?: string }) {
  // Modules opens on the policy of the page the link sits on.
  const t = useTranslations('settings.workspace.shared.moduleLink');
  const policyHref = usePolicyHref();
  if (!module) return null;
  return (
    <Link
      href={policyHref(moduleRowHref(workspaceId, module))}
      data-module-link=""
      title={t('title', { module })}
      className={cn('hover:text-primary hover:underline', className)}
      onClick={(event) => event.stopPropagation()}
    >
      {module}
    </Link>
  );
}
