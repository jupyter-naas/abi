import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';

/**
 * Documents, Sheets and Slides share the office components (`documents.office`) and open each
 * other's projects: the three namespaces.
 */
export default function Layout({ children }: { children: ReactNode }) {
  return <IntlScope namespaces={['documents', 'sheets', 'slides']}>{children}</IntlScope>;
}
