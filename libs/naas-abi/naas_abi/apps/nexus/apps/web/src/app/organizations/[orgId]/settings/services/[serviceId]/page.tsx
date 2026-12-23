'use client';

import { useMemo } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { ArrowLeft, ExternalLink } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useSuperadminAccess } from '@/hooks/use-superadmin-access';
import { DOCKER_SERVICES, buildServiceUrl, resolveServiceHost } from '@/lib/docker-services';
import { buttonVariants } from '@/components/ui/button';
import { useText } from '@/i18n/message';
import { orgSettingsSectionPath } from '../../lib/nav';
import { ServicesForbidden } from '../services-forbidden';

export default function ServiceDetailPage() {
  const params = useParams();
  const t = useTranslations('settings.organization.services');
  const tc = useTranslations('common');
  const text = useText();
  const serviceId = typeof params?.serviceId === 'string' ? params.serviceId : '';
  const servicesPath = orgSettingsSectionPath(params?.orgId as string, 'services');
  const service = useMemo(() => DOCKER_SERVICES.find((s) => s.id === serviceId), [serviceId]);

  const authState = useSuperadminAccess();

  if (authState === 'checking') {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {t('checkingAccess')}
      </div>
    );
  }

  if (authState === 'denied') return <ServicesForbidden />;

  if (!service) {
    return (
      <div className="space-y-3 p-6">
        <Link href={servicesPath} className={buttonVariants({ variant: 'secondary' })}>
          <ArrowLeft size={16} /> {t('allServices')}
        </Link>
        <p className="text-sm text-muted-foreground">{t('notFound')}</p>
      </div>
    );
  }

  const url = buildServiceUrl(service, resolveServiceHost());
  const embeddable = service.embeddable !== false;

  return (
    <div className="flex h-full flex-col">
      <header className="flex flex-shrink-0 items-center justify-between gap-4 border-b border-border px-6 py-4">
        <div className="flex min-w-0 items-center gap-3">
          <Link href={servicesPath} className={buttonVariants({ variant: 'secondary' })}>
            <ArrowLeft size={16} /> {t('allServices')}
          </Link>
          <div className="min-w-0">
            <h2 className="text-lg font-semibold">{service.label}</h2>
            <p className="truncate text-xs text-muted-foreground">
              {text(service.description)}
              {embeddable ? t('embeddedFrom', { url }) : ''}
            </p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <a
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            className={buttonVariants({ variant: 'secondary' })}
          >
            <ExternalLink size={14} />
            {tc('openInNewTab')}
          </a>
        </div>
      </header>

      <div className="flex-1 overflow-hidden">
        {!embeddable ? (
          <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center">
            <p className="max-w-md text-sm text-muted-foreground">
              {t.rich('notEmbeddable', {
                name: service.label,
                strong: (chunks) => <span className="font-medium text-foreground">{chunks}</span>,
                code: (chunks) => <code dir="ltr" className=" bg-muted px-1 py-0.5">{chunks}</code>,
              })}
            </p>
          </div>
        ) : (
          <iframe
            key={service.id}
            src={url}
            title={service.label}
            className="h-full w-full border-0"
            sandbox="allow-same-origin allow-scripts allow-forms allow-popups allow-downloads"
          />
        )}
      </div>
    </div>
  );
}
