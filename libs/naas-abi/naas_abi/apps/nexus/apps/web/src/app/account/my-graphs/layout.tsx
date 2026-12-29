import { IntlScope } from '@/i18n/scope';

/** My graphs: Explore's namespaces, and those of the activity feed it shares with Usage. */
export default function Layout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={['graph', 'ontology', 'analytics', 'activity']}>{children}</IntlScope>;
}
