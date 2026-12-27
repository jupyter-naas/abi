import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';

/** Graph and Ontology show each other's views (BFO charts, term pages, instance tables): both namespaces. */
export default function Layout({ children }: { children: ReactNode }) {
  return <IntlScope namespaces={['graph', 'ontology']}>{children}</IntlScope>;
}
