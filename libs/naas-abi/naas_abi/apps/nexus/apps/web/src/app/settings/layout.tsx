import { IntlScope } from '@/i18n/scope';
import { PlatformSettingsLayout } from './platform-settings-layout';

/**
 * Platform settings: `settings` (its pages, System included in `settings.platform`, and the
 * workspace and organization pages it reuses), `activity`, `analytics` and `requests`
 * (Observability), and the `access`, `people` and `invitations` of its Access and Users pages;
 * then the client shell.
 */
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <IntlScope namespaces={['settings', 'access', 'people', 'invitations', 'activity', 'analytics', 'requests']}>
      <PlatformSettingsLayout>{children}</PlatformSettingsLayout>
    </IntlScope>
  );
}
