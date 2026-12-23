import { useTranslations } from 'next-intl';

/** Shown on Settings > Services pages to users who are not platform admins. */
export function ServicesForbidden() {
  const t = useTranslations('settings.organization.services.forbidden');
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 p-8 text-center">
      <h2 className="text-lg font-semibold">{t('title')}</h2>
      <p className="max-w-md text-sm text-muted-foreground">
        {t.rich('body', {
          code: (chunks) => <code dir="ltr" className="mx-1 bg-muted px-1 py-0.5">{chunks}</code>,
        })}
      </p>
    </div>
  );
}
