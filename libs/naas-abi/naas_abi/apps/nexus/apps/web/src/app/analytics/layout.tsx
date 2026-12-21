import { IntlScope } from '@/i18n/scope';

/** The removed Analytics app's address: the `analytics` namespace of its redirect (#2138). */
export default function Layout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={['analytics']}>{children}</IntlScope>;
}
