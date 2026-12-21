/**
 * Static OSINT conflict pins owned by Nexus Maps (20 sites).
 * Source basis: IAEA public records, US DoD public releases, OSINT.
 * Data may mirror older demo lists; this module does not import WSR.
 * No ACLED key required for v1.
 */

import { msg, type Message } from '@/i18n/message';

export type ConflictSeverity = 'critical' | 'high' | 'medium';
export type ConflictSiteType = 'nuclear' | 'capital' | 'base' | 'naval' | 'zone';

export interface ConflictSite {
  id: ConflictSiteId;
  lat: number;
  lng: number;
  type: ConflictSiteType;
  severity: ConflictSeverity;
}

/** A site's name, country and description: `maps.conflict.sites.<id>` in the catalog. */
export function conflictSiteText(id: ConflictSiteId, field: 'name' | 'country' | 'description'): Message {
  return msg(`maps.conflict.sites.${id}.${field}`);
}

export const CONFLICT_SITES = [
  {
    id: 'natanz',
    lat: 33.724,
    lng: 51.727,
    type: 'nuclear',
    severity: 'critical',
  },
  {
    id: 'fordow',
    lat: 34.884,
    lng: 50.997,
    type: 'nuclear',
    severity: 'critical',
  },
  {
    id: 'isfahan',
    lat: 32.607,
    lng: 51.649,
    type: 'nuclear',
    severity: 'high',
  },
  {
    id: 'arak',
    lat: 34.32,
    lng: 49.166,
    type: 'nuclear',
    severity: 'high',
  },
  {
    id: 'bushehr',
    lat: 28.829,
    lng: 50.888,
    type: 'nuclear',
    severity: 'medium',
  },
  {
    id: 'tehran',
    lat: 35.689,
    lng: 51.389,
    type: 'capital',
    severity: 'critical',
  },
  {
    id: 'irgc-aerospace',
    lat: 35.75,
    lng: 51.45,
    type: 'base',
    severity: 'critical',
  },
  {
    id: 'tel-aviv',
    lat: 32.085,
    lng: 34.782,
    type: 'capital',
    severity: 'critical',
  },
  {
    id: 'dimona',
    lat: 30.973,
    lng: 35.143,
    type: 'nuclear',
    severity: 'high',
  },
  {
    id: 'nevatim',
    lat: 31.208,
    lng: 35.012,
    type: 'base',
    severity: 'high',
  },
  {
    id: 'ramat-david',
    lat: 32.665,
    lng: 35.18,
    type: 'base',
    severity: 'medium',
  },
  {
    id: 'haifa',
    lat: 32.794,
    lng: 34.99,
    type: 'naval',
    severity: 'high',
  },
  {
    id: 'udeid',
    lat: 25.117,
    lng: 51.314,
    type: 'base',
    severity: 'high',
  },
  {
    id: 'dhafra',
    lat: 24.248,
    lng: 54.548,
    type: 'base',
    severity: 'high',
  },
  {
    id: 'ali-al-salem',
    lat: 29.347,
    lng: 47.521,
    type: 'base',
    severity: 'medium',
  },
  {
    id: 'carrier-strike',
    lat: 26.5,
    lng: 56.2,
    type: 'naval',
    severity: 'critical',
  },
  {
    id: 'hormuz',
    lat: 26.594,
    lng: 56.451,
    type: 'zone',
    severity: 'critical',
  },
  {
    id: 'beirut',
    lat: 33.888,
    lng: 35.495,
    type: 'zone',
    severity: 'high',
  },
  {
    id: 'damascus',
    lat: 33.51,
    lng: 36.291,
    type: 'zone',
    severity: 'high',
  },
  {
    id: 'baghdad',
    lat: 33.338,
    lng: 44.394,
    type: 'zone',
    severity: 'medium',
  },
] as const satisfies readonly { id: string; lat: number; lng: number; type: ConflictSiteType; severity: ConflictSeverity }[];

export type ConflictSiteId = (typeof CONFLICT_SITES)[number]['id'];

export const CONFLICT_SEVERITY_COLOR: Record<ConflictSeverity, string> = {
  critical: '#dc2626',
  high: '#ea580c',
  medium: '#ca8a04',
};
