import { IntlScope } from '@/i18n/scope';
import { WorkspaceShellLayout } from './workspace-root-layout';

/**
 * The workspace shell: `access` for what every workspace page may show of it (the roles in the
 * account menu, the tables' pager and actions, the access picker), then the client shell (#2138).
 */
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <IntlScope namespaces={['access']}>
      <WorkspaceShellLayout>{children}</WorkspaceShellLayout>
    </IntlScope>
  );
}
