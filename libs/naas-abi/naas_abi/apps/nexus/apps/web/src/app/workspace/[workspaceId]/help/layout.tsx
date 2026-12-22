import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';

/** Help. */
export default function Layout({ children }: { children: ReactNode }) {
  return <IntlScope namespaces={['help']}>{children}</IntlScope>;
}
