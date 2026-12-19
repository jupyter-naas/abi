/**
 * The Documents, Slides and Sheets URLs drive the phone's list-then-detail shell.
 *
 *   /workspace/{id}/{kind}          → the kind's list (a phone) / its gallery (a computer)
 *   /workspace/{id}/{kind}/{slug}   → the item (a phone's detail)
 *   /workspace/{id}/{kind}/new      → a new item, from a template (a phone's detail)
 */

import type { OfficeKindId } from '@/components/office/office-kinds';

export interface OfficeRoute {
  /** The kind whose pages these are; null off Documents, Slides and Sheets. */
  kind: OfficeKindId | null;
  /** An item (or a new one) is open: a phone's detail. */
  isDetail: boolean;
}

const OFFICE_SEGMENT = /^\/workspace\/[^/]+\/(documents|slides|sheets)(?:\/([^/?#]+))?\/?(?:[?#]|$)/;

export function parseOfficeRoute(pathname: string | null | undefined): OfficeRoute {
  const match = pathname ? OFFICE_SEGMENT.exec(pathname) : null;
  if (!match) return { kind: null, isDetail: false };
  return { kind: match[1] as OfficeKindId, isDetail: Boolean(match[2]) };
}
