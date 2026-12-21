import { IntlScope } from '@/i18n/scope';

/** Data: `graph` and `ontology` for the Knowledge graph page, which shows the graph explorer (#2138). */
export default function Layout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={['graph', 'ontology']}>{children}</IntlScope>;
}
