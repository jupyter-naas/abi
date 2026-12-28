import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';

/** Vectors: the `vectors` namespace. */
export default function Layout({ children }: { children: ReactNode }) {
  return <IntlScope namespaces={['vectors']}>{children}</IntlScope>;
}
