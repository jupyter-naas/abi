import { IntlScope } from '@/i18n/scope';

/** Knowledge graph: the workspace feature's own page and its labels (#2138). */
export default function Layout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={['graph', 'ontology']}>{children}</IntlScope>;
}
