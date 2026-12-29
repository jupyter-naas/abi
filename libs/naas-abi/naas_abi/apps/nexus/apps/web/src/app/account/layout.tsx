import { IntlScope } from '@/i18n/scope';
import { AccountLayout } from './account-layout';

/**
 * Account settings: the `account` and `connections` namespaces for its pages; `access` and `settings` for the settings
 * shell they share with the other levels (header, the levels' nav names every level's pages), then
 * the client shell.
 */
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <IntlScope namespaces={['account', 'connections', 'access', 'settings']}>
      <AccountLayout>{children}</AccountLayout>
    </IntlScope>
  );
}
