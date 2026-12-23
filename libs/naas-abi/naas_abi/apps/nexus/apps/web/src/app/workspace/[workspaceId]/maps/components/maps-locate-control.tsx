'use client';

import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { useTranslations } from 'next-intl';
import { Loader2, LocateFixed } from 'lucide-react';
import type { Map as LeafletMap, Marker } from 'leaflet';

import { createUserLocationMarker, flyMapToUserLocation } from '../lib/leaflet-map';

export interface MapsLocateControlProps {
  mapRef: RefObject<LeafletMap | null>;
  leafletRef: RefObject<typeof import('leaflet') | null>;
  mapReady?: boolean;
  /** Keep auto fit-bounds from overriding this camera move. */
  onLocated?: () => void;
}

type LocateError = 'unavailable' | 'denied' | 'failed';

const BLOCKED_HINT = { unavailable: 'hintUnavailable', denied: 'hintDenied', failed: 'hintFailed' } as const;

export function MapsLocateControl({ mapRef, leafletRef, mapReady = true, onLocated }: MapsLocateControlProps) {
  const t = useTranslations('maps.locate');
  const markerRef = useRef<Marker | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<LocateError | null>(null);
  const [locationBlocked, setLocationBlocked] = useState(false);
  const [mount, setMount] = useState<HTMLElement | null>(null);

  useEffect(() => {
    return () => {
      markerRef.current?.remove();
      markerRef.current = null;
    };
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) {
      setMount(null);
      return;
    }
    // Above the zoom, in its corner (bottom-right left to right, bottom-left right to left).
    const zoom = map.getContainer().querySelector('.leaflet-control-zoom');
    const corner = zoom?.parentElement;
    if (!zoom || !corner) return;

    const host = document.createElement('div');
    host.className = 'leaflet-control maps-locate-leaflet-control';
    corner.insertBefore(host, zoom);
    setMount(host);

    return () => {
      host.remove();
      setMount(null);
    };
  }, [mapReady, mapRef]);

  useEffect(() => {
    if (!mapReady || typeof navigator === 'undefined') return;
    if (!navigator.geolocation) {
      setLocationBlocked(true);
      setError('unavailable');
      return;
    }
    let cancelled = false;
    const permissions = navigator.permissions;
    if (!permissions?.query) return;

    void permissions
      .query({ name: 'geolocation' })
      .then((status) => {
        if (cancelled) return;
        const sync = () => {
          const denied = status.state === 'denied';
          setLocationBlocked(denied);
          if (denied) setError('denied');
          else setError(null);
        };
        sync();
        status.onchange = sync;
      })
      .catch(() => {
        /* Permissions API unsupported; rely on geolocation callback after click */
      });

    return () => {
      cancelled = true;
    };
  }, [mapReady]);

  const locate = useCallback(() => {
    setError(null);
    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      setLocationBlocked(true);
      setError('unavailable');
      return;
    }
    const map = mapRef.current;
    const L = leafletRef.current;
    if (!map || !L || !mapReady) return;

    setPending(true);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setPending(false);
        setLocationBlocked(false);
        const lat = pos.coords.latitude;
        const lng = pos.coords.longitude;
        markerRef.current?.remove();
        markerRef.current = createUserLocationMarker(L, map, lat, lng, t('you'));
        onLocated?.();
        flyMapToUserLocation(map, lat, lng, pos.coords.accuracy);
      },
      (geoError) => {
        setPending(false);
        const denied = geoError.code === geoError.PERMISSION_DENIED;
        if (denied) setLocationBlocked(true);
        setError(denied ? 'denied' : 'failed');
      },
      { enableHighAccuracy: true, timeout: 12_000, maximumAge: 30_000 },
    );
  }, [leafletRef, mapReady, mapRef, onLocated, t]);

  if (!mount) return null;

  const blockedHint = locationBlocked ? t(BLOCKED_HINT[error ?? 'failed']) : null;
  const controlDisabled = pending || !mapReady || locationBlocked;

  return createPortal(
    <div
      className={`maps-locate-control-host${locationBlocked ? ' maps-locate-control-host--blocked' : ''}`}
    >
      {blockedHint ? (
        <span id="maps-locate-hint" className="maps-locate-control__hint hover-reveal" role="tooltip">
          {blockedHint}
        </span>
      ) : null}
      <button
        type="button"
        className={`maps-locate-control__btn${locationBlocked ? ' maps-locate-control__btn--blocked' : ''}`}
        aria-label={t('goTo')}
        aria-describedby={blockedHint ? 'maps-locate-hint' : undefined}
        title={!locationBlocked ? t('hintDefault') : undefined}
        disabled={controlDisabled}
        onClick={locate}
      >
        {pending ? (
          <Loader2 size={18} className="animate-spin" aria-hidden />
        ) : (
          <LocateFixed size={18} aria-hidden />
        )}
      </button>
    </div>,
    mount,
  );
}
