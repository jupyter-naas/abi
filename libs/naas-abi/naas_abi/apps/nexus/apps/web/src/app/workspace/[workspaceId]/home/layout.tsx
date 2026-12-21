import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';

/** Home: the desk, its menus, its widgets and the wallpaper editor. */
export default function Layout({ children }: { children: ReactNode }) {
  return <IntlScope namespaces={['home']}>{children}</IntlScope>;
}
