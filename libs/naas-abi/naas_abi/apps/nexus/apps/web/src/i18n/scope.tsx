import type { ReactNode } from 'react';
import { getMessages } from 'next-intl/server';
import { IntlScopeProvider } from './client-provider';
import { pickMessages, type CatalogMessages, type Namespace } from './messages';

/**
 * A feature's namespaces, for the client components under it: a server layout wraps its children.
 * The browser receives only these, added to the root's (`common`, `ui`, `shell`).
 *
 *   // app/account/layout.tsx (a server component)
 *   export default function Layout({ children }) {
 *     return <IntlScope namespaces={['account']}><AccountLayout>{children}</AccountLayout></IntlScope>;
 *   }
 */
export async function IntlScope({ namespaces, children }: { namespaces: readonly Namespace[]; children: ReactNode }) {
  const messages = (await getMessages()) as CatalogMessages;
  return <IntlScopeProvider messages={pickMessages(messages, namespaces)}>{children}</IntlScopeProvider>;
}
