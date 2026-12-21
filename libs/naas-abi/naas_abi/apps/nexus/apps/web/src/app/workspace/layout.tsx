import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';
import { WorkspaceShellLayout } from './workspace-shell-layout';

/**
 * The workspace shell: it renders the Abi pane (the chat) on every workspace page, so the
 * namespaces of what the shell shows come here, above `[workspaceId]`: `chat` for the pane, `search`
 * for the search section's scopes.
 */
export default function Layout({ children }: { children: ReactNode }) {
  return (
    <IntlScope namespaces={['chat', 'search']}>
      <WorkspaceShellLayout>{children}</WorkspaceShellLayout>
    </IntlScope>
  );
}
