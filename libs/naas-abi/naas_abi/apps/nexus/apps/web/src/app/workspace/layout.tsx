import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';
import { WorkspaceShellLayout } from './workspace-shell-layout';

/**
 * The workspace shell renders, on every workspace page, components of the features: the Abi
 * pane (`chat`), the sidebar sections of Search, Files, Tasks, Apps and the office apps, the
 * office create overlay and the archive-jobs toasts, the image picker of the term and instance
 * pages. Their namespaces come here, above `[workspaceId]` (a feature's own layout does not
 * reach the shell), so those features' pages need no layout of their own.
 */
const SHELL_FEATURE_NAMESPACES = ['chat', 'search', 'files', 'documents', 'sheets', 'slides', 'tasks', 'apps'] as const;

export default function Layout({ children }: { children: ReactNode }) {
  return (
    <IntlScope namespaces={SHELL_FEATURE_NAMESPACES}>
      <WorkspaceShellLayout>{children}</WorkspaceShellLayout>
    </IntlScope>
  );
}
