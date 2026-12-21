import { IntlScope } from '@/i18n/scope';

/** Analytics: the `analytics` namespace of its section, and `activity` for the timeline it shares (#2138). */
export default function Layout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={['analytics', 'activity']}>{children}</IntlScope>;
}
