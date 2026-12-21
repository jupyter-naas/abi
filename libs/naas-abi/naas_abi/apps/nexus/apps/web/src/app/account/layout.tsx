import { IntlScope } from '@/i18n/scope';
import { AccountLayout } from './account-layout';

/**
 * Account settings: the `account` namespace for its pages, `access` for the settings shell they
 * share with the other levels (header, levels), then the client shell.
 */
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <IntlScope namespaces={['account', 'access']}>
      <AccountLayout>{children}</AccountLayout>
    </IntlScope>
  );
}
