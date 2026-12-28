import { IntlScope } from '@/i18n/scope';

/**
 * Organization settings: the `settings` namespace for its pages, and the access, people and
 * invitation pages they show (#2138).
 */
export default function OrganizationsLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return <IntlScope namespaces={['settings', 'access', 'people', 'invitations']}>{children}</IntlScope>;
}
