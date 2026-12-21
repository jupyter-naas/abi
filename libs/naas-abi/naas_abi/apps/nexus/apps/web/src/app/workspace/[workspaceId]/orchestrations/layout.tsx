import { IntlScope } from '@/i18n/scope';

/**
 * Orchestrations: the page is Platform settings' Orchestrations (`JobsTab`), whose words are
 * `settings.platform.system` (#2138); its loading text and description are `orchestrations`.
 */
export default function Layout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={['settings', 'orchestrations']}>{children}</IntlScope>;
}
