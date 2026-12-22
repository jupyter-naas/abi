'use client';

import type { ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { CONFLICT_SEVERITY_COLOR } from './conflict-sites';

function EarthquakesLegend() {
  const t = useTranslations('maps.feedLegends');
  return (
    <div className="maps-legend__row">
      <span className="maps-legend__dot" style={{ background: '#ea580c' }} />
      <span>{t('earthquakes')}</span>
    </div>
  );
}

function TemperatureLegend() {
  const t = useTranslations('maps.feedLegends');
  return (
    <>
      <div className="maps-legend__row">
        <span className="maps-legend__dot" style={{ background: '#2563eb' }} />
        <span>{t('cold')}</span>
      </div>
      <div className="maps-legend__row">
        <span className="maps-legend__dot" style={{ background: '#4ade80' }} />
        <span>{t('mild')}</span>
      </div>
      <div className="maps-legend__row">
        <span className="maps-legend__dot" style={{ background: '#f97316' }} />
        <span>{t('warm')}</span>
      </div>
      <div className="maps-legend__row">
        <span className="maps-legend__dot" style={{ background: '#dc2626' }} />
        <span>{t('hot')}</span>
      </div>
    </>
  );
}

function WildfiresLegend({ firmsEnabled }: { firmsEnabled: boolean }) {
  const t = useTranslations('maps.feedLegends');
  return (
    <>
      {firmsEnabled ? (
        <div className="maps-legend__row">
          <span className="maps-legend__dot" style={{ background: '#f97316' }} />
          <span>{t('firms')}</span>
        </div>
      ) : null}
      <div className="maps-legend__row">
        <span className="maps-legend__dot" style={{ background: '#dc2626' }} />
        <span>{t('eonet')}</span>
      </div>
    </>
  );
}

function ConflictLegend() {
  const t = useTranslations('maps.feedLegends');
  return (
    <>
      <div className="maps-legend__row">
        <span className="maps-legend__dot" style={{ background: CONFLICT_SEVERITY_COLOR.critical }} />
        <span>{t('critical')}</span>
      </div>
      <div className="maps-legend__row">
        <span className="maps-legend__dot" style={{ background: CONFLICT_SEVERITY_COLOR.high }} />
        <span>{t('high')}</span>
      </div>
      <div className="maps-legend__row">
        <span className="maps-legend__dot" style={{ background: CONFLICT_SEVERITY_COLOR.medium }} />
        <span>{t('medium')}</span>
      </div>
    </>
  );
}

function GulfStrikesLegend() {
  const t = useTranslations('maps.feedLegends');
  return (
    <>
      <div className="maps-legend__row">
        <span className="maps-legend__dot" style={{ background: '#dc2626' }} />
        <span>{t('critical')}</span>
      </div>
      <div className="maps-legend__row">
        <span className="maps-legend__dot" style={{ background: '#ea580c' }} />
        <span>{t('high')}</span>
      </div>
      <div className="maps-legend__row">
        <span className="maps-legend__dot" style={{ background: '#ca8a04' }} />
        <span>{t('elevated')}</span>
      </div>
    </>
  );
}

export const earthquakesFeedLegend = (): ReactNode => <EarthquakesLegend />;
export const temperatureFeedLegend = (): ReactNode => <TemperatureLegend />;
export const wildfiresFeedLegend = (options?: { firmsEnabled?: boolean }): ReactNode => (
  <WildfiresLegend firmsEnabled={options?.firmsEnabled ?? false} />
);
export const conflictFeedLegend = (): ReactNode => <ConflictLegend />;
export const gulfStrikesFeedLegend = (): ReactNode => <GulfStrikesLegend />;

export function mapsLayerFeedLegend(
  layerId: string,
  options?: { firmsEnabled?: boolean },
): ReactNode | undefined {
  switch (layerId) {
    case 'earthquakes':
      return earthquakesFeedLegend();
    case 'temperature':
      return temperatureFeedLegend();
    case 'wildfires':
      return wildfiresFeedLegend(options);
    case 'conflict':
      return conflictFeedLegend();
    case 'gulf-strikes':
      return gulfStrikesFeedLegend();
    default:
      return undefined;
  }
}

export function mapsLayerFeedLegendsFor(layerIds: string[]): Record<string, ReactNode> {
  const out: Record<string, ReactNode> = {};
  for (const id of layerIds) {
    const legend = mapsLayerFeedLegend(id);
    if (legend) out[id] = legend;
  }
  return out;
}
