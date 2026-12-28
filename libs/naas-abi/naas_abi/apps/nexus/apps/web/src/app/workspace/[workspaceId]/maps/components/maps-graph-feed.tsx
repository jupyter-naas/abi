"use client";
import {useParams} from 'next/navigation';
import {useTranslations} from 'next-intl';
import {msg, UserError} from '@/i18n/message';
import {getApiUrl} from '@/lib/config';
import { getAuthHeader, hasSession } from '@/stores/auth';
import {fetchMapsFeedPins} from '../lib/maps-feed';
import type {GraphMapDataset} from '../lib/use-graph-map-layers';
import {MapsFeedCanvas} from './maps-feed-canvas';

export function MapsGraphFeed({dataset}: {dataset:GraphMapDataset}) {
  const t = useTranslations('maps.feeds.graph');
  const {workspaceId} = useParams<{workspaceId:string}>();
  const fetchPins = async (signal:AbortSignal) => {
    if (!hasSession()) throw new UserError(msg('maps.errors.notAuthenticated'));
    const url = `${getApiUrl()}/api/maps/layers/${encodeURIComponent(dataset.id)}?workspace_id=${encodeURIComponent(workspaceId)}`;
    return fetchMapsFeedPins(url, signal, getAuthHeader());
  };
  return <MapsFeedCanvas key={`${workspaceId}:${dataset.id}:${dataset.graphUri}`} title={dataset.title} loadingLabel={t('loading')} readyMeta={n => t('ready', {count: n})} emptyBody={t('emptyBody')} fetchPins={fetchPins} inspectable workspaceId={workspaceId} />;
}
