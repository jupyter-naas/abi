import { IntlScope } from '@/i18n/scope';

/** Usage: the `analytics` and `activity` namespaces of the cards and charts it shares with Analytics (#2138). */
export default function Layout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={['analytics', 'activity']}>{children}</IntlScope>;
}
