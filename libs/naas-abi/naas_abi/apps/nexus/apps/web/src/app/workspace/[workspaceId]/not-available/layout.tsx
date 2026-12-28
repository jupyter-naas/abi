import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';

/** The page a feature the person may not use lands on (`help.notAvailable`). */
export default function Layout({ children }: { children: ReactNode }) {
  return <IntlScope namespaces={['help']}>{children}</IntlScope>;
}
