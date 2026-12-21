import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';

/** Maps: the `maps` namespace. */
export default function Layout({ children }: { children: ReactNode }) {
  return <IntlScope namespaces={['maps']}>{children}</IntlScope>;
}
