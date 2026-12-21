import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';

export default function Layout({ children }: { children: ReactNode }) {
  return <IntlScope namespaces={['marketplace']}>{children}</IntlScope>;
}
