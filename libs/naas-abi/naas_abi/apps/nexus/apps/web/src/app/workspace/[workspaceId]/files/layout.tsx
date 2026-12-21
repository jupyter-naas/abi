import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';

/** Files: its explorer, menus, dialogs and previews read the `files` namespace. */
export default function Layout({ children }: { children: ReactNode }) {
  return <IntlScope namespaces={['files']}>{children}</IntlScope>;
}
