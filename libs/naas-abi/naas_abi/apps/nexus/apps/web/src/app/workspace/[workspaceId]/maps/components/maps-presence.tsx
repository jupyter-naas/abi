'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { Crosshair, Loader2 } from 'lucide-react';
import dynamic from 'next/dynamic';
import { useTranslations } from 'next-intl';
import { msg, translate, useText, type Message } from '@/i18n/message';
import {
  GCP_PRESENCE_PIN,
  MOBILE_GEO_STORAGE_KEY,
} from '../lib/datasets';
import type { MapsPinMarker } from '../lib/leaflet-map';
import type { PresencePin } from './maps-presence-map';
import './maps-components.css';

const MapsPresenceMap = dynamic(
  () => import('./maps-presence-map').then((m) => m.MapsPresenceMap),
  { ssr: false, loading: () => <div className="maps-leaflet" /> },
);

type GeoStatus = 'idle' | 'pending' | 'granted' | 'denied' | 'unavailable';

interface StoredMobileGeo {
  lat: number;
  lng: number;
  savedAt: string;
  /** The phone that saved it: `iphone` or `mobile` (older versions kept an English label). */
  label?: string;
}

/** A pin whose label is a message of the catalog, translated where the pins are drawn. */
type LocatedPin = Omit<PresencePin, 'label'> & { label: Message };

function storedFromIPhone(stored: StoredMobileGeo): boolean {
  return Boolean(stored.label?.toLowerCase().includes('iphone'));
}

/** How the legend marks each kind of pin. */
const LEGEND_DOT: Record<PresencePin['kind'], string> = {
  gcp: 'maps-legend__dot maps-legend__dot--gcp',
  mobile: 'maps-legend__dot maps-legend__dot--mobile',
  unavailable: 'maps-legend__dot maps-legend__dot--muted',
  device: 'maps-legend__dot',
};

function isIPhoneUa(ua: string): boolean {
  return /iPhone/i.test(ua);
}

function isMobileUa(ua: string): boolean {
  return /iPhone|iPad|iPod|Android|Mobile/i.test(ua);
}

function readStoredMobileGeo(): StoredMobileGeo | null {
  try {
    const raw = localStorage.getItem(MOBILE_GEO_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as StoredMobileGeo;
    if (!Number.isFinite(parsed.lat) || !Number.isFinite(parsed.lng)) return null;
    return parsed;
  } catch {
    return null;
  }
}

/** Device position only when the browser has already granted it. Never prompts. */
async function positionIfGranted(
  signal: AbortSignal,
): Promise<{ lat: number; lng: number } | null> {
  if (typeof navigator === 'undefined' || !navigator.geolocation) return null;
  try {
    const perm = await navigator.permissions?.query({ name: 'geolocation' });
    if (!perm || perm.state !== 'granted') return null;
  } catch {
    return null;
  }
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value: { lat: number; lng: number } | null) => {
      if (settled) return;
      settled = true;
      resolve(value);
    };
    const timer = setTimeout(() => finish(null), 4000);
    signal.addEventListener('abort', () => {
      clearTimeout(timer);
      finish(null);
    });
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        clearTimeout(timer);
        finish({ lat: pos.coords.latitude, lng: pos.coords.longitude });
      },
      () => {
        clearTimeout(timer);
        finish(null);
      },
      { enableHighAccuracy: false, timeout: 4000, maximumAge: 60_000 },
    );
  });
}

/**
 * Here, as pins: the deployment server, a stored phone fix, and this device
 * when location was already allowed. The standalone page still has Locate me.
 */
export async function fetchPins(signal: AbortSignal): Promise<MapsPinMarker[]> {
  const pins: MapsPinMarker[] = [
    {
      id: GCP_PRESENCE_PIN.id,
      lat: GCP_PRESENCE_PIN.lat,
      lng: GCP_PRESENCE_PIN.lng,
      label: GCP_PRESENCE_PIN.label,
      color: '#3b82f6',
    },
  ];
  if (typeof window === 'undefined') return pins;
  const stored = readStoredMobileGeo();
  if (stored) {
    pins.push({
      id: 'mobile-stored',
      lat: stored.lat,
      lng: stored.lng,
      label: translate(
        !stored.label
          ? msg('maps.presence.mobileApprox')
          : storedFromIPhone(stored)
            ? msg('maps.presence.thisIPhone')
            : msg('maps.presence.thisMobile'),
      ),
      color: '#a855f7',
    });
  }
  const here = await positionIfGranted(signal);
  if (here) {
    pins.unshift({
      id: 'device',
      lat: here.lat,
      lng: here.lng,
      label: translate(msg('maps.presence.thisDevice')),
      color: '#22c55e',
    });
  }
  return pins;
}

function writeStoredMobileGeo(lat: number, lng: number, label: string) {
  const payload: StoredMobileGeo = {
    lat,
    lng,
    label,
    savedAt: new Date().toISOString(),
  };
  try {
    localStorage.setItem(MOBILE_GEO_STORAGE_KEY, JSON.stringify(payload));
  } catch {
    // Ignore quota / private mode.
  }
}

