import { IntlScope } from '@/i18n/scope';

/** Modules: the `activity` namespace of the event types each action emits (#2138). */
export default function Layout({ children }: { children: React.ReactNode }) {
  return <IntlScope namespaces={['activity']}>{children}</IntlScope>;
}
