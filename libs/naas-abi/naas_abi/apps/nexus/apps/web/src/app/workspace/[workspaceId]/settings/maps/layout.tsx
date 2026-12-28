import type { ReactNode } from 'react';
import { IntlScope } from '@/i18n/scope';

/** Workspace settings › Maps shows the Maps feature's own forms (layers, basemaps, access): the `maps` namespace. */
export default function Layout({ children }: { children: ReactNode }) {
  return <IntlScope namespaces={['maps']}>{children}</IntlScope>;
}
