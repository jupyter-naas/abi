import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';

/**
 * Search: its own namespace comes with the shell (the sidebar's search section reads it); a
 * topic's ontology tab renders the shell's term entry, whose views read `graph` and `ontology`.
 */
export default function Layout({ children }: { children: ReactNode }) {
  return <IntlScope namespaces={['graph', 'ontology']}>{children}</IntlScope>;
}
