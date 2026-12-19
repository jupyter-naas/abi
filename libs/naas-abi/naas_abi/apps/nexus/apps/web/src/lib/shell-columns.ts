/** Shared widths for the dock (icon nav) and the feature column. */

/** Global footer bar height (px). */
export const FOOTER_HEIGHT = 28;
/** Global topnav bar height (px): footer height +20%. */
export const TOPNAV_HEIGHT = Math.round(FOOTER_HEIGHT * 1.2);

export const FEATURE_COLUMN_WIDTH_DEFAULT = 256;
export const FEATURE_COLUMN_WIDTH_MIN = 200;
export const FEATURE_COLUMN_WIDTH_MAX = 480;

export const DOCK_WIDTH_MIN = 56;
export const DOCK_WIDTH_MAX = FEATURE_COLUMN_WIDTH_MAX;
/** Dock starts icon-only; hover flyouts carry the section title/description. */
export const DOCK_WIDTH_DEFAULT = DOCK_WIDTH_MIN;
/** Below this, the dock is icon-only. At or above, labels show. */
export const DOCK_LABELS_MIN_WIDTH = 140;

/**
 * The content's narrowest width beside the side panes (feature column, Activity, Abi pane):
 * a pane that would leave it narrower closes the one opened before it (#2101).
 */
export const CONTENT_MIN_WIDTH = 480;

/** The Activity pane's width (px). */
export const ACTIVITY_PANE_WIDTH = 320;

/** Icons on the tablet's compact dock (768-1023 px); the rest go in its More (#2101). */
export const TABLET_DOCK_ITEMS = 9;

export function clampFeatureColumnWidth(width: number): number {
  return Math.max(FEATURE_COLUMN_WIDTH_MIN, Math.min(FEATURE_COLUMN_WIDTH_MAX, Math.round(width)));
}

export function clampDockWidth(width: number): number {
  return Math.max(DOCK_WIDTH_MIN, Math.min(DOCK_WIDTH_MAX, Math.round(width)));
}

export function dockShowsLabels(width: number): boolean {
  return width >= DOCK_LABELS_MIN_WIDTH;
}
