import { IntlScope } from '@/i18n/scope';
import { WorkspaceSettingsLayoutRoot } from './workspace-settings-layout';

/**
 * Workspace settings: the namespaces of its pages (`settings`, and the access, people and
 * invitation pages they show), then the client shell (#2138).
 */
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <IntlScope namespaces={['settings', 'access', 'people', 'invitations', 'home']}>
      <WorkspaceSettingsLayoutRoot>{children}</WorkspaceSettingsLayoutRoot>
    </IntlScope>
  );
}
