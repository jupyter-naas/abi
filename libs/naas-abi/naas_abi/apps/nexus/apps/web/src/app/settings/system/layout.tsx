import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';

/** System › Data opens the Datasets and Vectors pages over the platform's stores: their namespaces. */
export default function Layout({ children }: { children: ReactNode }) {
  return <IntlScope namespaces={['datasets', 'vectors']}>{children}</IntlScope>;
}