export function MapsPresence() {
  const t = useTranslations('maps.presence');
  const text = useText();
  const [status, setStatus] = useState<GeoStatus>('idle');
  const [devicePin, setDevicePin] = useState<LocatedPin | null>(null);
  const [mobilePin, setMobilePin] = useState<LocatedPin | null>(null);
  const [error, setError] = useState<Message | null>(null);

  const gcpPin: PresencePin = useMemo(
    () => ({
      id: GCP_PRESENCE_PIN.id,
      lat: GCP_PRESENCE_PIN.lat,
      lng: GCP_PRESENCE_PIN.lng,
      label: GCP_PRESENCE_PIN.label,
      kind: 'gcp',
    }),
    [],
  );

  const locate = useCallback(() => {
    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      setStatus('unavailable');
      setError(msg('maps.presence.noGeolocation'));
      return;
    }

    setStatus('pending');
    setError(null);

    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const lat = pos.coords.latitude;
        const lng = pos.coords.longitude;
        const ua = navigator.userAgent;
        const onMobile = isMobileUa(ua);
        const onIPhone = isIPhoneUa(ua);

        if (onMobile) {
          const pin: LocatedPin = {
            id: 'device-mobile',
            lat,
            lng,
            label: onIPhone ? msg('maps.presence.thisIPhone') : msg('maps.presence.thisMobile'),
            kind: 'mobile',
          };
          setDevicePin(pin);
          setMobilePin(null);
          writeStoredMobileGeo(lat, lng, onIPhone ? 'iphone' : 'mobile');
        } else {
          setDevicePin({
            id: 'device-laptop',
            lat,
            lng,
            label: msg('maps.presence.laptop'),
            kind: 'device',
          });
          const stored = readStoredMobileGeo();
          if (stored) {
            setMobilePin({
              id: 'iphone-approx',
              lat: stored.lat,
              lng: stored.lng,
              label: storedFromIPhone(stored) ? msg('maps.presence.iphoneApprox') : msg('maps.presence.mobileApprox'),
              kind: 'mobile',
            });
          }
        }
        setStatus('granted');
      },
      (err) => {
        setStatus(err.code === err.PERMISSION_DENIED ? 'denied' : 'unavailable');
        setError(
          msg(err.code === err.PERMISSION_DENIED ? 'maps.presence.denied' : 'maps.presence.unavailable'),
        );
        // On desktop without geo, still surface a stored phone pin if any.
        const stored = readStoredMobileGeo();
        if (stored && !isMobileUa(navigator.userAgent)) {
          setMobilePin({
            id: 'iphone-approx',
            lat: stored.lat,
            lng: stored.lng,
            label: msg('maps.presence.iphoneApprox'),
            kind: 'mobile',
          });
        }
      },
      { enableHighAccuracy: false, timeout: 12_000, maximumAge: 60_000 },
    );
  }, []);

  useEffect(() => {
    // Restore stored mobile pin on desktop before geo resolves.
    if (typeof navigator !== 'undefined' && !isMobileUa(navigator.userAgent)) {
      const stored = readStoredMobileGeo();
      if (stored) {
        setMobilePin({
          id: 'iphone-approx',
          lat: stored.lat,
          lng: stored.lng,
          label: msg('maps.presence.iphoneApprox'),
          kind: 'mobile',
        });
      }
    }
    locate();
  }, [locate]);

  const device = useMemo(() => (devicePin ? { ...devicePin, label: text(devicePin.label) } : null), [devicePin, text]);
  const mobile = useMemo(() => (mobilePin ? { ...mobilePin, label: text(mobilePin.label) } : null), [mobilePin, text]);

  const pins = useMemo(() => {
    const list: PresencePin[] = [gcpPin];
    if (device) list.unshift(device);
    if (mobile && mobile.id !== device?.id) list.push(mobile);
    return list;
  }, [device, mobile, gcpPin]);

  const legendRows: { label: string; kind: PresencePin['kind'] }[] = [
    device
      ? { label: device.label, kind: device.kind }
      : { label: t('awaiting'), kind: 'unavailable' },
    ...(mobile && mobile.id !== device?.id
      ? [{ label: mobile.label, kind: mobile.kind }]
      : []),
    { label: gcpPin.label, kind: 'gcp' },
  ];

  return (
    <div className="maps-canvas">
      <div className="maps-canvas__toolbar">
        <span className="maps-canvas__toolbar-title">{t('title')}</span>
        <span className="maps-canvas__toolbar-meta">{t('meta', { count: pins.length })}</span>
        <button
          type="button"
          className="maps-btn"
          onClick={locate}
          disabled={status === 'pending'}
        >
          {status === 'pending' ? (
            <Loader2 size={14} className="animate-spin" />
          ) : (
            <Crosshair size={14} />
          )}
          {t('locate')}
        </button>
        {error && <span className="maps-status maps-status--error">{text(error)}</span>}
        {status === 'pending' && !error && (
          <span className="maps-status">{t('requesting')}</span>
        )}
      </div>

      <div className="maps-canvas__stage">
        <MapsPresenceMap pins={pins} />
        <aside className="maps-legend" aria-label={t('legend')}>
          <div className="maps-legend__title">{t('pins')}</div>
          {legendRows.map((row) => (
            <div key={row.label} className="maps-legend__row">
              <span className={LEGEND_DOT[row.kind]} />
              <span>{row.label}</span>
            </div>
          ))}
        </aside>
      </div>
    </div>
  );
}
