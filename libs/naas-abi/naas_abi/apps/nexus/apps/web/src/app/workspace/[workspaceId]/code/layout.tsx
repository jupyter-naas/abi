import { IntlScope } from '@/i18n/scope';
import { CodeLayout } from './code-layout';

/** Code: the `code` namespace for its pages, then the client shell. */
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <IntlScope namespaces={['code']}>
      <CodeLayout>{children}</CodeLayout>
    </IntlScope>
  );
}
