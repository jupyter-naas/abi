import type { Metadata } from 'next';
import { getTranslations } from 'next-intl/server';
import { IntlScope } from '@/i18n/scope';

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations('auth.orgLogin.metadata');
  return { title: t('title'), description: t('description') };
}

export default function OrgLoginLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <IntlScope namespaces={['auth']}>
      <div className="min-h-screen ltr:bg-gradient-to-br rtl:bg-gradient-to-bl from-background via-background to-muted">
        {children}
      </div>
    </IntlScope>
  );
}
