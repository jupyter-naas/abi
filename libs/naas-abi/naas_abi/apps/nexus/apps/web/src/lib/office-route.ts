/**
 * The Documents, Slides and Sheets URLs drive the phone's list-then-detail shell.
 *
 *   /workspace/{id}/{kind}          → the kind's list (a phone) / its gallery (a computer)
 *   /workspace/{id}/{kind}/{slug}   → the item (a phone's detail)
 *   /workspace/{id}/{kind}/new      → a new item, from a template (a phone's detail)
 */

import { OFFICE_KINDS, type OfficeKindId } from '@/components/office/office-kinds';
import { isOfficeGalleryPath, isOfficeNestedPath } from '@/components/shell/sidebar/office-tree';

export interface OfficeRoute {
  /** The kind whose pages these are; null off Documents, Slides and Sheets. */
  kind: OfficeKindId | null;
  /** An item (or a new one) is open: a phone's detail. */
  isDetail: boolean;
}

const WORKSPACE_PREFIX = /^\/workspace\/[^/?#]+/;

export function parseOfficeRoute(pathname: string | null | undefined): OfficeRoute {
  const workspace = pathname && WORKSPACE_PREFIX.exec(pathname)?.[0];
  if (!pathname || !workspace) return { kind: null, isDetail: false };
  for (const { id } of OFFICE_KINDS) {
    const gallery = `${workspace}/${id}`;
    if (isOfficeGalleryPath(pathname, gallery)) return { kind: id, isDetail: false };
    if (isOfficeNestedPath(pathname, gallery)) return { kind: id, isDetail: true };
  }
  return { kind: null, isDetail: false };
}
