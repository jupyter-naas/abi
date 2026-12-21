import { IntlScope } from '@/i18n/scope';

/** Organization settings: the `settings` namespace for its pages (#2138). */
export default function OrganizationsLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return <IntlScope namespaces={['settings']}>{children}</IntlScope>;
}
