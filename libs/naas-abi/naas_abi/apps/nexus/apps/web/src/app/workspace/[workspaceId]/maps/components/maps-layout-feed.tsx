'use client';

import { useParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { msg, UserError } from '@/i18n/message';
import { getAuthHeader, hasSession } from '@/stores/auth';
import type { LayoutEntry } from '../lib/layouts';
import { layoutsApi } from '../lib/layouts-api';
import { fetchMapsFeedPins } from '../lib/maps-feed';
import { MapsFeedCanvas } from './maps-feed-canvas';

/** Canvas for a workspace layout (Settings → Maps): its SPARQL query's pins. */
export function MapsLayoutFeed({ layout }: { layout: LayoutEntry }) {
  const t = useTranslations('maps.feeds.layout');
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const fetchPins = async (signal: AbortSignal) => {
    if (!hasSession()) throw new UserError(msg('maps.errors.notAuthenticated'));
    return fetchMapsFeedPins(layoutsApi.feedUrl(workspaceId, layout.id), signal, getAuthHeader());
  };
  return (
    <MapsFeedCanvas
      key={`${workspaceId}:${layout.id}`}
      title={layout.title}
      loadingLabel={t('loading')}
      readyMeta={(n) => t('ready', { count: n })}
      emptyBody={t('emptyBody')}
      fetchPins={fetchPins}
      inspectable
      workspaceId={workspaceId}
    />
  );
}
