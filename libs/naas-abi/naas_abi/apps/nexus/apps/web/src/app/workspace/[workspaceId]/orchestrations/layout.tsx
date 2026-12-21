import { IntlScope } from '@/i18n/scope';

/**
 * Orchestrations: the page is Platform settings' Orchestrations (`JobsTab`), whose words are
 * `settings.platform.system` (#2138).
 */
export default function Layout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={['settings']}>{children}</IntlScope>;
}
