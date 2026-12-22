import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';

/** Verticals: the registry, the page and its agent panel. */
export default function Layout({ children }: { children: ReactNode }) {
  return <IntlScope namespaces={['verticals']}>{children}</IntlScope>;
}
