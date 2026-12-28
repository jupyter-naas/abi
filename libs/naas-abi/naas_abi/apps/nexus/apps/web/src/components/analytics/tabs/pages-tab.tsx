'use client';

import { useTranslations } from 'next-intl';
import { ltrText } from '@/i18n/bidi';
import { BarList } from '../bar-list';
import { Card } from '../card';
import { EmptyBlock, ErrorBlock, LoadingBlock } from '../states';
import { useAnalytics } from '../use-analytics';
import type { AnalyticsTabProps } from '../tabs';
import type { PagesResponse } from '../types';

export function PagesTab({ scope, filters }: AnalyticsTabProps) {
  const t = useTranslations('analytics.pages');
  const tc = useTranslations('analytics.common');
  const tCommon = useTranslations('common');
  const { data, loading, error } = useAnalytics<PagesResponse>(scope, '/pages', filters);
  if (loading && !data) return <LoadingBlock />;
  if (error) return <ErrorBlock message={error} />;
  const pages = data?.pages ?? [];
  return (
    <Card title={t('title')} subtitle={t('subtitle')}>
      {pages.length === 0 ? (
        <EmptyBlock>{t('empty')}</EmptyBlock>
      ) : (
        <BarList
          items={pages.map((p) => ({
            key: p.page_path,
            label: p.page_title,
            sublabel: t('sublabel', { path: ltrText(p.page_path), count: p.unique_users }),
            value: p.views,
          }))}
          valueLabel={(v) => tCommon('viewCount', { count: v })}
        />
      )}
    </Card>
  );
}
