import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';

/** Datasets: the `datasets` namespace. */
export default function Layout({ children }: { children: ReactNode }) {
  return <IntlScope namespaces={['datasets', 'connections']}>{children}</IntlScope>;
}
