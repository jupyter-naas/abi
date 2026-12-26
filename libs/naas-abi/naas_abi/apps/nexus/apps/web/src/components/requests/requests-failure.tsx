'use client';

/**
 * A read of the request log that failed (#2312). When the log took too long to read (504), the
 * page says so and offers the next shorter frame; any other failure gives the API's reason.
 */
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import type { Failure } from '@/app/settings/system/data/data-api';
import type { FrameWindow } from '@/components/activity/activity-model';
import { shorterWindow } from './requests-model';

export function RequestsFailure({
  failure,
  window,
  onFrame,
}: {
  failure: Failure;
  window: FrameWindow;
  onFrame: (patch: { window?: FrameWindow; offset?: number }) => void;
}) {
  const t = useTranslations('requests');
  if (failure.status !== 504) return <Notice tone="error">{t('failed', { reason: failure.reason })}</Notice>;
  const shorter = shorterWindow(window);
  return (
    <Notice
      tone="warning"
      action={
        shorter ? (
          <Button size="sm" variant="secondary" data-action="shorter-frame" onClick={() => onFrame({ window: shorter, offset: 0 })}>
            {t('shorterFrame', { hours: Number(shorter) })}
          </Button>
        ) : undefined
      }
    >
      {t('tooSlow')}
    </Notice>
  );
}
