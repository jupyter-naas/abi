'use client';

/**
 * The BFO 7-bucket graph as Activity draws it, in Events' Graph view and in the inspector's:
 * the canvas, loaded when first drawn (it has its own physics), and its parameters, kept for
 * the session (`event-graph-params`).
 */
import { useCallback, useState } from 'react';
import dynamic from 'next/dynamic';
import { useTranslations } from 'next-intl';
import { Loading } from '@/components/ui/spinner';
import {
  DEFAULT_VIEW,
  defaultGraphParams,
  readStoredParams,
  writeStoredParams,
  type GraphParams,
  type GraphView,
} from '@/app/settings/system/events/event-graph-params';

/** While the canvas loads. */
function DrawingGraph() {
  const t = useTranslations('activity.graph');
  return <Loading label={t('drawing')} />;
}

export const EventGraphCanvas = dynamic(
  () => import('@/app/settings/system/events/event-graph-canvas').then((m) => m.EventGraphCanvas),
  { ssr: false, loading: () => <DrawingGraph /> },
);

/** The graph's parameters and what its toolbar changes them with. */
export function useGraphParams() {
  const [params, setParams] = useState<GraphParams>(() =>
    typeof window === 'undefined' ? defaultGraphParams(DEFAULT_VIEW) : readStoredParams(),
  );
  const update = useCallback((next: GraphParams) => {
    setParams(next);
    writeStoredParams(next);
  }, []);
  const onParamChange = useCallback(
    (key: string, value: string | number | boolean) => update({ ...params, [key]: value } as GraphParams),
    [params, update],
  );
  const onSwitchView = useCallback(
    (view: GraphView) => update({ ...defaultGraphParams(view), processCount: params.processCount }),
    [params.processCount, update],
  );
  const onResetParams = useCallback(() => update(defaultGraphParams(params.view)), [params.view, update]);
  return { params, onParamChange, onSwitchView, onResetParams };
}
