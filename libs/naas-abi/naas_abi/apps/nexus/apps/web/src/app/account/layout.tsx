import { IntlScope } from '@/i18n/scope';
import { AccountLayout } from './account-layout';

/** Account settings: the `account` namespace for its pages, then the client shell. */
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <IntlScope namespaces={['account']}>
      <AccountLayout>{children}</AccountLayout>
    </IntlScope>
  );
}
